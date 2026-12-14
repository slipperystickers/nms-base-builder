"""Repeated redraws must not rebuild guide data or point operators."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).parent))
from test_support import module

tools, studio, curve, utils = map(module, ('curve_tools', 'curve_studio', 'utils.curve', 'utils.curve_utils'))
ctx = bpy.context
ctx.scene.nms_main.new_file()

# Compare the HUD to the same evaluation used for actual distribution. The key
# must not depend on Python wrapper identity or on editor refresh callbacks.
evaluate = utils.build_curve_eval_data
for kind in ('BEZIER', 'POLY', 'NURBS'):
    data = bpy.data.curves.new(kind, 'CURVE')
    data.dimensions = '3D'
    spline = data.splines.new(kind)
    points = spline.bezier_points if kind == 'BEZIER' else spline.points
    points.add(31)
    for i, p in enumerate(points):
        if kind == 'BEZIER':
            p.co = (i, i % 2, 0)
            p.handle_left = (i - .3, i % 2, 0)
            p.handle_right = (i + .3, i % 2, 0)
        else:
            p.co = (i, i % 2, 0, 1)
    obj = bpy.data.objects.new(kind, data)
    ctx.collection.objects.link(obj)
    obj['objects_count'] = 5
    expected = evaluate(obj, 32)[1] / 4
    with patch.object(utils, 'build_curve_eval_data', wraps=evaluate) as calls:
        for i in range(5):
            assert tools.value_get(obj, 'spacing') == expected
            assert tools.slider_range(obj, 'spacing')[1] == expected
        assert calls.call_count == 1, calls.call_count
        obj.matrix_world = Matrix.Scale(2, 4)
        assert studio.length(obj) == expected * 8
        assert calls.call_count == 1
        points[2].co.z = 2
        assert studio.length(obj) == evaluate(obj, 32)[1] * 2
        spline.use_cyclic_u = True
        assert studio.length(obj) == evaluate(obj, 32)[1] * 2
        assert calls.call_count == 3
        if kind == 'BEZIER':
            points[1].handle_left.z += .8
            assert studio.length(obj) == evaluate(obj, 32)[1] * 2
            points[1].handle_right.z -= .4
            assert studio.length(obj) == evaluate(obj, 32)[1] * 2
            assert calls.call_count == 5
            guide = obj
print('PASS spacing redraws reuse geometry and invalidate on native edits')


class Point:
    def target_set_operator(self, name):
        self.op = SimpleNamespace()
        return self.op


class Panel:
    scale = 1
    points = []
    point_targets = {}
    gizmos = SimpleNamespace(new=lambda name: Point())
    marker = tools.BBE_GGT_curve_controls.marker
    draw_points = tools.BBE_GGT_curve_controls.draw_points


ui = Panel()
view = SimpleNamespace(region=SimpleNamespace(width=1600, height=900), region_data=None)
def project(region, rv3d, co):
    return Vector((100 + co.x * 16, 100 + co.y * 10))


with patch.object(tools.view, 'location_3d_to_region_2d', project), \
        patch.object(tools, 'card_rect', side_effect=AssertionError('Redundant layout')):
    ui.draw_points(view, guide, (0, 0, 1, 1))
    first = [p.op for p in ui.points]
    assert ui.point_count >= 32
    ui.draw_points(view, guide, (0, 0, 1, 1))
    assert all(p.op is op for p, op in zip(ui.points, first))
    ui.draw_points(view, guide, (0, 0, 120, 200))
    assert ui.point_count < len(first) and ui.points[0].op is not first[0]
    assert ui.points[0].op.index == 1 and ui.points[0].op.part == 'POINT'
    previous = ui.points[0].op
    guide.name = 'Renamed guide'
    ui.draw_points(view, guide, (0, 0, 120, 200))
    assert ui.points[0].op is not previous and ui.points[0].op.owner == guide.name
print('PASS layout and point bindings reused, clipped points rebound')

# A count slider can retire hundreds of object IDs in one drag. Their old
# locations must go while native delete and reconnect still have live poses.
follow, removal, builder = map(module, ('curve_follow', 'repeat_removal', 'builder_v2'))
ctx.scene.nms_main.new_file()
guide = tools.new_curve(ctx, 'LINE')
seed = builder.add_part('W_FLOOR', high_res=False).object
studio.choose(ctx, [guide, seed])
ctx.scene.nms_build_tool.duplicate_along_curve(10)
ctx.view_layer.update()
removal.seed(ctx.scene)
key = ctx.scene.session_uid, guide.name
before = set(removal._snapshots[key].poses)
assert len(before) == 10 and before <= follow._last.keys()
tools.value_set(guide, 'objects_count', 4)
ctx.view_layer.update()
live = {o.session_uid for o in curve.get_all_curve_children(guide)}
assert len(live) == 4 and live < before
assert set(removal._snapshots[key].poses) == live
assert set(follow._last).intersection(before) == live
curve.apply_curve_transforms_and_detach(guide)
assert not live.intersection(follow._last)
assert not removal._snapshots[key].poses
print('PASS count reductions and detach retire only obsolete tracking entries')
