"""Reopen a legacy bend fitted to translated shared geometry and recover its controls."""
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).parent))
from test_support import QA, module, report

builder = module('builder_v2')
bend = module('shape_bend')
recovery = module('shape_bend_recovery')
context = bpy.context
pid = 'QA_BEND_PANEL'
asset = QA / 'tmp' / 'recover-reference.blend'
project = QA / 'tmp' / 'recover-displaced-bend.blend'
native = bpy.data.meshes.new('Native panel')
native.from_pydata([(-1, -.5, .125), (1, -.5, .125), (1, .5, .125), (-1, .5, .125)],
                   [], [(0, 1, 2, 3)])
native.materials.append(bpy.data.materials.new('Native surface'))
source = bpy.data.objects.new('Native model', native)
bpy.data.libraries.write(str(asset), {source})
bpy.data.objects.remove(source, do_unlink=True)
index = {pid: str(asset)}
mesh = builder.load_high_res_mesh(pid, index, force=True)

def panel(name, location, colour):
    obj = bpy.data.objects.new(name, mesh)
    context.collection.objects.link(obj)
    obj.location = location
    obj['ObjectID'] = pid
    obj['UserData'] = colour
    obj.color = (0.25, 0.5, 0.75, 1)
    return obj

parts = [panel('Ribbon panel ' + str(i), (4 + 2*i, 7, -3), i) for i in range(4)]
neighbor = panel('Other build', (33, 44, 22), 99)
neighbor.material_slots[0].link = 'OBJECT'
neighbor.material_slots[0].material = bpy.data.materials.new('Keep my finish')
context.view_layer.update()
pick = Vector((4, 7, -3 + .125))
normal = Vector((0, 0, 1))
gold = np.asarray(bend.prepare(context, parts, pick, normal)['surface']['grid'])

# Simulate the older file precisely: local vertices were displaced, the
# chosen face position was correct, and the guide was a visible wire mesh.
mesh.transform(Matrix.Translation((124.5, -311.25, 82.75)))
del mesh[builder._HD_FRAME]
mesh.update()
bad = bend.prepare(context, parts, pick, normal)
assert not recovery.near_pick(bad['surface'])
rig = bend.commit(context, bad)
cage = bpy.data.meshes.new('Legacy wire cage')
points = bend.local_grid(rig)
edges = [(i, i+1) for i in range(0, len(points), 2)]
edges.extend((i, i+2) for i in range(len(points)-2))
cage.from_pydata(points, edges, [])
rig.data = cage

# A saved user edit must travel with its handle when the rest grid is refitted.
handle = 4
bend.set_point(context, rig, handle, bend.grid(rig)[handle] + Vector((0, 0, .375)))
saved_edit = np.asarray(bend.local_grid(rig)) - np.asarray(bend.surface(rig)['grid'])
assert abs(saved_edit[handle, 2] - .375) < 1e-5
neighbor_points = np.asarray([neighbor.matrix_world @ v.co for v in mesh.vertices])
name = rig.name
bpy.ops.wm.save_as_mainfile(filepath=str(project))
bpy.ops.wm.open_mainfile(filepath=str(project))

rig = bpy.data.objects[name]
neighbor = bpy.data.objects['Other build']
old_mesh = neighbor.data
assert rig.data.edges and not recovery.near_pick(bend.surface(rig))
assert all(p.data == old_mesh for p in bend.members(rig))
with patch.object(builder, 'get_asset_index', return_value=index):
    assert recovery.restore(context, rig)
    assert recovery.near_pick(bend.surface(rig))
    assert not rig.data.edges
    assert np.allclose(bend.surface(rig)['grid'], gold, rtol=0, atol=1e-5)
    assert np.allclose(bend.local_grid(rig), gold + saved_edit, rtol=0, atol=1e-5)
    members = bend.members(rig)
    assert all(p.data != old_mesh for p in members)
    assert [(p['ObjectID'], p['UserData']) for p in members] == [(pid, i) for i in range(4)]
    assert all(np.allclose(p.color, (.25, .5, .75, 1)) for p in members)
    assert max((p.matrix_world.translation - pick).length for p in members) < 8
    assert neighbor.data == old_mesh and neighbor.parent is None and neighbor['UserData'] == 99
    assert neighbor.material_slots[0].material.name == 'Keep my finish'
    assert np.allclose([neighbor.matrix_world @ v.co for v in neighbor.data.vertices],
                       neighbor_points, rtol=0, atol=1e-5)

    recovered_grid = rig.data
    recovered_poses = [p.matrix_world.copy() for p in members]
    assert not recovery.restore(context, rig)
    assert rig.data == recovered_grid and [p.matrix_world for p in members] == recovered_poses

report('shape_bend_recovery', {'legacyFileReopened': True, 'controlsOnOriginalFace': True,
       'savedHandleEdit': True, 'neighborPreserved': True, 'idempotent': True})
