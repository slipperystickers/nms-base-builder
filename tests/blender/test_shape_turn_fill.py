"""Recalculate 3D fills when rectangular pieces rotate in their own plane."""
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes = module('shapes')
studio = module('shape_studio')
layout = module('shape_layout')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def pose(root):
    ctx.view_layer.update()
    return np.array([np.asarray(p.matrix_world) for p in shapes.shape_parts(root)])


def uncovered(root, count=4096):
    """Probe the actual proxy triangles, not the rectangles used for fitting."""
    verts, faces = [], []
    for part in shapes.shape_parts(root):
        mesh = part.data
        mesh.calc_loop_triangles()
        base = len(verts)
        faces.extend(tuple(base+i for i in tri.vertices) for tri in mesh.loop_triangles)
        verts.extend(part.matrix_basis @ vertex.co for vertex in mesh.vertices)
    tree = BVHTree.FromPolygons(verts, faces, all_triangles=True)
    missed = 0
    for i in range(count):
        az = math.pi*(3-math.sqrt(5))*i
        z = 1 - 2*(i+.5)/count
        r = math.sqrt(1-z*z)
        ray = Vector((r*math.cos(az), r*math.sin(az), z))
        if tree.ray_cast(Vector(), ray)[0] is None:
            missed += 1
    return missed/count


for degrees in (0, 7, 30, 45, 65, 89, 90):
    angle = math.radians(degrees)
    for width, height in ((3., 1.25), (1., 1.), (1., 2.)):
        a, b, depth = layout.turned_footprint((width, height, .3), angle)
        assert a > 0 and b > 0 and depth == .3
        assert a*math.cos(angle) + b*math.sin(angle) <= width + 1e-6
        assert a*math.sin(angle) + b*math.cos(angle) <= height + 1e-6

with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, 'PROLATE')
    shapes.use_id(s, 'CUBEFLOOR')
    s.fit = s.fill_gaps = True
    s.width, s.depth, s.height, s.detail, s.size = 12., 12., 18., 2, .82
    root = shapes.build(ctx, new=True)
    root.matrix_world = Matrix.Translation((5., -2., 6.)) @ Matrix.Scale(.4, 4)
    s = root.bbe_shape
    s.width, s.depth, s.height, s.pinch = 11.76, 8.94, 14.93, .1456
    shapes.replace_part(ctx, root, 'STORAGEPANEL', 50331655)
    before = pose(root)
    edit = studio.Gesture(root, 'turn_z')
    edit.preview(90.)
    assert len(pose(root)) == len(before)
    edit.cancel()
    np.testing.assert_allclose(pose(root), before, atol=2e-5)

    # Reproduce an old file with the panels rotated but the rows unchanged.
    s.fill_gaps = False
    assert bpy.ops.bbe.shape_exact(field='turn_z', value=90.) == {'FINISHED'}
    assert len(pose(root)) == len(before) and layout.FILL_TURN not in root
    s.fill_gaps = True
    assert studio.needs_first_fill(root)
    old_misses = uncovered(root)
    assert old_misses > .15
    assert bpy.ops.bbe.shape_option(field='fill_gaps', step=1) == {'FINISHED'}
    assert s.fill_gaps and not studio.needs_first_fill(root)
    after = pose(root)
    misses = uncovered(root)
    assert misses < .001 and .5*len(before) < len(after) < 2*len(before)
    assert all(int(p['UserData']) == 50331655 for p in shapes.shape_parts(root))

    # A fresh turn must work on release, including a mirrored controller.
    shapes.choose(ctx, [root])
    tools = ctx.scene.nms_build_tool
    tools.mirror_direction, tools.center_of_reflection = 'X', '3D cursor'
    tools.check_auto_duplicate = True
    assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
    mirror = ctx.active_object
    for degrees in (0., -90.):
        edit = studio.Gesture(mirror, 'turn_z')
        edit.preview(degrees)
        edit.commit()
        expected = before if degrees == 0. else after
        assert len(pose(mirror)) == len(expected)
        assert not studio.needs_first_fill(mirror)
        np.testing.assert_allclose(pose(root), after, atol=2e-5)
    assert uncovered(mirror) < .001
    assert np.linalg.det(pose(mirror)).min() > 0.
    names = root.name, mirror.name
    saved = pose(mirror)
    path = str(QA/'rotated-fill.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
root, mirror = (ctx.scene.objects[name] for name in names)
np.testing.assert_allclose(pose(mirror), saved, atol=2e-5)
edit = studio.Gesture(mirror, 'pinch')
edit.preview(18.)
edit.commit()
np.testing.assert_allclose(pose(root), after, atol=2e-5)
assert len(ctx.scene.nms_main.serialise(objects_only=True, for_save=True)) == len(after)+len(saved)
report('shape_turn_fill', dict(before=len(before), after=len(after), old_misses=old_misses, misses=misses))
