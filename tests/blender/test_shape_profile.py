"""Blender regression tests for ellipse outline editing on native game parts."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

layout = module('shape_layout')
profile = module('shape_profile')
shapes = module('shapes')
studio = module('shape_studio')

for w, h in ((8, 4), (4, 8), (4, 4)):
    # Unedited profiles use the exact original sampling (including odd counts).
    assert layout.ring('ELLIPSE', 21, w, h) == layout.ring('ELLIPSE', 21, w, h, (0.,)*4)
    # Both ends of a capsule are circles with radius equal to the short half-axis.
    capsule = layout.ring('ELLIPSE', 22, w, h, (.5,)*4, 'CAPSULE')
    assert layout.ring('ELLIPSE', 22, w, h, (.5,)*4, 'AUTO') == capsule
    points = np.asarray(capsule)
    if h > w:
        points = points[:, [1, 0, 2]]
    dx = abs(points[:, 0]) - abs(w-h)/2
    np.testing.assert_allclose(np.hypot(dx, points[:, 1]), min(w, h)/2, atol=1e-6)
    # All mixed profiles stay convex so that the fill and overlap tests agree.
    for count in (8, 21, 22, 48, 100):
        for mode in ('ELLIPSE', 'CAPSULE'):
            points = np.asarray(layout.ring('ELLIPSE', count, w, h, (0., .5, 1., .01), mode))
            assert len(points) <= count
            np.testing.assert_allclose(np.ptp(points, axis=0), (w, h, 0.), atol=1e-6)
            edges = np.roll(points, -1, axis=0)-points
            turns = np.cross(edges, np.roll(edges, -1, axis=0))[:, 2]
            assert np.min(turns) > -1e-8
            if mode == 'ELLIPSE':
                assert np.min(turns) > 0
                for axis, extent in enumerate((w/2, h/2)):
                    for sign in (-1, 1):
                        end = points[points[:, axis] == sign*extent]
                        assert len(end) == 1 and end[0, 1-axis] == 0

ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def action(key):
    assert bpy.ops.bbe.shape_profile(action=key) == {'FINISHED'}


def check_mode(expected):
    assert profile.mode_for(root) == expected
    rows = []

    def row(items, *args, **kwargs):
        rows.append(items)
        return [SimpleNamespace() for _ in items]

    profile.controls(row, root)
    assert [item[2]['action'] for item in rows[0] if item[-1] == 'PRIMARY'] == [expected]


def check_anchors(expected):
    gizmo = SimpleNamespace(outline=SimpleNamespace(), grips=[SimpleNamespace(hide=False) for _ in range(4)])
    with (patch.object(studio, 'rect', return_value=(50, 50, 100, 100, 1.)),
          patch.object(profile, 'project', side_effect=lambda ctx, root, points: points)):
        profile.BBE_GGT_shape_profile.draw_prepare(gizmo, ctx)
    np.testing.assert_allclose(gizmo.outline.anchors, expected, atol=1.e-6)


def adjust(corner, percent, expected):
    s.profile_corner = corner
    assert bpy.ops.bbe.shape_profile_drag(amount=percent) == {'FINISHED'}
    np.testing.assert_allclose(s.profile, np.asarray(expected)/100)
    assert s.studio_tab == 'PROFILE'
    assert 0 < len(shapes.shape_parts(root)) <= s.part_limit


def world(root):
    ctx.view_layer.update()
    return np.array([np.array(p.matrix_world) for p in shapes.shape_parts(root)])


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, 'ELLIPSE')
    shapes.use_id(s, 'BUILDFLATPANEL')
    s.width, s.depth, s.size, s.edge_quality = 8., 4., 1., 2.
    s.fit = s.filled_2d = s.fill_gaps = True
    root = shapes.build(ctx, new=True)
    s = root.bbe_shape
    original = world(root)
    assert bpy.ops.bbe.shape_action(action='PROFILE') == {'FINISHED'}
    assert profile.active(ctx) == root
    assert s.profile_mirror_x and s.profile_mirror_y
    check_mode('ELLIPSE')
    # A shape from before profile modes stays curved on its first edit.
    s.profile_mode = 'AUTO'
    check_mode('ELLIPSE')
    adjust(1, 50, [50]*4)
    check_mode('ELLIPSE')
    check_anchors([(0, 2, 0), (-4, 0, 0), (0, -2, 0), (4, 0, 0)])
    assert s.profile_mode == 'ELLIPSE'
    curved = world(root)
    # Switching modes at exactly the same percentage must still refit.
    with patch.object(shapes, 'build', side_effect=ValueError('Test failed refit')):
        assert bpy.ops.bbe.shape_profile(action='CAPSULE') == {'CANCELLED'}
        check_mode('ELLIPSE')
        np.testing.assert_array_equal(world(root), curved)
    action('CAPSULE')
    check_mode('CAPSULE')
    check_anchors([])
    np.testing.assert_allclose(s.profile, (.5,)*4)
    straight = world(root)
    assert straight.shape != curved.shape or not np.allclose(straight, curved)
    # Existing straight-sided shapes with corner edits keep those sides.
    s.profile_mode = 'AUTO'
    check_mode('CAPSULE')
    adjust(2, 80, [80]*4)
    check_mode('CAPSULE')
    assert s.profile_mode == 'CAPSULE'
    action('Y')
    adjust(1, 60, [60, 60, 80, 80])
    action('X')
    adjust(3, 20, [60, 60, 80, 20])
    action('Y')
    np.testing.assert_allclose(s.profile, (.2, .8, .8, .2))
    adjust(1, 45, [20, 45, 45, 20])
    action('X')
    np.testing.assert_allclose(s.profile, (.45,)*4)
    action('X')
    action('ELLIPSE')
    check_mode('ELLIPSE')
    np.testing.assert_allclose(world(root), original, atol=2e-5)
    action('CAPSULE')
    assert bpy.ops.bbe.shape_option(field='filled_2d', step=-1) == {'FINISHED'}
    # Changing the major axis must keep the ends circular. Measure the actual
    # outside tile corners after refit, independent of the preview path.
    for depth in (12., 4.):
        edit = studio.Gesture(root, 'depth')
        edit.preview(depth)
        edit.commit()
        parts = shapes.shape_parts(root)
        (fw, fh), offset = shapes.part_face(parts[0], s.face)
        start = offset.inverted() @ Vector((-fw/2, -fh/2, 0.))
        points = np.asarray([part.matrix_basis @ start for part in parts])
        a, b = (0, 1) if s.width > s.depth else (1, 0)
        ends = np.maximum(abs(points[:, a])-abs(s.width-s.depth)/2, 0.)
        np.testing.assert_allclose(np.hypot(ends, points[:, b]), min(s.width, s.depth)/2, atol=2e-5)
    assert bpy.ops.bbe.shape_option(field='filled_2d', step=1) == {'FINISHED'}
    adjust(0, 75, [75, 50, 50, 75])
    for step in (-1, 1):
        assert bpy.ops.bbe.shape_option(field='filled_2d', step=step) == {'FINISHED'}
        np.testing.assert_allclose(s.profile, (.75, .5, .5, .75))
    for field, value in [('width', 9.), ('depth', 5.), ('size', .8)]:
        edit = studio.Gesture(root, field)
        edit.preview(value)
        edit.commit()
        np.testing.assert_allclose(s.profile, (.75, .5, .5, .75))
    name, expected = root.name, world(root)
    path = str(QA/'profile-shape.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
root = bpy.data.objects[name]
s = root.bbe_shape
check_mode('CAPSULE')
np.testing.assert_allclose(s.profile, (.75, .5, .5, .75))
assert not s.profile_mirror_x and s.profile_mirror_y
np.testing.assert_allclose(world(root), expected, atol=2e-5)
export = ctx.scene.nms_main.serialise(objects_only=True, for_save=True)
assert sum(r['ObjectID']=='^BUILDFLATPANEL' for r in export) == len(expected)
report('shape_profile', dict(parts=len(expected), edit=True, symmetry=True, reopen=True, export=True))
