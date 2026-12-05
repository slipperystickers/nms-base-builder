"""Exercise the sculpted shell through the normal Shape Studio build and save paths."""
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA

shapes = module('shapes')
sculpt = module('shape_sculpt')
studio = module('shape_studio')
assert bpy.ops.bbe.shape_stroke.get_rna_type()
context = bpy.context
area = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def poses(root):
    return {p[shapes.INDEX]: np.array(p.matrix_basis) for p in shapes.shape_parts(root)}


def matches(before, after):
    assert before.keys() == after.keys()
    for slot in before:
        np.testing.assert_allclose(before[slot], after[slot], atol=3e-5)


with context.temp_override(area=area, region=region):
    s = context.scene.bbe_shape
    s.shell = 'SPHERE'
    root = shapes.build(context, new=True)
    original = poses(root)
    changed = set()
    for mode in ('GRAB', 'PINCH', 'EXPAND', 'SHRINK', 'SMOOTH'):
        patch = sculpt.Patch(root)
        i = len(patch.tiles)//2
        radius = 5.
        kwargs = {'drag':np.array([0.,.6,.8])} if mode == 'GRAB' else {}
        patch.brush(mode, i, patch.points[i], radius, .7, **kwargs)
        assert 0 < len(patch.changed) < len(patch.tiles)
        assert all(patch.normals[j] @ patch.normals[i] > 0 for j in patch.changed)
        assert np.max(np.abs(patch.output-patch.tiles)) > .001, mode
        changed.update(patch.surface.slots[j] for j in patch.changed)
        patch.commit()
        before = poses(root)
        shapes.build(context, owner=root)
        matches(before, poses(root))
    assert len(poses(root)) > len(original), 'Sculpt must resample stretched surface coverage'
    for slot,m in poses(root).items():
        scale = np.linalg.norm(m[:3,:3],axis=0)
        assert np.ptp(scale) < 1e-5
        if slot in original and slot not in changed:
            np.testing.assert_allclose(m, original[slot], atol=3e-5)
    patch = sculpt.Patch(root)
    patch.brush('EXPAND',i,patch.points[i],radius,.8)
    patch.cancel()
    matches(before,poses(root))
    patch.marked = {i}
    count = patch.detail('MORE')
    matches(before,poses(root))
    assert count == len(before)+3
    sculpt.save(root, patch.surface, patch.records)
    shapes.build(context,owner=root)
    split = poses(root)
    split_slots = (split.keys()-before.keys()) | {patch.surface.slots[i]}
    assert len(split) == count
    for slot in original.keys()-{patch.surface.slots[i]}:
        np.testing.assert_allclose(split[slot], before[slot], atol=3e-5)
    patch = sculpt.Patch(root)
    patch.marked = {j for j,slot in enumerate(patch.surface.slots) if slot in split_slots}
    assert len(patch.marked) == 4
    assert patch.detail('FEWER') == count-3
    sculpt.save(root,patch.surface,patch.records)
    shapes.build(context,owner=root)
    edit = studio.Gesture(root,'width')
    edit.preview(16)
    edit.commit()
    resized = poses(root)
    shapes.build(context,owner=root)
    matches(resized,poses(root))
    patch = sculpt.Patch(root)
    patch.marked = set(range(20))
    assert patch.detail('FEWER') < len(resized)
    name = root.name
    path = str(QA/'tmp'/'sculpt-roundtrip.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
root = bpy.data.objects[name]
matches(resized,poses(root))
assert root.get(sculpt.KEY)
records = context.scene.nms_main.serialise(objects_only=True)
assert len(records) == len(resized)
assert {r['ObjectID'] for r in records} == {'^CUBEFLOOR'}
native = module('part')
for piece in shapes.shape_parts(root):
    record = native.Part.read_record(piece)
    assert record in records
    matrix = np.array(native.z_compensate @ piece.matrix_world)
    np.testing.assert_allclose(record['Position'], matrix[:3,3], atol=3e-5)
    np.testing.assert_allclose(record['Up'], matrix[:3,1], atol=3e-5)
    np.testing.assert_allclose(record['At'], matrix[:3,2]/np.linalg.norm(matrix[:3,2]), atol=3e-5)
print('PASS: five brushes, rigid transforms, local detail preview/split/merge, cancel, rebuild, resize, reopen and native export',flush=True)

