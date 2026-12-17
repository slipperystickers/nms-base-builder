"""Non-exported Shape Studio building blocks and union-to-native shell workflow."""
import json

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import shape_blank_edit, shape_deform, shape_layout, shape_surface, shape_surface_health, shapes

BLANK = 'bbe_shape_blank'
SOURCES = 'bbe_blank_sources'
KINDS = shape_layout.SHELLS


def _blank(obj):
    return obj and obj.type == 'MESH' and obj.get(BLANK) and not obj.get('ObjectID') and not obj.get('GroupID')


def active(context):
    obj = context.active_object
    return obj if _blank(obj) and obj.select_get() else None


def selected(context):
    return [o for o in context.selected_objects if _blank(o)]


def visible(context):
    """Selectable blanks in this view only. Archived inputs stay out of the list."""
    return sorted((o for o in context.selectable_objects if _blank(o)),key=lambda o:o.name)


def _targets(context,*,all_visible=False):
    objects = visible(context) if all_visible else selected(context)
    if not objects or (not all_visible and len(objects) != len(context.selected_objects)):
        raise ValueError('Select only blank shapes. Other objects are left unchanged.')
    for obj in objects:
        if obj.library or obj.children or obj.parent or len(obj.users_scene) != 1:
            raise ValueError('Use independent, unparented blanks from this scene.')
    return objects


def _focus(context, objects):
    shapes.choose(context, objects)
    context.view_layer.update()
    if context.area and context.area.type == 'VIEW_3D':
        context.space_data.show_gizmo = True
        context.space_data.show_gizmo_context = True
        context.area.tag_redraw()


def _close_dome(mesh):
    # The ordinary Shape Studio dome is an open shell. A solid blank needs
    # an underside so subtracting interior intersections has a defined result.
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary])
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def create(context, kind, width=6., depth=None, height=None):
    if kind not in dict(KINDS):
        raise ValueError('Choose a 3D blank.')
    source = active(context)
    placeholder = bpy.data.meshes.new('Blank')
    obj = bpy.data.objects.new('Blank | '+shape_layout.LABELS[kind], placeholder)
    try:
        s = obj.bbe_shape
        s.width = width
        shapes.set_preset(s,kind)
        if depth is not None:
            s.depth = depth
        elif s.shell in shape_layout.FACETED or kind in {'CAPSULE','SPINDLE','DOME','SUPERELLIPSOID'}:
            s.depth = width
        if height is not None:
            s.height = height
        elif kind not in {'OBLATE','ELLIPSOID','PROLATE','TORUS'}:
            s.height = width * {'DOME':.5,'CAPSULE':1.5}.get(kind,1.)
        if source:
            shapes.use_id(s,source.bbe_shape.part_id,source.bbe_shape.paint)
            s.face = source.bbe_shape.face
            s.sculpt_count = source.bbe_shape.sculpt_count
        elif context.scene.bbe_shape.dimension == 'D3' and not context.scene.bbe_shape.tile_source:
            previous = context.scene.bbe_shape
            shapes.use_id(s,previous.part_id,previous.paint)
            s.face = previous.face
        mesh = shape_surface.primitive(s)
        if kind == 'DOME':
            _close_dome(mesh)
        obj.data = mesh
        obj[BLANK] = kind
        shape_blank_edit.mark_prism(obj)
        mesh.name = obj.name
        obj.location = context.scene.cursor.location
        context.collection.objects.link(obj)
        _focus(context,[obj])
        return obj
    except Exception:
        bpy.data.objects.remove(obj,do_unlink=True)
        if 'mesh' in locals() and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        if placeholder.users == 0:
            bpy.data.meshes.remove(placeholder)


def _snapshot(context, obj, origin):
    """Capture visible sculpt edits and modifiers without applying them to a source."""
    deps = context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(deps)
    mesh = bpy.data.meshes.new_from_object(evaluated,depsgraph=deps)
    try:
        if shape_blank_edit.REST in mesh.attributes:
            mesh.attributes.remove(mesh.attributes[shape_blank_edit.REST])
        matrix = Matrix.Translation(-origin) @ evaluated.matrix_world
        mesh.transform(matrix)
        if matrix.to_3x3().determinant() < 0:
            mesh.flip_normals()
        mesh.update()
        topology = shape_surface_health.topology(mesh)
        if not mesh.polygons or topology['boundary'] or topology['invalid']:
            raise ValueError(f'{obj.name} needs a closed surface. Close any holes before merging or populating.')
        return mesh
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise


