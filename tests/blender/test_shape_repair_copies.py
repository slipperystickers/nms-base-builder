"""Exercise the pre-fix mirror hierarchy on a saved and reopened 3D shape."""
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes = module('shapes')
copies = module('shape_repair_copies')
ctx = bpy.context
ctx.scene.nms_main.new_file()
s = ctx.scene.bbe_shape
shapes.set_preset(s, 'PROLATE')
shapes.use_id(s, 'CUBEFLOOR')
s.detail, s.size = 1, 1.4
source = shapes.build(ctx, new=True)
source.matrix_world = Matrix.Translation((8, 2, 3)) @ Matrix.Rotation(.7, 4, 'Z') @ Matrix.Scale(.4, 4)
ctx.view_layer.update()
pieces = shapes.shape_parts(source)
count = len(pieces)
assert count > 0 and not copies.needs_repair(source)


def clone(obj):
    result = obj.copy()
    ctx.scene.collection.objects.link(result)
    return result


# Reproduce the old bug without depending on the live mirror operators.
x = Matrix.Diagonal((-1., 1., 1., 1.))
other = clone(source)
other.matrix_world = x @ source.matrix_world @ x
dupes = [clone(p) for p in pieces]
for p, copy in zip(pieces, dupes):
    copy.matrix_world = x @ p.matrix_world @ x
ctx.view_layer.update()
assert copies.needs_repair(source)
assert not copies.needs_repair(other)


def poses(objects):
    ctx.view_layer.update()
    return np.array([np.asarray(obj.matrix_world) for obj in objects])


def reject():
    objects = list(ctx.scene.objects)
    old = poses(objects)
    try:
        copies.repair(source)
        raise AssertionError('Accepted an unsafe repair')
    except ValueError:
        pass
    assert all(p.parent == source for p in pieces + dupes)
    assert list(ctx.scene.objects) == objects
    np.testing.assert_array_equal(poses(objects), old)


# Never guess among identical empty controllers, partial sets, or hand edits.
decoy = clone(other)
reject()
decoy.location.x += 7
dupes[0][shapes.INDEX] = dupes[1][shapes.INDEX]
reject()
dupes[0][shapes.INDEX] = pieces[0][shapes.INDEX]
dupes[0].location.z += .25
reject()
dupes[0].location.z -= .25
expected = poses(pieces + dupes)
names = [obj.name for obj in [source, other, decoy, *pieces, *dupes]]
path = str(QA/'legacy-shape-copy.blend')
bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
source, other, decoy, *panels = [bpy.data.objects[name] for name in names]
n = len(ctx.scene.objects)
assert copies.repair(source, panels[-1]) == [other, source]
assert len(ctx.scene.objects) == n and not decoy.children
assert shapes.shape_parts(source) == panels[:count]
assert shapes.shape_parts(other) == panels[count:]
assert not copies.needs_repair(source) and not copies.needs_repair(other)
assert shapes.decode(other['bbe_shape_mirror']) == x
assert all(np.allclose(p.matrix_basis, shapes.decode(p[shapes.FRAME]), atol=2e-5) for p in panels)
np.testing.assert_allclose(poses(panels), expected, rtol=0., atol=2e-5)
assert np.linalg.det(poses(panels)).min() > 0.
shapes.choose(ctx, [other])
assert set(ctx.selected_objects) == {other, *panels[count:]}
# A subsequent gesture must use the recovered frames and leave the source alone.
studio = module('shape_studio')
for pinch in (12., 0.):
    edit = studio.Gesture(other, 'pinch')
    edit.preview(pinch)
    edit.commit()
    np.testing.assert_allclose(poses(panels[:count]), expected[:count], rtol=0., atol=2e-5)
    if pinch:
        assert not np.allclose(poses(panels[count:]), expected[count:])
shapes.build(ctx, owner=other)
np.testing.assert_allclose(poses(panels), expected, rtol=0., atol=2e-5)

# A previously moved empty no longer marks the location of the mirrored pieces.
# Recover from the panels alone. The unrelated empty should stay exactly in place.
bpy.ops.wm.open_mainfile(filepath=path)
source, other, decoy, *panels = [bpy.data.objects[name] for name in names]
other.location.y += 2.
other.rotation_euler.z += .6
other.scale *= .9
stale = poses([other, decoy])
shapes.choose(ctx, [panels[-1]])
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
with ctx.temp_override(area=area, region=region):
    assert bpy.ops.bbe.shape_action(action='SEPARATE_COPIES') == {'FINISHED'}
recovered = shapes.selected_root(ctx)
assert recovered not in {source, other, decoy} and len(ctx.scene.objects) == n+1
assert shapes.decode(recovered['bbe_shape_mirror']) == x
assert set(ctx.selected_objects) == {recovered, *panels[count:]}
assert shapes.shape_parts(source) == panels[:count]
np.testing.assert_array_equal(poses([other, decoy]), stale)
np.testing.assert_allclose(poses(panels), expected, rtol=0., atol=2e-5)
edit = studio.Gesture(recovered, 'pinch')
edit.preview(12.)
edit.commit()
np.testing.assert_allclose(poses(panels[:count]), expected[:count], rtol=0., atol=2e-5)
assert not np.allclose(poses(panels[count:]), expected[count:])

# Plain duplicates can also lose their original controller.
bpy.ops.wm.open_mainfile(filepath=path)
source, other, decoy, *panels = [bpy.data.objects[name] for name in names]
for original, duplicate in zip(panels[:count], panels[count:]):
    duplicate.matrix_world = Matrix.Translation((-3, 2, 1)) @ original.matrix_world
expected = poses(panels)
recovered, original = copies.repair(source, panels[-1])
assert original == source and 'bbe_shape_mirror' not in recovered
assert shapes.shape_parts(recovered) == panels[count:]
np.testing.assert_allclose(poses(panels), expected, rtol=0., atol=2e-5)
report('shape_repair_copies', dict(parts_per_copy=count, reopen=True, edit=True, unsafe_rejected=True,
                                   recovered_missing=True))
