"""Transactional surface editing of game parts. Only Done changes ownership."""
import json
import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import shapes, shape_bend, shape_surface, shape_layers
from .utils import materials_v2
from .group import Group
from .shape_layout import MAX_PARTS

RIG = 'bbe_grid_surface'
SLOT = 'bbe_grid_slot'
DATA = 'bbe_grid_state'


def selected(context):
    obj = context.active_object
    if obj and obj.select_get():
        return next((o for o in (obj,obj.parent) if o and o.get(RIG)),None)


def _parents():
    # Blender's Object.children and children_recursive both scan the file.
    # The set is local to each pass because binding changes parent links.
    return {o.parent for o in bpy.data.objects if o.parent}


def targets(context):
    """Resolve loose parts, groups and whole Shape Studio controllers."""
    from .duplication_tools import repeat_targets
    items = repeat_targets(context.selected_objects)
    objects = []
    for obj in items:
        if obj.get(shapes.HELPER):
            continue
        if obj.get(shapes.ROOT):
            objects.extend(shapes.shape_parts(obj))
        elif len(items)==1 and shapes.INDEX in obj and obj.parent and obj.parent.get(shapes.ROOT):
            objects.extend(shapes.shape_parts(obj.parent))
        else:
            objects.append(obj)
    objects = tuple(dict.fromkeys(objects))
    roots = {o.parent for o in objects if shapes.INDEX in o and o.parent and o.parent.get(shapes.ROOT)}
    for root in roots:
        if root.get(shape_surface.DRAFT):
            raise ValueError('Finish or cancel the sculpt draft first.')
        if root.library or root.override_library or root.parent or root.constraints or root.animation_data:
            raise ValueError('Select an editable shape with no external attachments.')
        parts = set(shapes.shape_parts(root))
        if not parts.issubset(objects):
            raise ValueError('Select the whole shape, then use Paint area to work on a section.')
        if set(root.children)-parts-{shape_surface.control(root)}:
            raise ValueError('Release the extra attachments on this shape first.')
    if not objects or (len(objects)<2 and not objects[0].get('GroupID')):
        raise ValueError('Select a shape, a Builder group or multiple game parts.')
    parents = _parents()
    for obj in objects:
        shape_bend._validate(obj,roots,parents=parents)
        if obj.name not in context.view_layer.objects or not obj.visible_get(viewport=context.space_data):
            raise ValueError('Show all selected parts before editing the surface.')
    return objects,roots


def measure(parts,matrices,faces):
    centers,normals,sizes,axes = [],[],[],[]
    cache = {}
    parents = _parents()
    for obj,world,face in zip(parts,matrices,faces):
        # Helpers can extend a part's footprint. Never share composite
        # measurements with another instance of the same underlying mesh.
        if obj in parents:
            (w,h),correction = shapes.part_face(obj,face)
        else:
            key = (obj.data, face, bool(obj.get('bbe_shape_reflected_tile')), obj.get('ObjectID'))
            if key not in cache:
                cache[key] = shapes.part_face(obj,face)
            (w,h),correction = cache[key]
        frame = world @ correction.inverted()
        x,y,z = [frame.col[k].to_3d() for k in range(3)]
        centers.append(frame.translation)
        normals.append(z.normalized())
        sizes.append((w*x.length,h*y.length))
        axes.append(x.normalized())
    return tuple(map(np.asarray,(centers,normals,sizes,axes)))


def originals(rig):
    from . import shape_grid_refine as adaptive
    return sorted((o for o in rig.children if SLOT in o and adaptive.EXTRA not in o),key=lambda o:o[SLOT])


def release(context,rig):
    from . import shape_grid_refine as adaptive
    parts = list(rig.children)
    adaptive.release(rig)
    for obj in parts:
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = world
        obj.pop(SLOT,None)
    bpy.data.objects.remove(rig,do_unlink=True)
    shapes.choose(context,parts)
    context.view_layer.update()


class Preview:
    """Temporary linked meshes, with no game IDs. Reuse them while dragging."""
    def __init__(self):
        self.pool = []
        self.split = set()

    def sync(self,context,state):
        for i in self.split-state.patches.keys():
            state.parts[i].matrix_world = state.full_pose(i)
        self.split = set(state.patches)
        used = 0
        for i,poses in state.patches.items():
            source = state.parts[i]
            source.matrix_world = poses[0]
            for pose in poses[1:]:
                if used==len(self.pool):
                    obj = bpy.data.objects.new('Surface Grid preview',source.data)
                    self.pool.append(obj)
                    obj.hide_select = obj.hide_render = True
                    source.users_collection[0].objects.link(obj)
                    if context.space_data and getattr(context.space_data,'local_view',None):
                        obj.local_view_set(context.space_data,True)
                obj = self.pool[used]
                if state.lookup.get(obj)!=i:
                    obj.data = source.data
                    obj.color = source.color
                    for slot,original in zip(obj.material_slots,source.material_slots):
                        slot.link = original.link
                        if original.link=='OBJECT':
                            slot.material = original.material
                    state.lookup[obj] = i
                if obj.hide_viewport:
                    obj.hide_viewport = False
                obj.matrix_world = pose
                used += 1
        for obj in self.pool[used:]:
            if not obj.hide_viewport:
                obj.hide_viewport = True
        context.view_layer.update()

    def clear(self,state):
        if self.pool:
            for obj in self.pool:
                state.lookup.pop(obj,None)
            bpy.data.batch_remove(self.pool)
            self.pool.clear()
        self.split.clear()