def _bounds(mesh):
    points = shape_surface.positions(mesh)
    return points.min(axis=0),points.max(axis=0)


def _fit_surface(mesh, low, high, expected, cell, source_points):
    """Keep thin handles, holes and separate islands intact, or try another grid."""
    if not 4 <= len(mesh.vertices) <= shape_surface.MAX_VERTS:
        return False
    points = shape_surface.positions(mesh)
    extent = points.max(axis=0)-points.min(axis=0)
    if not np.isfinite(points).all() or np.any(extent<=0):
        return False
    if shape_surface_health.topology(mesh)!=expected:
        return False
    # A closed Euler-correct mesh can still contain coincident vertices,
    # sliver faces or folds. Check in normalized space before restoring scale.
    edges = np.empty((len(mesh.edges),2),dtype=np.int32)
    mesh.edges.foreach_get('vertices',edges.ravel())
    lengths = np.linalg.norm(points[edges[:,0]]-points[edges[:,1]],axis=1)
    if lengths.min()<.04*cell or not shape_surface_health.valid_geometry(mesh):
        return False
    # A narrow tip can disappear without changing the Euler characteristic.
    # Check before fitting the bounds so a lost tip cannot stretch the rest.
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromPolygons(points,shape_surface_health.triangles(mesh),all_triangles=True)
    # A deep concave joint (e.g. a tilted arm at the body) rounds across
    # more cells than the outer silhouette. Keep tighter limits on the latter.
    half = (high-low)*(5./max(high-low))
    if np.any(np.abs(points.max(axis=0)-half)>2*cell) or np.any(np.abs(points.min(axis=0)+half)>2*cell):
        return False
    if any(tree.find_nearest(point,3.5*cell)[0] is None for point in source_points):
        return False
    shape_surface.put(mesh, low+(points-points.min(axis=0))*(high-low)/extent)
    return True


def _smooth_surface(context, mesh, expected):
    """Resample the union once, without modifying its source or changing modes."""
    if expected['boundary'] or expected['invalid']:
        raise ValueError('Smooth seams needs a closed blank.')
    low,high = _bounds(mesh)
    span = high-low
    if not np.isfinite(span).all() or np.any(span<=0):
        raise ValueError('The blank needs a solid surface.')
    # Use a centered, consistent working scale regardless of the active blank
    # or world position. Never use the game part budget as brush resolution.
    scale = 10./span.max()
    area = sum(p.area for p in mesh.polygons)*scale**2
    work = bpy.data.objects.new('Blank seam cleanup',mesh.copy())
    try:
        source_points = (shape_surface.positions(mesh)-(low+high)*.5)*scale
        shape_surface.put(work.data,source_points)
        context.scene.collection.objects.link(work)
        remesh = work.modifiers.new('Even sculpt surface','REMESH')
        remesh.mode = 'VOXEL'
        remesh.adaptivity = 0.
        remesh.use_remove_disconnected = False
        remesh.use_smooth_shade = True
        relax = work.modifiers.new('Relax new edges','SMOOTH')
        relax.factor = .5
        relax.iterations = 3
        # Oblique surfaces need more vertices per unit area than axis-aligned
        # ones. Retry at a different spacing if sampling changes connectivity
        # or comes too close to a grid plane.
        for fraction in (.5,.62,.36):
            cell = max(10./320, (area/(shape_surface.MAX_VERTS*fraction))**.5)
            remesh.voxel_size = cell
            context.view_layer.update()
            deps = context.evaluated_depsgraph_get()
            candidate = bpy.data.meshes.new_from_object(work.evaluated_get(deps),depsgraph=deps)
            keep = False
            try:
                if _fit_surface(candidate,low,high,expected,cell,source_points):
                    candidate.polygons.foreach_set('use_smooth',np.ones(len(candidate.polygons),dtype=bool))
                    candidate.update()
                    keep = True
                    return candidate
            finally:
                if not keep:
                    bpy.data.meshes.remove(candidate)
        raise ValueError('Could not smooth this blank without changing its surface. Check for thin walls or narrow gaps.')
    finally:
        shape_surface.erase([work])


