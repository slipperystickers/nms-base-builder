"""Blank dimensions and deformation, independent of native-part generation."""
import sys
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, QA

ctx = bpy.context
bl, edit, studio, surface, deform, shapes = map(module, (
    'shape_blanks', 'shape_blank_edit', 'shape_studio', 'shape_surface', 'shape_deform', 'shapes'))
pos = surface.positions
action = bpy.ops.bbe.shape_action
exact = bpy.ops.bbe.shape_exact


def exported():
    ctx.view_layer.update()
    return addon.BUILDER.serialise(for_save=True)['Objects']


def change(key, value):
    assert exact(field=key, value=value) == {'FINISHED'}, key


def reopen(obj):
    name = obj.name
    path = str(QA / 'tmp' / 'blank-parameters.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    return ctx.scene.objects[name]


ctx.scene.nms_main.new_file()
with patch.object(shapes, 'build', side_effect=AssertionError('Tried to populate a blank')):
    for kind, _ in bl.KINDS:
        obj = bl.create(ctx, kind)
        s = obj.bbe_shape
        before = pos(obj.data)
        start = np.array(deform.dimensions(s))
        assert action(action='SHAPE') == {'FINISHED'}
        assert studio.valid_root(ctx) == obj and shapes.selected_root(ctx) is None
        assert studio.fields(s) == ('width', 'depth', 'height', 'parent_size')
        for key, value in zip(studio.fields(s), (5., 5.5, 7.25)):
            change(key, value)
        resized = before * (np.array(deform.dimensions(s)) / start)
        np.testing.assert_allclose(pos(obj.data), resized, atol=2e-6)
        assert action(action='DEFORM') == {'FINISHED'}
        change('pinch', 20)
        change('bend', 25)
        change('twist', -17)
        change('pinch_center', 44)
        assert action(action='ADD_BEND') == {'FINISHED'}
        change('point_0', 15)
        assert action(action='PLANE_Y') == {'FINISHED'}
        np.testing.assert_allclose(pos(obj.data), deform.map_points(resized, s), atol=4e-6)
        assert action(action='REMOVE_POINT') == {'FINISHED'}
        assert not s.deform_points
        np.testing.assert_allclose(pos(obj.data), deform.map_points(resized, s), atol=4e-6)
        if kind == 'CONE':
            gesture = studio.Gesture(obj, 'tip_offset')
            gesture.preview(Vector((1., .75, -.9)))
            gesture.commit()
            np.testing.assert_allclose(pos(obj.data), deform.map_points(resized, s), atol=4e-6)
            assert action(action='RESET_TIP') == {'FINISHED'}
        assert action(action='RESTORE_PIECES') == {'CANCELLED'}
        assert bpy.ops.bbe.shape_option(field='fill_gaps', step=1) == {'CANCELLED'}
        assert action(action='HOME') == {'FINISHED'}
    assert not exported()
print('PASS all solids, exact dimensions, bend, twist, pinch, centers, extra control, plane, cone tip, no parts')

ctx.scene.nms_main.new_file()
obj = bl.create(ctx, 'OBLATE')
obj.scale = (-1.5, .75, 1.25)
obj.rotation_euler.z = .5
obj.location = (3., 1., -7.)
assert action(action='SHAPE') == {'FINISHED'}
scale = studio.Gesture(obj, 'parent_size')
scale.preview(1.5)
np.testing.assert_allclose(obj.scale, [-3, 1.5, 2.5])
scale.cancel()
np.testing.assert_allclose(obj.scale, [-1.5, .75, 1.25])
original = pos(obj.data)
copy = obj.copy()
ctx.collection.objects.link(copy)
bl._focus(ctx, [copy])
gesture = studio.Gesture(copy, 'height')
gesture.preview(4)
assert copy.data != obj.data
gesture.cancel()
assert copy.data == obj.data
change('height', 5.25)
assert copy.data != obj.data
np.testing.assert_array_equal(pos(obj.data), original)
assert obj.bbe_shape.height != copy.bbe_shape.height
bl._focus(ctx, [obj, copy])
assert not studio.valid_root(ctx)
assert action(action='DEFORM') == {'CANCELLED'}
bl._focus(ctx, [obj])
assert action(action='DEFORM') == {'FINISHED'}
change('bend', 158)
obj = reopen(obj)
change('bend', 0)
np.testing.assert_allclose(pos(obj.data), original, atol=3e-6)
print('PASS nonuniform scale, linked duplicate isolation, multi-selection, extreme bend and reopen')

# Move vertices on an already deformed blank. The next resize should retain those edits.
change('bend', 16)
change('twist', 13)
points = pos(obj.data)
points[:, 0] += .25 * np.exp(-np.sum((points - [3.,0.,0.])**2, axis=1))
surface.put(obj.data, points)
change('width', 7.5)
change('width', 6)
np.testing.assert_allclose(pos(obj.data), points, atol=5e-6)
print('PASS sculpt on bent surface survives resize and reversal')

ctx.scene.nms_main.new_file()
prism = bl.create(ctx, 'PRISM')
assert action(action='SHAPE') == {'FINISHED'}
change('width', 8)
assert bpy.ops.bbe.shape_layout(sides=5) == {'FINISHED'}
assert prism.bbe_shape.sides == 5
assert bpy.ops.bbe.shape_option(field='sides',step=1) == {'FINISHED'}
assert prism.bbe_shape.sides == 6
change('bend', 150)
assert bpy.ops.bbe.shape_layout(sides=4) == {'FINISHED'}
change('bend', 0)
reference = surface.primitive(prism.bbe_shape)
np.testing.assert_allclose(pos(prism.data), pos(reference), atol=1.e-6)
bpy.data.meshes.remove(reference)
prism.data.vertices[0].co.x += .1
prism.data.update()
before = pos(prism.data)
assert bpy.ops.bbe.shape_option(field='sides',step=1) == {'CANCELLED'}
np.testing.assert_array_equal(pos(prism.data), before)
torus = bl.create(ctx, 'TORUS')
assert action(action='SHAPE') == {'FINISHED'}
assert bpy.ops.bbe.shape_layout(tube_ratio=.14) == {'FINISHED'}
reference = surface.primitive(torus.bbe_shape)
np.testing.assert_allclose(pos(torus.data), pos(reference), atol=1.e-6)
bpy.data.meshes.remove(reference)
print('PASS prism sides and sculpt guard, torus tube radius')

ctx.scene.nms_main.new_file()
body = bl.create(ctx, 'CYLINDER')
top = bl.create(ctx, 'OBLATE')
assert action(action='SHAPE') == {'FINISHED'}
change('height', 4)
top.location.z += 3.
bl._focus(ctx, [top, body])
merged = bl.merge(ctx)
before = pos(merged.data)
before[:, 0] += .24 * np.exp(-np.sum((before-[3,0,0])**2,axis=1))
surface.put(merged.data, before)
assert action(action='SHAPE') == {'FINISHED'}
change('depth', merged.bbe_shape.depth * .85)
assert action(action='DEFORM') == {'FINISHED'}
change('twist', 18)
assert action(action='HOME') == {'FINISHED'}
expected = deform.map_points(before * [1., .85, 1.], merged.bbe_shape)
np.testing.assert_allclose(pos(merged.data), expected, atol=3e-6)
assert not exported()
merged = reopen(merged)
merged.bbe_shape.sculpt_count = 128
expected = np.array([merged.matrix_world @ v.co for v in merged.data.vertices])
root = bl.populate(ctx)
control = surface.control(root)
assert not deform.is_deformed(root.bbe_shape) and edit.REST not in control.data.attributes
np.testing.assert_allclose([control.matrix_world @ v.co for v in control.data.vertices], expected, atol=1.e-5)
assert len(exported()) == root['bbe_shape_count'] > 0
print('PASS merged sculpt, save/reopen and explicit population retain the edited mesh exactly once')