class Session:
    def __init__(self,context,objects=(),roots=(),rig=None):
        self.rig = rig
        self.made,self.groups,self.hidden = [],set(),[]
        self.parts,self.initial = [],[]
        self.roots,self.objects = set(roots),objects
        self.selection = list(context.selected_objects)
        self.active = context.view_layer.objects.active
        self.closed = False
        self.preview = None
        self.patches = {}
        try:
            self._begin(context)
        except Exception:
            self.cancel(context)
            raise

    def _hide(self,obj):
        self.hidden.append((obj,obj.hide_get()))
        obj.hide_set(True)

    def _begin(self,context):
        from . import shape_grid_refine as adaptive
        from .shape_grid_geometry import Grid
        context.view_layer.update()
        rig = self.rig
        data = {}
        if rig:
            data = json.loads(rig[DATA])
            self.parts = originals(rig)
            if (len(self.parts)!=len(data['rest']) or any(o[SLOT]!=i for i,o in enumerate(self.parts))):
                raise ValueError('Surface pieces are missing. Release the remaining parts before editing again.')
            self.rest = [rig.matrix_world @ shapes.decode(m) for m in data['rest']]
            self.faces = data['faces']
            for obj in rig.children:
                if adaptive.EXTRA in obj:
                    self._hide(obj)
        else:
            from .duplication_tools import repeat_guide
            with materials_v2.defer_shared_data():
                for obj in self.objects:
                    if repeat_guide(obj):
                        raise ValueError('Finish this repeat before editing its surface.')
                    if not obj.get('GroupID'):
                        self.parts.append(obj)
                        continue
                    entries,_ = Group.extract_cached_data(obj,read_only=True)
                    if not entries:
                        raise ValueError('The group has no editable members.')
                    for entry in entries.values():
                        member = Group.restore_member(obj,entry,Group.restore_matrix_world(obj,entry))
                        self.made.append(member)
                        self.parts.append(member)
                    self.groups.add(obj)
                    self._hide(obj)
            context.view_layer.update()
            self.rest = [obj.matrix_world.copy() for obj in self.parts]
            outside = {root:shapes.resolved_part_face(root) for root in self.roots}
            self.faces = [outside.get(o.parent,'AUTO') for o in self.parts]
        count = len(self.parts)
        if not 2<=count<=MAX_PARTS:
            raise ValueError(f'Choose between 2 and {MAX_PARTS:,} parts.')
        self.initial = [o.matrix_basis.copy() for o in self.parts]
        self.lookup = {o:i for i,o in enumerate(self.parts)}
        self.groups_by_part = data.get('groups') if rig else [
            o.parent.name if o.parent in self.roots else '' for o in self.parts]
        self.grid = Grid(*measure(self.parts,self.rest,self.faces),groups=self.groups_by_part)
        self.rest_array = np.asarray(self.rest)
        self.eligible = adaptive.eligible_mask(self.parts)
        self.budget = adaptive.limit(rig or {},count,cap=240)-count
        self.fill = data.get('fill',True)
        self.can_refine = bool(self.eligible.any()) and self.budget>=3
        # Old mixed selections stored False even though no switch was offered.
        legacy_mixed = rig and 'groups' not in data and len({o.get('ObjectID') for o in self.parts})>1
        self.auto = self.can_refine and (not rig or legacy_mixed or adaptive.enabled(rig))
        self.density = data.get('density',5)
        self.mask = np.asarray(data.get('mask',[True]*count),dtype=bool)
        self.pin = data.get('pin',False)
        self.points = self.grid.centers.copy()
        self.normals = self.grid.normals.copy()
        self.deltas = np.tile(np.eye(4),(count,1,1))
        if rig:
            frame = np.asarray(rig.matrix_world)
            self.points = np.asarray(data['points'])@frame[:3,:3].T+frame[:3,3]
            self.deltas = frame @ np.asarray(data['deltas']) @ np.linalg.inv(frame)
            self.normals = np.einsum('nij,nj->ni',self.deltas[:,:3,:3],self.grid.normals)
            self.normals /= np.linalg.norm(self.normals,axis=1,keepdims=True)
            self.display(context)
        self.count = count
        self.estimate()

    def changed(self):
        return np.max(np.abs(self.deltas-np.eye(4)),axis=(1,2))>1.e-6

    def estimate(self):
        from . import shape_grid_tiles
        self.patches = (shape_grid_tiles.plan(self.grid,self.points,self.normals,self.eligible,
                        self.changed(),self.budget,self.rest_array,self.fill) if self.auto else {})
        self.count = len(self.parts)+sum(len(group)-1 for group in self.patches.values())

    def full_pose(self,i):
        return Matrix(self.deltas[i].tolist()) @ self.rest[i]

    def start_preview(self,context):
        self.preview = Preview()
        self.preview.sync(context,self)

    def refresh_preview(self,context):
        self.estimate()
        if self.preview:
            self.preview.sync(context,self)

    def display(self,context,indices=None):
        if indices is None:
            indices = range(len(self.parts))
        for i in indices:
            self.parts[i].matrix_world = self.full_pose(i)
        if self.preview:
            self.refresh_preview(context)
        else:
            context.view_layer.update()

    def apply(self,context,points):
        normals,deltas = self.grid.solve(points,fill=self.fill,mask=self.mask,pin=self.pin)
        edit = self.mask.copy()
        if self.pin:
            edit &= ~self.grid.pins(self.mask)
        changed = edit & (np.max(abs(deltas-self.deltas),axis=(1,2))>1.e-9)
        self.points[edit] = points[edit]
        self.deltas[edit] = deltas[edit]
        self.normals[edit] = normals[edit]
        self.display(context,np.flatnonzero(changed).tolist())

    def snapshot(self):
        return (self.points.copy(),self.normals.copy(),self.deltas.copy(),self.mask.copy(),
                self.pin,self.fill,self.auto,self.density)

    def restore(self,context,state):
        self.points,self.normals,self.deltas,self.mask,self.pin,self.fill,self.auto,self.density = state
        self.display(context)
        if not self.preview:
            self.estimate()

    def cancel(self,context):
        if self.closed:
            return
        if self.preview:
            self.preview.clear(self)
        for obj,matrix in zip(self.parts,self.initial):
            obj.matrix_basis = matrix
        for obj,hidden in self.hidden:
            obj.hide_set(hidden)
        if self.made:
            bpy.data.batch_remove(self.made)
        for obj in self.selection:
            obj.select_set(True)
        context.view_layer.objects.active = self.active
        context.view_layer.update()
        self.closed = True

    def commit(self,context):
        from . import shape_grid_refine as adaptive
        if self.closed:
            raise ValueError('This edit has already ended.')
        self.estimate()
        poses = [self.full_pose(i) for i in range(len(self.parts))]
        rig = self.rig
        fresh = rig is None
        if fresh:
            rig = bpy.data.objects.new('Surface Grid',None)
            context.collection.objects.link(rig)
            rig.empty_display_size = self.grid.spacing*.25
            rig.location = Vector(self.grid.centers.mean(axis=0))
            rig[RIG] = True
            context.view_layer.update()
        before = [(obj.parent,obj.matrix_parent_inverse.copy(),obj.matrix_basis.copy()) for obj in self.parts]
        old_auto = rig.get(adaptive.AUTO)
        try:
            inv = rig.matrix_world.inverted()
            local = np.asarray(inv)
            record = json.dumps(dict(
                rest=[shapes.encode(inv@m) for m in self.rest],faces=self.faces,
                points=(self.points@local[:3,:3].T+local[:3,3]).tolist(),
                deltas=(local@self.deltas@np.asarray(rig.matrix_world)).tolist(),
                groups=self.groups_by_part,mask=self.mask.tolist(),fill=self.fill,density=self.density,pin=self.pin),separators=(',',':'))
            if fresh:
                for i,obj in enumerate(self.parts):
                    obj.parent = rig
                    obj.matrix_parent_inverse = Matrix.Identity(4)
                    obj.matrix_basis = inv @ poses[i]
                    obj[SLOT] = i
            context.view_layer.update()
            rig[adaptive.AUTO] = self.auto
            adaptive.apply_patches(context,rig,self.parts,poses,self.patches)
        except Exception:
            for obj,(parent,inverse,basis) in zip(self.parts,before):
                obj.parent = parent
                obj.matrix_parent_inverse = inverse
                obj.matrix_basis = basis
                if fresh:
                    obj.pop(SLOT,None)
            if fresh:
                bpy.data.objects.remove(rig,do_unlink=True)
            elif old_auto is not None:
                rig[adaptive.AUTO] = old_auto
            context.view_layer.update()
            raise
        if self.preview:
            self.preview.clear(self)
        for obj in rig.children:
            if adaptive.EXTRA in obj:
                obj.hide_set(False)
        rig[DATA] = record
        self.closed = True
        if self.roots:
            parents = _parents()
            for obj in self.parts:
                if shapes.INDEX in obj:
                    for key in (shapes.INDEX,shapes.FRAME,shape_layers.UV):
                        obj.pop(key,None)
                    if obj in parents:
                        for child in obj.children_recursive:
                            child.pop(shapes.HELPER,None)
            for root in self.roots:
                control = shape_surface.control(root)
                if control:
                    shape_surface.erase([control])
        if self.roots or self.groups:
            bpy.data.batch_remove(self.roots|self.groups)
        context.view_layer.update()
        shapes.choose(context,[self.parts[0]])
        return rig