def _union(context, objects, origin):
    """Evaluate an actual solid union on disposable copies, never on the authored objects."""
    operands = bpy.data.collections.new('Blank merge inputs')
    context.scene.collection.children.link(operands)
    work = []
    try:
        for i,source in enumerate(objects):
            mesh = _snapshot(context,source,origin)
            item = bpy.data.objects.new('Blank merge input',mesh)
            work.append(item)
            (operands if i else context.scene.collection).objects.link(item)
        bounds = [_bounds(o.data) for o in work]
        low = np.min([lo for lo,hi in bounds],axis=0)
        high = np.max([hi for lo,hi in bounds],axis=0)
        modifier = work[0].modifiers.new('Join exterior','BOOLEAN')
        modifier.operation = 'UNION'
        modifier.operand_type = 'COLLECTION'
        modifier.collection = operands
        modifier.solver = 'MANIFOLD'
        context.view_layer.update()
        deps = context.evaluated_depsgraph_get()
        merged = bpy.data.meshes.new_from_object(work[0].evaluated_get(deps),depsgraph=deps)
        try:
            topology = shape_surface_health.topology(merged)
            if not merged.polygons or topology['boundary'] or topology['invalid']:
                raise ValueError('Merge needs solid blanks. Check the surfaces and overlap the joints slightly.')
            if not np.allclose(_bounds(merged),(low,high),atol=1.e-4):
                raise ValueError('The union missed a blank. Overlap the shapes slightly and try again.')
            return _smooth_surface(context,merged,topology)
        finally:
            bpy.data.meshes.remove(merged)
    finally:
        shape_surface.erase(work)
        bpy.data.collections.remove(operands)


def _center(mesh, origin, settings):
    lo,hi = _bounds(mesh)
    middle = Vector((lo+hi)*.5)
    mesh.transform(Matrix.Translation(-middle))
    mesh.update()
    settings.width,settings.depth,settings.height = hi-lo
    return origin+middle


def _inherit(source, target):
    s = target.bbe_shape
    shapes.use_id(s,source.bbe_shape.part_id,source.bbe_shape.paint)
    s.face = source.bbe_shape.face
    s.sculpt_count = source.bbe_shape.sculpt_count
    s.shell = 'ELLIPSOID'
    s.fit = s.fill_gaps = True
    return s


def _archive(target, sources):
    # Keep original objects alive via ID references, outside the viewport and
    # the exporter. Unmerge copies each source, including on a duplicated blank.
    context_inverse = target.matrix_world.inverted()
    target[SOURCES] = {str(i):dict(source=obj,pose=shapes.encode(context_inverse @ obj.matrix_world))
                       for i,obj in enumerate(sources)}
    removed = []
    try:
        for obj in sources:
            for collection in tuple(obj.users_collection):
                collection.objects.unlink(obj)
                removed.append((collection,obj))
    except Exception:
        for collection,obj in removed:
            collection.objects.link(obj)
        raise


def unlink_pasted_inputs(imported):
    """Native paste links even the private objects kept for Unmerge."""
    for obj in imported:
        archive = obj.get(SOURCES)
        if not hasattr(archive, 'values'):
            continue
        if obj.get(BLANK) != 'MERGED' and not obj.get(shapes.ROOT):
            continue
        for entry in archive.values():
            source = entry.get('source') if hasattr(entry, 'get') else None
            if (not isinstance(source, bpy.types.Object) or source == obj
                    or source not in imported or not _blank(source)):
                continue
            # Keep the ID reference and mesh alive, just as _archive does.
            for collection in tuple(source.users_collection):
                if collection.library is None:
                    collection.objects.unlink(source)


def merge(context,*,all_visible=False):
    sources = _targets(context,all_visible=all_visible)
    if len(sources)<2:
        raise ValueError('Select two or more blank shapes to merge.')
    context.view_layer.update()
    source = active(context)
    if source not in sources:
        source = sources[0]
    origin = source.matrix_world.translation.copy()
    mesh = _union(context,sources,origin)
    obj = bpy.data.objects.new('Blank | Merged',mesh)
    obj[BLANK] = 'MERGED'
    try:
        mesh.name = obj.name
        obj.location = _center(mesh,origin,_inherit(source,obj))
        source.users_collection[0].objects.link(obj)
        _focus(context,[obj])
        _archive(obj,sources)
        context.view_layer.update()
        return obj
    except Exception:
        shape_surface.erase([obj])
        _focus(context,sources)
        raise


def unmerge(context):
    obj = active(context)
    if not obj or SOURCES not in obj or len(_targets(context)) != 1:
        raise ValueError('Select one merged blank to restore its inputs.')
    context.view_layer.update()
    copies = []
    originals = set()
    try:
        for entry in obj[SOURCES].values():
            source = entry['source']
            originals.add(source)
            clone = source.copy()
            copies.append(clone)
            clone.data = source.data.copy()
            obj.users_collection[0].objects.link(clone)
            clone.matrix_world = obj.matrix_world @ shapes.decode(entry['pose'])
        _focus(context,copies)
    except Exception:
        shape_surface.erase(copies)
        _focus(context,[obj])
        raise
    shape_surface.erase([obj])
    # Removing the archive drops its ID references. Keep any sources still
    # referenced by another merged copy or saved elsewhere in the file.
    unused = [source for source in originals if not source.users and not source.library
              and not source.override_library and not source.data.library]
    if unused:
        shape_surface.erase(unused)
    return copies


