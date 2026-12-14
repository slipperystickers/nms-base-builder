"""Exercise layered 2D artwork from the native Shape Studio UI through export."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import sys

import bpy
from mathutils import Matrix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

sh = module('shapes')
layers = module('shape_layers')
match = module('shape_match')
profile = module('shape_profile')
studio = module('shape_studio')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def build(width, depth, offset, paint):
    settings = ctx.scene.bbe_shape
    sh.set_preset(settings, 'ELLIPSE')
    sh.use_id(settings, 'BUILDFLATPANEL', paint)
    settings.width, settings.depth, settings.size = width, depth, .9
    settings.face, settings.edge_quality = 'AUTO', 4
    settings.fit = settings.filled_2d = settings.fill_gaps = True
    root = sh.build(ctx, new=True)
    root.matrix_world = Matrix.Translation((2, 0, 10)) @ Matrix.Rotation(.3, 4, 'Z') @ Matrix.Translation(offset)
    ctx.view_layer.update()
    return root


def signature(root):
    return [(p[sh.INDEX], int(p['UserData'])) for p in sh.shape_parts(root)]


def verify(root):
    parts = sh.shape_parts(root)
    assert len(parts) == root['bbe_shape_count'] == len(set(p[sh.INDEX] for p in parts))
    groups = {i: {paint for slot, paint in signature(root) if slot//layers.STRIDE == i}
              for i in range(3)}
    assert groups == {0: {50331653, 50331649}, 1: {50331649}, 2: {0}}, groups
    assert all(p.parent == root for p in parts)
    assert len(layers.boundaries(root)) == 3
    return np.array([np.asarray(p.matrix_world) for p in parts])


def check_layer_spacing():
    # A tiny tile near a big one's edge must clear the tangent plane.
    # A distant tile should still sit just half a millimetre above the shell.
    surface = SimpleNamespace(
        layers=[{'paint': ['0','0']}, {'paint': ['1','1']}],
        slots=[0, layers.STRIDE, layers.STRIDE+1], rim=[False]*3,
        footprint=(2., 2., 0., -1., 1., -1., 1.), fill_scale=1., match=None)
    settings = SimpleNamespace(size=1., parent_size=.5, layer_gap=.5)
    frames = np.tile(np.eye(4), (3, 1, 1))
    frames[1:, :3, :3] *= .1
    frames[1:, 0, 3] = [.8, 3.]
    flat = frames.copy()
    layers.separate(surface, flat, settings)
    np.testing.assert_allclose(flat[:, 2, 3]*settings.parent_size, [0., .0005, .0005])
    for k in (.1, -.1):
        curvature = (np.eye(3)*k).ravel()
        surface.match = dict(curvature=curvature, scale=.5)
        wrapped = frames.copy()
        match.wrap_frames(wrapped, curvature, 0.)
        before = wrapped.copy()
        layers.separate(surface, wrapped, settings)
        np.testing.assert_array_equal(wrapped[:, :3, :3], before[:, :3, :3])
        np.testing.assert_array_equal(wrapped[0], before[0])
        delta = wrapped[1:, :3, 3] - before[1:, :3, 3]
        outward = np.sign(k)*wrapped[1:, :3, 2]/.1
        assert delta[0] @ outward[0] > .02
        np.testing.assert_allclose(delta[1], .001*outward[1], atol=1.e-10)


check_layer_spacing()
with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    sh.set_preset(s, 'SPHERE')
    sh.use_id(s, 'STORAGEPANEL')
    s.width, s.size, s.face = 16, .8, '-Y'
    sphere = sh.build(ctx, new=True)
    sphere.matrix_world = Matrix.Identity(4)
    back = build(8, 4.5, (0, 0, 0), 50331653)
    # Different paint along the perimeter of the back layer.
    for p in sh.shape_parts(back):
        if p[layers.UV][2]:
            p['UserData'] = '50331649'
    middle = build(6.6, 3.9, (-.55, 0, .5), 50331649)
    front = build(4.4, 2.7, (-1.5, 0, 1.), 0)
    roots = [back, middle, front]
    assert 'layer_gap' not in studio.fields(back.bbe_shape)
    original = {i*layers.STRIDE+slot: paint for i, r in enumerate(roots) for slot, paint in signature(r)}
    n = len(ctx.scene.objects)
    front.rotation_euler.x += .3
    try:
        layers.merge(ctx, roots)
        raise AssertionError('Merged nonparallel layers')
    except ValueError as exc:
        assert 'parallel' in str(exc)
    assert len(ctx.scene.objects) == n
    front.rotation_euler.x -= .3
    sh.choose(ctx, [sh.shape_parts(r)[0] for r in reversed(roots)])
    assert bpy.ops.bbe.merge_shapes() == {'FINISHED'}
    art = sh.selected_root(ctx)
    assert layers.KEY in art
    flat = verify(art)
    assert 'layer_gap' in studio.fields(art.bbe_shape)
    assert art.bbe_shape.layer_gap == .5
    assert len(flat) < len(original)
    assert all(original[slot] == paint for slot, paint in signature(art))
    assert len(ctx.scene.objects) == n-len(original)-2+len(flat)
    match.apply(ctx, art, sphere)
    before = verify(art)
    colors = signature(art)
    assert bpy.ops.bbe.shape_exact(field='layer_gap', gap=6.) == {'FINISHED'}
    ctx.view_layer.update()
    moved = verify(art)
    assert signature(art) == colors
    np.testing.assert_allclose(moved[:, :3, :3], before[:, :3, :3], atol=2.e-5)
    assert np.max(abs(moved[:, :3, 3] - before[:, :3, 3])) > .003
    assert bpy.ops.bbe.shape_exact(field='layer_gap', gap=.5) == {'FINISHED'}
    ctx.view_layer.update()
    np.testing.assert_allclose(verify(art), before, atol=2.e-5)
    match.apply(ctx, art)
    np.testing.assert_allclose(verify(art), flat, atol=2.e-5)
    match.apply(ctx, art, sphere)
    assert bpy.ops.bbe.shape_action(action='PROFILE') == {'FINISHED'}
    assert bpy.ops.bbe.shape_profile(action='CAPSULE') == {'FINISHED'}
    assert bpy.ops.bbe.shape_profile(action='NEXT') == {'FINISHED'}
    assert profile.current_values(art) == (0.,)*4
    assert bpy.ops.bbe.shape_profile(action='CAPSULE') == {'FINISHED'}
    assert bpy.ops.bbe.shape_profile(action='NEXT') == {'FINISHED'}
    assert bpy.ops.bbe.shape_profile(action='X') == {'FINISHED'}
    assert bpy.ops.bbe.shape_profile_drag(amount=25.) == {'FINISHED'}
    assert profile.current_values(art) == (.25, 0., 0., .25)
    assert tuple(art.bbe_shape.profile) == (.5,)*4
    for field, value in [('width', 8.5), ('depth', 5.1), ('size', .8), ('parent_size', .88), ('layer_gap', .75)]:
        gesture = studio.Gesture(art, field)
        gesture.preview(value)
        gesture.commit()
        ctx.view_layer.update()
        assert match.KEY in art
        expected = verify(art)
    count, name = len(expected), art.name
    saved = signature(art)
    path = str(QA/'merged.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
ctx.view_layer.update()
art = bpy.data.objects[name]
assert art.bbe_shape.layer_gap == .75
np.testing.assert_allclose(verify(art), expected, atol=2.e-5)
assert signature(art) == saved
assert profile.current_values(art) == (.25, 0., 0., .25)
exported = ctx.scene.nms_main.serialise(objects_only=True, for_save=True)
colors = Counter(int(p['UserData']) for p in exported if p['ObjectID']=='^BUILDFLATPANEL')
assert colors == Counter(paint for _, paint in saved)
match.apply(ctx, art)
verify(art)
report('shape_layers', dict(original=len(original), merged=len(flat), after_edits=count, export=True))
