"""Blender regression test for editable 2D matches. No user projects or saves."""
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes = module('shapes')
match = module('shape_match')
studio = module('shape_studio')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def world(root):
    return np.array([np.array(p.matrix_world) for p in shapes.shape_parts(root)])


def check(root, target, radius):
    ctx.view_layer.update()
    assert match.KEY in root
    matrices = world(root)
    scale = np.linalg.norm(matrices[:, :3, :3], axis=1)
    assert np.ptp(scale, axis=1).max() < 2e-5
    correction = shapes.decode(root['bbe_shape_planar_face'])
    faces = matrices @ np.array(correction.inverted())
    offsets = faces[:, :3, 3] - np.array(target.matrix_world.translation)
    radii = np.linalg.norm(offsets, axis=1)
    np.testing.assert_allclose(radii, radius, atol=.002)
    axis = faces[:, :3, 2] / scale[:, 2:3]
    assert np.min(np.sum(axis*offsets, axis=1)/radii) > .9999


def edit(root, field, value):
    gesture = studio.Gesture(root, field)
    gesture.preview(value)
    gesture.commit()
    ctx.view_layer.update()
    assert abs(studio.get(root.bbe_shape, field)-value) < .0001


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    s.width = 12
    shapes.set_preset(s, 'SPHERE')
    shapes.use_id(s, 'STORAGEPANEL')
    s.face = '-Y'
    s.size = .6
    shell = shapes.build(ctx, new=True)
    shell.matrix_world = Matrix.Translation((4, -3, 8)) @ Matrix.Rotation(.28, 4, 'X')
    shapes.set_preset(s, 'ELLIPSE')
    shapes.use_id(s, 'BUILDFLATPANEL')
    s.face = 'AUTO'
    s.width, s.depth, s.size = 7, 4, 1
    s.edge_quality = 3
    s.fit = s.filled_2d = s.fill_gaps = True
    art = shapes.build(ctx, new=True)
    art.matrix_world = (Matrix.Translation((5, -5, 15)) @ Matrix.Rotation(.42, 4, 'Z')
                        @ Matrix.Scale(.45, 4))
    ctx.view_layer.update()
    saved, flat = world(shell), world(art)
    initial = art.matrix_world.copy()
    source = shapes.shape_parts(art)
    shapes.choose(ctx, [source[-1]])
    assert shapes.selected_root(ctx) == art
    assert match.controller(shapes.shape_parts(shell)[0]) == shell
    match.apply(ctx, art, shell)
    radius = (art.matrix_world.translation-shell.matrix_world.translation).length
    assert radius > 6 and radius < 6.6
    assert (art.matrix_world.translation-initial.translation).xy.length < 1e-5
    assert source == shapes.shape_parts(art)
    check(art, shell, radius)
    wrapped = world(art)
    match.apply(ctx, art, shell)
    np.testing.assert_allclose(world(art), wrapped, atol=2e-5)
    match.apply(ctx, art)
    np.testing.assert_allclose(world(art), flat, atol=2e-5)
    assert match.KEY not in art

    art.location.x += 20
    ctx.view_layer.update()
    before = world(art)
    try:
        match.apply(ctx, art, shell)
        raise AssertionError('Missed centre ray accepted')
    except ValueError:
        pass
    assert match.KEY not in art
    np.testing.assert_array_equal(world(art), before)
    art.matrix_world = initial
    ctx.view_layer.update()
    match.apply(ctx, art, shell)
    for field, value in [('size', .78), ('width', 7.9), ('depth', 4.7),
                         ('parent_size', .5), ('edge_quality', 9)]:
        edit(art, field, value)
        check(art, shell, radius)

    before = world(art)
    gesture = studio.Gesture(art, 'width')
    gesture.preview(8.5)
    gesture.cancel()
    ctx.view_layer.update()
    np.testing.assert_allclose(world(art), before, atol=2e-5)
    try:
        edit(art, 'parent_size', 5.)
        raise AssertionError('Oversized match accepted')
    except ValueError:
        pass
    ctx.view_layer.update()
    np.testing.assert_allclose(world(art), before, atol=2e-5)
    np.testing.assert_array_equal(world(shell), saved)
    for step in (-1, 1):
        assert bpy.ops.bbe.shape_option(field='filled_2d', step=step) == {'FINISHED'}
        assert match.KEY in art
    check(art, shell, radius)
    expected = world(art)
    name, target_name = art.name, shell.name
    path = str(QA/'round-shape.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
ctx.view_layer.update()
art, shell = bpy.data.objects[name], bpy.data.objects[target_name]
np.testing.assert_allclose(world(art), expected, atol=2e-5)
edit(art, 'size', .9)
check(art, shell, radius)
export = ctx.scene.nms_main.serialise(objects_only=True, for_save=True)
assert sum(r['ObjectID']=='^BUILDFLATPANEL' for r in export) == len(shapes.shape_parts(art))
match.apply(ctx, art)
assert match.KEY not in art
np.testing.assert_allclose(art.matrix_world.translation, initial.translation, atol=2e-5)
np.testing.assert_allclose([art.bbe_shape.width, art.bbe_shape.depth, art.bbe_shape.size], [7.9, 4.7, .9])

# Also exercise a non-spherical, tilted target and check its implicit equation.
shell.scale = (.91, 1.1, .85)
ctx.view_layer.update()
match.apply(ctx, art, shell)
h = np.array(art[match.KEY]['curvature']).reshape(3, 3)
points = np.array([[0., 0., 0.], [2., .5, 0.], [-3., 1., 0.]])
bent, normal = match.transport(points, h)
np.testing.assert_allclose(np.sum((bent @ h)*bent, axis=1)+2*bent[:, 2], 0., atol=1e-5)
np.testing.assert_allclose(np.linalg.norm(normal, axis=1), 1.)
report('shape_match', dict(parts=len(expected), editable=True, reopen=True, export=True, flatten=True))