def layout(context, root, mesh, footprint):
    """Initialize an ordinary editable sculpt from the first real tile template."""
    s = root.bbe_shape
    frames = shape_surface.calculate_frames(context,root,mesh,s.sculpt_count,footprint)
    stored = dict(shell=s.shell, settings=shape_surface.snapshot(s),
                  dims=list(shape_deform.dimensions(s)), size=s.size, start=100000,
                  frames=frames.tolist(), count=len(frames))
    root[shape_surface.KEY] = json.dumps(stored,separators=(',',':'))


def populate(context):
    if len(_targets(context)) != 1:
        raise ValueError('Merge the selected blanks first to populate one exterior.')
    obj = active(context)
    if not obj:
        raise ValueError('Select the blank to populate.')
    context.view_layer.update()
    origin = obj.matrix_world.translation.copy()
    mesh = _snapshot(context,obj,origin)
    root = bpy.data.objects.new('Shapes | Sculpted shell',None)
    control = bpy.data.objects.new('Sculpt surface',mesh)
    try:
        s = _inherit(obj,root)
        s.offset, s.turn, s.size = obj.bbe_shape.offset, obj.bbe_shape.turn, obj.bbe_shape.size
        s.tile_source = obj.bbe_shape.tile_source
        root.location = _center(mesh,origin,s)
        root[shapes.ROOT] = True
        root.empty_display_size = .3
        control.parent = root
        control[shape_surface.CONTROL] = True
        control['settings'] = json.dumps(shape_surface.snapshot(s))
        control.hide_render = True
        collection = obj.users_collection[0]
        collection.objects.link(root)
        collection.objects.link(control)
        context.view_layer.update()
        control.hide_set(True)
        shapes.build(context,owner=root,blank_mesh=mesh)
        _archive(root,[obj])
        context.view_layer.update()
        return root
    except Exception:
        shape_surface.erase([*root.children_recursive,root])
        _focus(context,[obj])
        raise


