"""First-party axis and edge repeats, edited through the existing Curve Studio."""
import json
import bpy
from mathutils import Matrix, Quaternion, Vector
from . import builder_geometry_backend as backend,curve_tools,curve_studio,curve_distribution
PREFIX=backend.PREFIX

def props(guide):return getattr(guide,backend.PROPERTY)

def seed_center(sources):
    return backend.seed_center(sources)

def seed_pitch(sources,direction):
    points=[o.matrix_world@Vector(co) for root in sources for o in [root,*root.children_recursive] if o.type=='MESH' for co in o.bound_box]
    values=[p.dot(direction) for p in points]
    return max(.01,max(values)-min(values)) if values else 1.0

def create_axis(context,sources,axis='X',count=3,spacing=None,space='GLOBAL'):
    if not sources:raise ValueError('Select the parts to duplicate first')
    unit=Vector(tuple(float(i=='XYZ'.index(axis)) for i in range(3)))
    reference=context.view_layer.objects.active
    if reference not in sources:reference=sources[0]
    basis=reference.matrix_world.to_quaternion().normalized()
    if space=='LOCAL':unit=basis @ unit
    step=seed_pitch(sources,unit) if spacing is None else max(.001,spacing)
    guide=curve_tools.new_curve(context,'LINE')
    guide.name='BBE Axis Repeat'
    guide['bbe_axis_basis']=list(basis)
    guide['bbe_axis_space']=space
    guide['bbe_repeat_kind']='AXIS';guide['bbe_repeat_axis']=axis;guide['bbe_axis_step']=step
    guide.rotation_mode='QUATERNION';guide.rotation_quaternion=Vector((1,0,0)).rotation_difference(unit)
    guide.location=seed_center(sources)+unit*step
    props(guide).width=max(.001,(count-1)*step)
    guide['bbe_curve_spacing']=step
    context.view_layer.update()
    try:backend.make_array(context,guide,sources,count)
    except Exception:
        if guide.name in bpy.data.objects:bpy.data.objects.remove(guide,do_unlink=True)
        raise
    guide['bbe_repeat_combined_seeds'] = len(sources) > 1 and all(o.get('ObjectID') for o in sources)
    track_repeat(context, guide)
    return guide

def matching_edge(obj, target, start, direction):
    """Locate a corresponding contact on the copy when picking another part."""
    import numpy as np

    local = target.matrix_world.inverted_safe() @ start
    if obj.data == target.data:
        local_heading = target.matrix_world.to_3x3().inverted_safe() @ direction
        return obj.matrix_world @ local, (obj.matrix_world.to_3x3() @ local_heading).normalized()

    def bounds(part):
        box = np.asarray(part.bound_box)
        return box.min(axis=0), np.maximum(box.max(axis=0) - box.min(axis=0), 1e-9)

    low, extent = bounds(target)
    fraction = (np.asarray(local) - low) / extent
    low, extent = bounds(obj)
    reference = obj.matrix_world @ Vector(low + fraction * extent)
    mesh = obj.data
    vertices = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    indices = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.vertices.foreach_get('co', vertices.ravel())
    mesh.edges.foreach_get('vertices', indices.ravel())
    matrix = np.asarray(obj.matrix_world)
    vertices = vertices @ matrix[:3, :3].T + matrix[:3, 3]
    starts = vertices[indices[:, 0]]
    spans = vertices[indices[:, 1]] - starts
    lengths = np.linalg.norm(spans, axis=1)
    units = spans / np.maximum(lengths[:, None], 1e-12)
    alignment = units @ np.asarray(direction)
    candidates = (lengths > 1e-7) & (np.abs(alignment) >= np.abs(alignment).max() - .0002)
    if not candidates.any():
        raise ValueError('The selected part has no usable edge to repeat.')
    along = np.clip(np.einsum('ij,ij->i', np.asarray(reference) - starts, units), 0, lengths)
    points = starts + units * along[:, None]
    distances = np.linalg.norm(points - np.asarray(reference), axis=1)
    index = int(np.argmin(np.where(candidates, distances, np.inf)))
    return Vector(points[index]), Vector(units[index] if alignment[index] >= 0 else -units[index])


