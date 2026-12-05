"""Native power-door motion for the viewport circuit tester."""
import math
import re
import time
from pathlib import Path

import bpy
import numpy as np
from .door_circuit import DOORS
from .utils import mirror_pivot

# A full movement fits between two simulator ticks. The trajectory is sampled
# from the game's DoorJNT clip; the tester uses its own playback speed.
TRAVEL_SECONDS = .85
BANK = Path(__file__).parent / 'resources' / 'circuit_doors.npz'


def material_key(name):
    return re.sub(r'\.\d{3}$', '', name).upper()


class DoorMotion:
    def __init__(self, obj, transforms, poses, pose):
        self.obj = obj
        self.transforms = transforms
        self.poses = poses
        self.position = self.target = float(pose)
        self.origin = self.position
        self.started = 0.0

    def retarget(self, target, now):
        if self.target != target:
            self.origin = self.position
            self.started = now
            self.target = float(target)

    def apply(self, now, force=False):
        poses = self.poses
        distance = min(abs(self.target-self.origin), max(0., now-self.started)/TRAVEL_SECONDS)
        position = self.origin + math.copysign(distance, self.target-self.origin)
        if force or position != self.position:
            self.position = position
            sample = position*(len(poses)-1)
            i = int(sample)
            values = poses[i] + (poses[min(i+1,len(poses)-1)]-poses[i])*(sample-i)
            for transform, value in zip(self.transforms, values):
                transform.inputs['Translation'].default_value = value[:3]
                transform.inputs['Rotation'].default_value = value[3:]
            if self.obj.get('ObjectID') == 'BUILDDOOR':
                # DoorOpen and DoorClose are mutually exclusive native indicators.
                for indicator, enabled in zip(self.transforms[-2:], (self.target, 1-self.target)):
                    indicator.inputs['Scale'].default_value = (enabled,)*3
        return abs(self.position-self.target) > .00001


GROUP_TAG = 'bbe_circuit_preview'
LEGACY_GROUP = re.compile(r'BBE circuit (?:door motion|switch pose)(?:\.\d+)?')


def recover_previews(active_groups=()):
    """Discard transient geometry restored by autosave, recovery or undo."""
    groups = set()
    sources = set()
    for group in bpy.data.node_groups:
        if group.library or group in active_groups:
            continue
        tagged = group.get(GROUP_TAG)
        if not tagged and not LEGACY_GROUP.fullmatch(group.name):
            continue
        if group.bl_idname != 'GeometryNodeTree':
            continue
        inputs = {node.inputs['Object'].default_value for node in group.nodes
                  if node.bl_idname == 'GeometryNodeObjectInfo'}
        if not tagged and not (inputs and all(obj and obj.name.startswith('BBE door preview geometry')
                                              for obj in inputs)):
            continue
        groups.add(group)
        sources.update(obj for obj in inputs if obj and obj.library is None and not obj.users_collection
                       and obj.type == 'MESH' and obj.name.startswith('BBE door preview geometry'))
    if not groups:
        return
    users = bpy.data.user_map(subset=groups, value_types={'OBJECT'})
    for obj in set().union(*users.values()):
        if obj.library is None:
            for mod in list(obj.modifiers):
                if mod.type == 'NODES' and mod.node_group in groups:
                    obj.modifiers.remove(mod)
    meshes = {obj.data for obj in sources if obj.data.library is None}
    # Respect other references when a user has kept a copy of a helper.
    for items in (groups, sources, meshes):
        unused = [item for item in items if item.users == 0]
        if unused:
            bpy.data.batch_remove(unused)