class _Operation:
    bl_options = {'REGISTER','UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        try:
            self.run(context)
        except (ValueError,RuntimeError) as exc:
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class BBE_OT_add_blank(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.add_blank'
    bl_label = 'Add blank'
    bl_description = 'Place an editable mesh at the cursor without creating game parts'
    kind:bpy.props.EnumProperty(items=shapes.preset_items(KINDS))
    width:bpy.props.FloatProperty(name='Width',default=6.,min=.05,subtype='DISTANCE')
    depth:bpy.props.FloatProperty(name='Depth',default=6.,min=.05,subtype='DISTANCE')
    height:bpy.props.FloatProperty(name='Height',default=6.,min=.05,subtype='DISTANCE')

    def run(self, context):
        obj = create(context,self.kind,self.width,
                     self.depth if self.properties.is_property_set('depth') else None,
                     self.height if self.properties.is_property_set('height') else None)
        self.depth = obj.bbe_shape.depth
        self.height = obj.bbe_shape.height


def _sculpt(context,obj):
    _focus(context,[obj])
    if obj.data.users>1:
        obj.data = obj.data.copy()
    if 'FINISHED' not in bpy.ops.object.mode_set(mode='SCULPT'):
        raise ValueError('Could not switch to Sculpt Mode.')
    if context.area:
        context.area.tag_redraw()


class BBE_OT_select_blanks(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.select_blanks'
    bl_label = 'Select all visible blanks'
    bl_description = 'Select only the visible, selectable blanks in this view. Keep the active blank’s part settings'

    def run(self,context):
        items = visible(context)
        if not items:
            raise ValueError('Add a blank or show a hidden blank first.')
        current = active(context)
        if current in items:
            items.remove(current)
            items.insert(0,current)
        _focus(context,items)


class BBE_OT_merge_blanks(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.merge_blanks'
    bl_label = 'Merge blanks'
    bl_description = 'Combine the blanks into one exterior with evenly spaced faces for sculpting'
    all_visible:bpy.props.BoolProperty(name='All visible blanks',options={'HIDDEN','SKIP_SAVE'})
    sculpt:bpy.props.BoolProperty(name='Sculpt after merging',options={'HIDDEN','SKIP_SAVE'})

    def run(self,context):
        obj = merge(context,all_visible=self.all_visible)
        if self.sculpt:
            # The merge already succeeded. Keep the result and its undo step
            # even if Blender cannot activate the brush in this viewport.
            try:
                _sculpt(context,obj)
            except (ValueError,RuntimeError) as error:
                self.report({'WARNING'},f'Blanks merged. {error}')


class BBE_OT_blank_smooth_seams(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.blank_smooth_seams'
    bl_label = 'Smooth seams'
    bl_description = ('Rebuild the current sculpt with evenly spaced faces. Fine details can soften. '
                      'Undo brings back the previous mesh')

    def run(self,context):
        obj = active(context)
        if not obj or obj.get(BLANK)!='MERGED' or len(_targets(context))!=1:
            raise ValueError('Select one merged blank.')
        original = obj.data
        if original.shape_keys or any(m.type=='MULTIRES' for m in obj.modifiers):
            raise ValueError('This blank has shape keys or multiresolution data that depend on its current vertices.')
        # Work from the sculpt as it is now. Never reconstruct from the archived
        # inputs, which would erase all brush work after the original merge.
        rebuilt = _smooth_surface(context,original,shape_surface_health.topology(original))
        try:
            obj.data = rebuilt
        except Exception:
            bpy.data.meshes.remove(rebuilt)
            raise
        if original.users==0 and not original.library:
            bpy.data.meshes.remove(original)
        rebuilt.name = obj.name
        context.view_layer.update()


class BBE_OT_unmerge_blanks(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.unmerge_blanks'
    bl_label = 'Restore inputs'
    bl_description = 'Return to the separate blanks as they were before merging. Sculpt edits made after merging are discarded'
    run = staticmethod(unmerge)


class BBE_OT_populate_blank(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.populate_blank'
    bl_label = 'Populate shell'
    bl_description = 'Fit game parts to the visible exterior. Open Sculpt in Shape Studio to edit the surface again'

    def run(self, context):
        root = populate(context)
        self.report({'INFO'},f"Populated the exterior with {root['bbe_shape_count']:,} parts")


class BBE_OT_sculpt_blank(_Operation,bpy.types.Operator):
    bl_idname = 'bbe.sculpt_blank'
    bl_label = 'Sculpt blank'
    bl_description = 'Sculpt one blank with Blender brushes. Use Return to BBE to finish'

    def run(self, context):
        obj = active(context)
        if not obj or len(selected(context))!=1:
            raise ValueError('Select one blank to sculpt or use Merge & Sculpt to work on them together.')
        _sculpt(context,obj)


class BBE_OT_blank_sculpt_control(bpy.types.Operator):
    bl_idname = 'bbe.blank_sculpt_control'
    bl_label = 'Blank sculpt controls'
    bl_options = {'INTERNAL','UNDO'}
    ACTIONS = [
        ('RETURN','Return to BBE','Keep your brush edits and return to Shape Studio in Object Mode'),
        ('PREVIOUS','Previous blank','Keep your edits and switch to the previous visible blank'),
        ('NEXT','Next blank','Keep your edits and switch to the next visible blank'),
    ]
    action:bpy.props.EnumProperty(items=ACTIONS,options={'SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        return context.mode=='SCULPT' and bool(_blank(context.active_object))

    @classmethod
    def description(cls,context,props):
        return next(desc for key,_,desc in cls.ACTIONS if key==props.action)

    def execute(self,context):
        current = context.active_object
        if 'FINISHED' not in bpy.ops.object.mode_set(mode='OBJECT'):
            self.report({'WARNING'},'Finish the current brush stroke and try again.')
            return {'CANCELLED'}
        current.bbe_shape.studio_tab = 'HOME'
        _focus(context,[current])
        if self.action!='RETURN':
            items = visible(context)
            if current not in items or len(items)<2:
                self.report({'INFO'},'No other selectable blanks in this view.')
            else:
                step = 1 if self.action=='NEXT' else -1
                try:
                    _sculpt(context,items[(items.index(current)+step)%len(items)])
                except (ValueError,RuntimeError) as error:
                    _focus(context,[current])
                    self.report({'WARNING'},str(error))
        return {'FINISHED'}


CLASSES = (BBE_OT_add_blank,BBE_OT_select_blanks,BBE_OT_merge_blanks,BBE_OT_unmerge_blanks,
           BBE_OT_populate_blank,BBE_OT_sculpt_blank,BBE_OT_blank_sculpt_control,BBE_OT_blank_smooth_seams)