def edge_contact(context, guide, sources, traced):
    context.view_layer.update()
    points = guide.data.splines[0].bezier_points
    start = guide.matrix_world @ points[0].co
    direction = (guide.matrix_world.to_3x3() @ (points[1].co - points[0].co)).normalized()
    on_source = any(root == traced or root in backend.ancestors(traced) for root in sources)
    seed_frame = sources[0].matrix_world if len(sources) == 1 else Matrix.Translation(seed_center(sources))
    contact, heading = start, direction
    if not on_source:
        meshes = (obj for root in sources for obj in (root, *root.children_recursive)
                  if obj.type == 'MESH' and obj.data.edges)
        reference = min(meshes, key=lambda obj: (obj.matrix_world.translation - start).length_squared,
                        default=None)
        if reference is None:
            raise ValueError('Select a building part with a mesh edge to repeat.')
        contact, heading = matching_edge(reference, traced, start, direction)
    return seed_frame.inverted_safe() @ contact, on_source, heading, direction


def edge_pitch(sources, direction):
    """Measure the occupied width along the picked edge, including rotated parts."""
    import numpy as np

    low, high = float('inf'), -float('inf')
    for root in sources:
        for obj in (root, *root.children_recursive):
            if obj.type != 'MESH' or not obj.data.vertices:
                continue
            matrix = obj.matrix_world
            axis = matrix.to_3x3().transposed() @ direction
            origin = matrix.translation.dot(direction)
            vertices = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
            obj.data.vertices.foreach_get('co', vertices.ravel())
            projections = vertices @ np.asarray(axis, dtype=np.float32)
            low = min(low, origin + float(projections.min()))
            high = max(high, origin + float(projections.max()))
    return max(.01, high - low) if high >= low else 1.


def anchor_repeat(guide, sources, contact):
    anchor, on_source, heading, direction = contact
    if not on_source:
        pose = backend.first_pose(guide)
        if pose:
            backend.restore_first_pose(guide, (pose[0], heading.rotation_difference(direction) @ pose[1]))
    guide['bbe_edge_anchor'] = list(anchor)
    guide['bbe_edge_skip_source'] = on_source
    count = int(guide['objects_count'])
    if open_edge(guide):
        pitch = edge_pitch(sources, heading)
        extend_edge(guide, (count - 1 + int(on_source)) * pitch)
    else:
        pitch = curve_studio.length(guide) / (count + int(on_source))
    guide['bbe_curve_spacing'] = pitch
    curve_tools.refresh(guide)


def finish_edge(context,guide,names,limits=(0.,1.),traced=None):
    sources=[context.scene.objects.get(name) for name in names]
    if not sources or any(o is None for o in sources):raise ValueError('The selected source parts are no longer available')
    guide['bbe_repeat_kind']='EDGE';guide.name='BBE Edge Path Repeat'
    if limits!=(0.,1.):
        from . import edge_trim
        context.view_layer.update()
        curve_studio.prepare_frame(guide)
        context.view_layer.update()
        edge_trim.trim(guide,edge_trim.Trace(guide),*limits)
    try:
        contact = edge_contact(context, guide, sources, traced) if traced is not None else None
    except ValueError:
        bpy.data.objects.remove(guide, do_unlink=True)
        curve_studio.choose(context, sources)
        raise
    backend.make_array(context,guide,sources,3)
    if contact is None:guide['bbe_curve_spacing']=curve_studio.spacing(guide)
    else:anchor_repeat(guide,sources,contact)
    guide['bbe_repeat_combined_seeds'] = len(sources) > 1 and all(o.get('ObjectID') for o in sources)
    track_repeat(context, guide)
    return guide

def step(guide):
    if curve_distribution.KEY in guide:return curve_distribution.pitch(guide)
    return float(guide['bbe_axis_step']) if 'bbe_axis_step' in guide else curve_studio.spacing(guide)

def distance(guide):
    n=int(guide.get('objects_count',1))
    if n<2:return 0.0
    if curve_distribution.KEY in guide:return curve_distribution.distances(guide,n,props(guide))[-1]
    return (n-1)*(step(guide) if guide.get('bbe_repeat_kind')=='AXIS' else curve_studio.spacing(guide))


def open_edge(guide):
    return bool(guide.get('bbe_repeat_kind')=='EDGE' and guide.data.splines and not guide.data.splines[0].use_cyclic_u)