class DoorPreview:
    def __init__(self):
        self.motions = {}
        self.groups = []
        self.sources = {}
        self.scratch = []

    def new_group(self, name):
        group = bpy.data.node_groups.new(name, 'GeometryNodeTree')
        group[GROUP_TAG] = True
        self.groups.append(group)
        return group

    def source(self, bank, key, obj):
        materials = tuple(slot.material for slot in obj.material_slots)
        cache_key = key, materials
        if cache_key in self.sources:
            return self.sources[cache_key]
        mesh = bpy.data.meshes.new('BBE door preview')
        self.scratch.append(mesh)
        faces = bank[key+'tri']
        mesh.from_pydata(bank[key+'xyz'].tolist(), [], faces.tolist())
        uv = bank[key+'uv'][faces.ravel()]
        mesh.uv_layers.new(name='UVMap').uv.foreach_set('vector', uv.ravel())
        by_name = {material_key(m.name):m for m in materials if m}
        fallback = next(iter(by_name.values()), None)
        if fallback:
            for name in bank[key+'mats']:
                mesh.materials.append(by_name.get(str(name), fallback))
            mesh.polygons.foreach_set('material_index',bank[key+'slot'].astype('i4'))
        mesh.update()
        source = bpy.data.objects.new('BBE door preview geometry', mesh)
        self.sources[cache_key] = source
        return source

    def build(self, study):
        doors = [obj for obj,pid in study.ids.items() if pid in DOORS and obj.type == 'MESH']
        from .builder_v2 import MESH_SOURCE_TAG
        for personnel in (False, True):
            parts = [obj for obj in doors if (study.ids[obj] == 'BUILDDOOR') == personnel]
            if not parts:
                continue
            path = BANK.with_name('circuit_personnel_door.npz') if personnel else BANK
            with np.load(path, allow_pickle=False) as bank:
                poses = bank['poses']
                if not personnel:
                    # Convert the native overhead joint into object-space transforms.
                    angle, y, z = poses.T
                    transforms = np.zeros((len(poses), 1, 6), dtype='f4')
                    transforms[:,0,1] = y - y[0]*np.cos(angle)
                    transforms[:,0,2] = z - y[0]*np.sin(angle)
                    transforms[:,0,3] = angle
                    poses = transforms
                for obj in parts:
                    pid = study.ids[obj]
                    variant = pid[-2].lower() if pid.endswith('0') else 'b'
                    lod = 0 if obj.data.get(MESH_SOURCE_TAG) or len(obj.material_slots)>1 else 2
                    prefix = f'{pid}{lod}' if personnel else f'{pid[0]}{variant}{lod}'
                    self.build_motion(obj, pid, bank, prefix, poses, study)

    def build_motion(self, obj, pid, bank, prefix, poses, study):
        group = self.new_group('BBE circuit door motion')
        group.interface.new_socket(name='Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
        join = group.nodes.new('GeometryNodeJoinGeometry')
        transforms = []
        for moving in range(poses.shape[1]+1):
            node = group.nodes.new('GeometryNodeObjectInfo')
            node.transform_space = 'ORIGINAL'
            node.inputs['Object'].default_value = self.source(bank,prefix+str(moving)+'_',obj)
            geo = node.outputs['Geometry']
            if moving:
                transform = group.nodes.new('GeometryNodeTransform')
                transforms.append(transform)
                group.links.new(geo,transform.inputs['Geometry'])
                geo = transform.outputs['Geometry']
            group.links.new(geo,join.inputs['Geometry'])
        result = join.outputs['Geometry']
        if mirror_pivot.is_normalized(obj):
            offset = group.nodes.new('GeometryNodeTransform')
            offset.inputs['Translation'].default_value = mirror_pivot.pivot(pid)
            group.links.new(result,offset.inputs['Geometry'])
            result = offset.outputs['Geometry']
        out = group.nodes.new('NodeGroupOutput')
        group.links.new(result,out.inputs['Geometry'])
        mod = obj.modifiers.new('Circuit test door','NODES')
        mod.show_render = mod.show_in_editmode = False
        mod.node_group = group
        obj.modifiers.move(len(obj.modifiers)-1,0)
        motion = DoorMotion(obj,transforms,poses,not study.powered(obj))
        motion.apply(time.monotonic(),force=True)
        self.motions[obj] = motion

    def sync(self, study):
        now = time.monotonic()
        for obj, motion in self.motions.items():
            motion.retarget(not study.powered(obj),now)

    def frame(self):
        now = time.monotonic()
        moving = False
        for motion in self.motions.values():
            moving |= motion.apply(now)
        return moving

    def close(self):
        if not self.groups and not self.scratch:
            return
        # A user can duplicate or delete a door during a test. Find every
        # surviving modifier that still references one of our temporary groups.
        groups = set(self.groups)
        for obj in bpy.data.objects:
            for mod in list(obj.modifiers):
                if mod.type == 'NODES' and mod.node_group in groups:
                    obj.modifiers.remove(mod)
        bpy.data.batch_remove([*self.groups,*self.sources.values(),*self.scratch])
        self.motions.clear()
        self.groups.clear()
        self.sources.clear()
        self.scratch.clear()