def extend_edge(guide,required):
    """Keep the traced shape, adding only a straight terminal continuation.

    The saved tip record makes reducing/canceling an extension reversible.
    This is actual guide geometry, so both independent and constraint-based
    followers use the same endpoint tangent without clamping their stations.
    """
    spline=guide.data.splines[0]
    if spline.type!='BEZIER' or len(spline.bezier_points)<2:return
    records=[curve_tools.point_record(bp) for bp in spline.bezier_points]
    state=json.loads(guide.get('bbe_edge_tail','null'))
    if state and state['index']!=len(records)-2:
        # A manual topology edit makes the edited geometry the new path.
        state=None;del guide['bbe_edge_tail']
    base_length=curve_studio.length(guide)
    if state:
        index=state['index'];anchor=Vector(records[index][0])
        base_length-=(guide.matrix_world@Vector(records[-1][0])-guide.matrix_world@anchor).length
        records=records[:index+1]
        saved=state['tip'];offset=anchor-Vector(saved[0])
        records[-1]=(tuple(anchor),tuple(Vector(saved[1])+offset),tuple(Vector(saved[2])+offset),*saved[3:])
    else:index=len(records)-1
    extra=max(0.,required-base_length)
    if extra<1e-4:extra=0.
    if extra<1e-6 and state is None:return
    anchor=Vector(records[-1][0]);tip=records[-1]
    # Only the incoming geometry belongs to the retained path. Its unused
    # outgoing handle (or a float-sized leftover bevel) can point anywhere.
    world=guide.matrix_world.to_3x3()
    tolerance=max(1e-8,abs(base_length)*1e-6)
    direction=Vector((0.,0.,0.))
    for previous in reversed(records[:-1]):
        chord=anchor-Vector(previous[0])
        if (world @ chord).length<=tolerance:continue
        incoming=anchor-Vector(tip[1])
        direction=incoming if previous is records[-2] and tip[3]!='VECTOR' and (world @ incoming).length>tolerance else chord
        break
    if direction.length<1e-8:raise ValueError('The edge path needs a nonzero final segment')
    world_direction=(guide.matrix_world.to_3x3()@direction).normalized()
    if extra>1e-6:
        state={'index':index,'tip':tip}
        extension=guide.matrix_world.to_3x3().inverted_safe()@(world_direction*(extra+.001))
        end=anchor+extension
        # Freeze the original tip's incoming handle and make a straight tail.
        records[-1]=(tuple(anchor),tip[1],tuple(anchor+extension/3),'FREE','FREE',tip[5],tip[6])
        records.append((tuple(end),tuple(end-extension/3),tuple(end+extension/3),'FREE','FREE',tip[5],tip[6]))
    curve_tools.own_data(guide)
    spline=guide.data.splines[0];guide.data.splines.remove(spline)
    spline=guide.data.splines.new('BEZIER');spline.bezier_points.add(len(records)-1)
    for bp,record in zip(spline.bezier_points,records):curve_tools.restore_point(bp,record)
    if extra>1e-6:guide['bbe_edge_tail']=json.dumps(state)
    elif 'bbe_edge_tail' in guide:del guide['bbe_edge_tail']
    for key in ('val_data','total_length'):
        if key in guide:del guide[key]
    guide.data.update_tag();guide.update_tag(refresh={'DATA'})


def fill_edge(guide):
    # A projected tail provides room for more copies. Fill only the picked portion.
    length = curve_studio.length(guide)
    spline = guide.data.splines[0]
    if 'bbe_edge_tail' in guide:
        points = spline.bezier_points
        length -= (guide.matrix_world.to_3x3() @ (points[-1].co - points[-2].co)).length
    count = int(guide['objects_count'])
    average = 1 - props(guide).taper / 200 if curve_distribution.KEY in guide else 1
    intervals = (count - 1 + int(spline.use_cyclic_u)) * average + bool(guide.get('bbe_edge_skip_source'))
    if intervals:
        curve_studio.set_spacing(guide, length / intervals)


def adjust_edge(guide,field,value):
    if field not in {'objects_count','spacing','distance','radius_multiplier','taper'}:return False
    count=int(guide.get('objects_count',1));size=float(guide.get('radius_multiplier',1));taper=props(guide).taper
    pitch=(curve_distribution.pitch(guide) if curve_distribution.KEY in guide else
           float(guide.get('bbe_curve_spacing',curve_studio.length(guide)/max(1,count-1))))
    if field=='objects_count':count=max(1,min(1000,round(value)))
    elif field=='spacing':pitch=max(.001,value)
    elif field=='distance':
        if count<2:return True
        pitch=max(.001,value)/((count-1)*(1-taper/200 if curve_distribution.KEY in guide else 1))
    elif field=='radius_multiplier':
        if curve_distribution.KEY in guide:pitch*=max(.001,value)/max(.001,size)
        size=max(.001,value)
    elif field=='taper':taper=max(0,min(99,value))
    required=max(0,count-1)*pitch*(1-taper/200 if curve_distribution.KEY in guide or taper>0 else 1)
    if guide.get('bbe_edge_skip_source'):required+=pitch
    # Enlarge before assigning properties whose update callbacks enforce capacity.
    # Shrinking afterward avoids callbacks squeezing the old larger count first.
    old_length=curve_studio.length(guide)
    extend_edge(guide,max(old_length,required))
    guide['bbe_curve_spacing']=pitch
    if curve_distribution.KEY in guide:
        # set_pitch uses the current size; rebuilding installs the requested size.
        curve_distribution.set_pitch(guide,pitch*float(guide.get('radius_multiplier',1))/size)
    if field=='taper':props(guide).taper=taper
    backend.rebuild(guide,count,size)
    extend_edge(guide,required)
    curve_tools.refresh(guide)
    return True


def adjust(guide,field,value):
    if open_edge(guide):return adjust_edge(guide,field,value)
    kind=guide.get('bbe_repeat_kind')
    if not kind:return False
    count=int(guide.get('objects_count',1))
    if kind=='EDGE':
        if field!='distance':return False
        if count<2:return True
        factor=(count-1)*(1-props(guide).taper/200 if curve_distribution.KEY in guide else 1)
        curve_studio.set_spacing(guide,max(.001,value)/factor);return True
    if field not in {'objects_count','spacing','distance'}:return False
    spacing=step(guide)
    if field=='objects_count':count=max(1,min(1000,round(value)))
    elif field=='spacing':spacing=max(.001,value)
    elif count>1:
        spacing=max(.001,value)/((count-1)*(1-props(guide).taper/200 if curve_distribution.KEY in guide else 1))
    else:return True
    old_step=step(guide)
    direction=(guide.matrix_world.to_3x3()@Vector((1,0,0))).normalized()
    matrix=guide.matrix_world.copy();matrix.translation+=direction*(spacing-old_step);guide.matrix_world=matrix
    guide['bbe_axis_step']=spacing;guide['bbe_curve_spacing']=spacing
    if curve_distribution.KEY in guide:curve_distribution.set_pitch(guide,spacing)
    # Set the guide geometry before increasing count, so capacity does not cap it.
    props(guide).width=max(.001,(count-1)*spacing)/max(1e-8,abs(guide.matrix_world.to_scale().x))
    backend.rebuild(guide,count,float(guide.get('radius_multiplier',1)))
    curve_tools.refresh(guide)
    return True

def change_axis(guide,axis,space=None):
    if guide.get('bbe_repeat_kind')!='AXIS':raise ValueError('Select an axis repeat')
    old=(guide.matrix_world.to_3x3()@Vector((1,0,0))).normalized()
    unit=Vector(tuple(float(i=='XYZ'.index(axis)) for i in range(3)))
    pose=backend.first_pose(guide)
    if 'bbe_axis_basis' not in guide:
        guide['bbe_axis_basis']=list(pose[1] if pose else guide.matrix_world.to_quaternion())
    space=space or guide.get('bbe_axis_space','GLOBAL')
    if space=='LOCAL':unit=Quaternion(guide['bbe_axis_basis']) @ unit
    spacing=step(guide);origin=guide.matrix_world.translation-old*spacing
    rotation=old.rotation_difference(unit).to_matrix().to_4x4()
    guide.matrix_world=Matrix.Translation(origin)@rotation@Matrix.Translation(-origin)@guide.matrix_world
    guide['bbe_repeat_axis']=axis;guide['bbe_axis_space']=space
    curve_tools.refresh(guide)
    backend.restore_first_pose(guide,pose)

# Only repeats opened for editing participate. A file can contain ordinary,
# editable curve arrays and old unfinished repeats; loading it is read-only.
_pending_repeats = {}
_edited_repeats = set()


def repeat_guide(obj):
    if obj is None:
        return None
    candidates = (obj,) if obj.type == 'CURVE' else (
        link.target for link in obj.constraints if link.type == 'FOLLOW_PATH')
    for guide in candidates:
        if (guide and guide.type == 'CURVE' and not guide.library
                and guide.get('bbe_repeat_kind') in {'AXIS', 'EDGE'}):
            return guide
    return None


def _copies(guide):
    # The actual constraint remains authoritative if the guide has been renamed.
    return [obj for obj in bpy.data.objects if obj.constraints and repeat_guide(obj) == guide and obj != guide]


def repeat_targets(objects):
    """Expand a selected temporary guide without changing the selection or scene."""
    targets = []
    for obj in objects:
        targets.extend(_copies(obj) if obj.type == 'CURVE' and repeat_guide(obj) else [obj])
    return list(dict.fromkeys(targets))


def _restore_selection(context, selected, active):
    # add_part may have selected a new object while unpacking station bundles.
    layer = context.view_layer
    for obj in context.selected_objects:
        if obj not in selected:
            obj.select_set(False)
    for obj in selected:
        if layer.objects.get(obj.name) is not None:
            obj.select_set(True)
    if active and layer.objects.get(active.name) is not None:
        layer.objects.active = active
    elif layer.objects.active is None and selected:
        layer.objects.active = next((obj for obj in selected if layer.objects.get(obj.name)), None)


def _bake(context, guides, targets, keep_targets):
    """Detach at evaluated poses; allocate all replacement parts before removing guides."""
    from . import curve_assembly, repeat_removal
    from .group import Group
    from .utils import collection_utils, curve, materials_v2

    context.view_layer.update()
    selected = list(context.selected_objects)
    active = context.view_layer.objects.active
    replacements = {}
    rows = []
    for guide in guides:
        copies = _copies(guide)
        rows.append((guide, list(zip(copies, curve_assembly.evaluated_poses(guide, copies)))))
    retained = set(repeat_targets(targets)) if keep_targets else set()
    created = []
    try:
        with materials_v2.defer_shared_data():
            for guide, poses in rows:
                if not guide.get('bbe_repeat_combined_seeds'):
                    continue
                for obj, _ in poses:
                    if not obj.get('GroupID') or obj in retained:
                        continue
                    entries, _ = Group.extract_cached_data(obj, read_only=True)
                    if not entries:
                        raise ValueError(f'Cannot unpack the repeat station {obj.name}.')
                    members = []
                    for entry in entries.values():
                        world = Group.restore_matrix_world(obj, entry)
                        part = Group.restore_member(obj, entry, world)
                        members.append(part)
                        created.append(part)
                    replacements[obj] = members
    except Exception:
        if created:
            bpy.data.batch_remove(created)
        _restore_selection(context, set(selected), active)
        raise

    deleted = []
    data = []
    destination = curve_assembly.destination(linked=False)
    for guide, poses in rows:
        repeat_removal.forget(guide)
        _pending_repeats.pop(guide.session_uid, None)
        finished = []
        for obj, world in poses:
            if obj in replacements:
                pieces = replacements[obj]
                deleted.append(obj)
            else:
                curve.detach_follower(obj, guide, world)
                pieces = [obj]
            for piece in pieces:
                collection_utils.move_object_into_collection(destination, piece)
            finished.extend(pieces)
        replacements[guide] = finished
        curve_assembly.remove_frame(guide)
        data.append(guide.data)
        deleted.append(guide)

    def mapped(objects):
        return list(dict.fromkeys(part for obj in objects for part in replacements.get(obj, (obj,))))

    results = mapped(targets)
    selected = mapped(selected)
    active = next(iter(mapped([active])), None) if active else None
    bpy.data.batch_remove(deleted)
    for block in set(data):
        if block.users == 0:
            bpy.data.curves.remove(block)
    _restore_selection(context, set(selected), active)
    curve_studio.restore_if_left(context.scene)
    return results


def finish_selected_repeats(context, objects, *, keep_targets=False):
    """Finish just the repeats involved in the next operation, keeping its selection."""
    objects = list(objects)
    guides = list(dict.fromkeys(guide for obj in objects if (guide := repeat_guide(obj))))
    return _bake(context, guides, objects, keep_targets) if guides else objects


def remove_guides_for_delete(context, targets, global_delete):
    """Keep followers at their evaluated poses; leave explicit deletion targets to Blender."""
    guides = [obj for obj in targets if obj.type == 'CURVE' and repeat_guide(obj)
              and (global_delete or len(obj.users_scene) == 1)]
    if not guides:
        return targets
    from . import curve_assembly
    frames = {curve_assembly.frame_for(guide) for guide in guides}
    other = targets.difference(guides, frames)
    _bake(context, guides, other, keep_targets=True)
    return other


def finish_repeat(context, guide):
    if guide is None or repeat_guide(guide) != guide:
        raise ValueError('Select an Axis Repeat or Edge Repeat.')
    return _bake(context, [guide], [guide], False)


def track_repeat(context, guide):
    _edited_repeats.add(guide.session_uid)
    _pending_repeats[guide.session_uid] = (context.scene.session_uid, guide.name)
    if not bpy.app.timers.is_registered(_finish_left_repeats):
        bpy.app.timers.register(_finish_left_repeats, first_interval=.15)


def _finish_left_repeats():
    from . import undo_guard
    wm = bpy.context.window_manager
    if wm.is_interface_locked or not undo_guard.history_ready():
        return .2
    for uid, (scene_uid, name) in tuple(_pending_repeats.items()):
        guide = bpy.data.objects.get(name)
        if guide is None or guide.session_uid != uid:
            guide = next((obj for obj in bpy.data.objects if obj.session_uid == uid), None)
        if guide is None or not repeat_guide(guide):
            _pending_repeats.pop(uid, None)
            continue
        windows = [w for w in wm.windows if w.scene.session_uid == scene_uid]
        if not windows:
            continue
        if any(w.scene.bbe_curve_helper and w.view_layer.objects.active is not None
               and w.view_layer.objects.active.select_get(view_layer=w.view_layer)
               and repeat_guide(w.view_layer.objects.active) == guide for w in windows):
            continue
        with bpy.context.temp_override(window=windows[0]):
            # A real undoable operator gives Undo a chance to recover the editor.
            result = bpy.ops.bbe.finish_repeat('EXEC_DEFAULT', True, guide_name=guide.name, select_copies=False)
        if 'FINISHED' not in result:
            _pending_repeats.pop(uid, None)
    return .15 if _pending_repeats else None


@bpy.app.handlers.persistent
def _history_changed(*_):
    if _edited_repeats and not bpy.app.timers.is_registered(_resume_after_history):
        bpy.app.timers.register(_resume_after_history, first_interval=.1)


def _resume_after_history():
    from . import undo_guard
    if not undo_guard.history_ready():
        return .2
    # Undo can restore the editable guide. Resume only if the user is back
    # inside that editor, so Undo after a selection change stays meaningful.
    for window in bpy.context.window_manager.windows:
        with bpy.context.temp_override(window=window):
            obj = window.view_layer.objects.active
            if obj and obj.select_get(view_layer=window.view_layer) and window.scene.bbe_curve_helper:
                guide = repeat_guide(obj)
                if guide and guide.session_uid in _edited_repeats:
                    track_repeat(bpy.context, guide)
    return None


@bpy.app.handlers.persistent
def _forget_repeats(*_):
    from . import repeat_removal
    repeat_removal.clear()
    _pending_repeats.clear()
    _edited_repeats.clear()
    for timer in (_finish_left_repeats, _resume_after_history):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)


class BBE_OT_finish_repeat(bpy.types.Operator):
    bl_idname = PREFIX + '.finish_repeat'
    bl_label = 'Finish Repeat'
    bl_description = 'Keep the copies in place as independent parts and remove the temporary repeat guide'
    bl_options = {'UNDO'}
    guide_name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    select_copies: bpy.props.BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        guide = (context.scene.objects.get(self.guide_name) if self.guide_name
                 else repeat_guide(context.active_object))
        try:
            parts = finish_repeat(context, guide)
        except (RuntimeError, ValueError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if self.select_copies:
            curve_studio.choose(context, parts)
        return {'FINISHED'}


class BBE_OT_duplicate_axis(bpy.types.Operator):
    bl_idname=PREFIX+'.duplicate_axis';bl_label='Duplicate Along Axis';bl_options={'REGISTER','UNDO'}
    bl_description='Repeat the selected parts along a world axis, then adjust copies, spacing and distance in the axis controls'
    axis:bpy.props.EnumProperty(items=[(a,a,a+' axis') for a in 'XYZ'],default='X',options={'SKIP_SAVE'})
    space:bpy.props.EnumProperty(name="Axis space",items=[("GLOBAL","Global","Use world axes"),("LOCAL","Part Local","Use the active selected part's axes")],default="GLOBAL",options={'SKIP_SAVE'})
    count:bpy.props.IntProperty(default=3,min=1,max=1000)
    @classmethod
    def poll(cls,context):return context.mode=='OBJECT' and bool(backend.selection(context))
    def execute(self,context):
        try:create_axis(context,backend.selection(context),self.axis,self.count,space=self.space)
        except (ValueError,RuntimeError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}

class BBE_OT_repeat_axis(bpy.types.Operator):
    bl_idname=PREFIX+'.repeat_axis';bl_label='Repeat Axis';bl_options={'REGISTER','UNDO'}
    axis:bpy.props.EnumProperty(items=[(a,a,a+' axis') for a in 'XYZ'],default='X',options={'SKIP_SAVE'})
    space:bpy.props.EnumProperty(items=[('KEEP','Current',''),('GLOBAL','Global',''),('LOCAL','Part Local','')],default='KEEP',options={'SKIP_SAVE'})
    def execute(self,context):
        guide=curve_tools.active_curve(context)
        if guide is None:return {'CANCELLED'}
        if self.space=='KEEP':change_axis(guide,self.axis)
        else:change_axis(guide,guide.get('bbe_repeat_axis','X'),self.space)
        return {'FINISHED'}

class BBE_OT_duplicate_edge_path(bpy.types.Operator):
    bl_idname=PREFIX+'.duplicate_edge_path';bl_label='Duplicate Along Edge Path';bl_options={'REGISTER','UNDO'}
    bl_description='Select the parts to copy, then use the edge selector to choose one continuous path; Enter opens the repeat controls'
    @classmethod
    def poll(cls,context):return context.mode=='OBJECT' and bool(backend.selection(context))
    def invoke(self,context,event):
        result=getattr(bpy.ops,PREFIX).curve_from_surface('INVOKE_DEFAULT',purpose='DUPLICATE',repeat_sources=json.dumps([o.name for o in backend.selection(context)]))
        return {'FINISHED'} if result=={'RUNNING_MODAL'} else result

from .edge_trim import BBE_OT_trim_edge

CLASSES=(BBE_OT_finish_repeat,BBE_OT_trim_edge,BBE_OT_duplicate_axis,BBE_OT_repeat_axis,BBE_OT_duplicate_edge_path)
def register():
    from . import repeat_removal
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.app.handlers.load_pre.append(_forget_repeats)
    bpy.app.handlers.depsgraph_update_pre.append(repeat_removal.remember_relinked)
    bpy.app.handlers.undo_pre.append(repeat_removal.clear)
    bpy.app.handlers.redo_pre.append(repeat_removal.clear)
    bpy.app.handlers.undo_post.append(_history_changed)
    bpy.app.handlers.redo_post.append(_history_changed)
def unregister():
    from . import repeat_removal
    _forget_repeats()
    bpy.app.handlers.load_pre.remove(_forget_repeats)
    bpy.app.handlers.depsgraph_update_pre.remove(repeat_removal.remember_relinked)
    bpy.app.handlers.undo_pre.remove(repeat_removal.clear)
    bpy.app.handlers.redo_pre.remove(repeat_removal.clear)
    bpy.app.handlers.undo_post.remove(_history_changed)
    bpy.app.handlers.redo_post.remove(_history_changed)
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
