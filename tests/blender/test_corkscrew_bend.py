"""Candy-cane geometry, opposite stripes and editable BBE part arrays."""
from pathlib import Path
import math
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

tools = module('curve_tools')
studio = module('curve_studio')
curve = module('utils.curve')
builder = module('builder_v2')
ctx = bpy.context
ctx.scene.nms_main.new_file()


def coordinates(obj):
    return [p.co.copy() for p in obj.data.splines[0].bezier_points]


def near(actual, expected):
    assert (actual - expected).length < 0.0001, (tuple(actual), tuple(expected))


# The default 4 m winding previously folded inward around a 2 m hook.
fresh = tools.new_curve(ctx, 'HELIX')
fresh.bbe_curve.bend_enabled = True
assert fresh.bbe_curve.bend_radius == 5 and not tools.bend_can_fold(fresh.bbe_curve)
fresh.bbe_curve.bend_radius = 1.5
assert tools.bend_can_fold(fresh.bbe_curve)
fresh.bbe_curve.bend_enabled = False
fresh.bbe_curve.bend_enabled = True
assert fresh.bbe_curve.bend_radius == 1.5
explicit = tools.new_curve(ctx, 'HELIX')
explicit.bbe_curve.bend_radius = 2.0  # Explicitly choosing the old default also counts.
explicit.bbe_curve.bend_enabled = True
assert explicit.bbe_curve.bend_radius == 2.0 and tools.bend_can_fold(explicit.bbe_curve)
explicit.bbe_curve.bend_angle = 0
assert not tools.bend_can_fold(explicit.bbe_curve)

red = tools.new_curve(ctx, 'HELIX')
p = red.bbe_curve
p.height, p.radius, p.turns, p.points = 23.86, 1.26, 5.55, 46
assert not p.bend_enabled
straight = coordinates(red)
p.bend_enabled = True
p.bend_start, p.bend_radius, p.bend_angle = 50, 2.5, 180

# Use the same command as the Curve Studio button.
assert bpy.ops.bbe.studio_action(action='OPPOSITE_STRAND') == {'FINISHED'}
white = ctx.active_object
assert white != red and abs(white.bbe_curve.strand_phase) == 180
assert white.data != red.data and p.strand_phase == 0


def check_stripes():
    a, b = coordinates(red), coordinates(white)
    assert len(a) == len(b)
    radius = p.bend_radius
    start = p.height * p.bend_start / 100
    bend_angle = math.radians(p.bend_angle)
    tip = (a[-1] + b[-1]) / 2
    direction = Vector((tip.x, tip.y, 0)).normalized()
    assert direction.length > 0.99
    up = Vector((0, 0, 1))
    for i, (first, second) in enumerate(zip(a, b)):
        station = p.height * i / (len(a) - 1)
        arc = max(0, station - start)
        angle = min(arc / radius, bend_angle)
        tail = arc - radius * angle
        tangent = direction * math.sin(angle) + up * math.cos(angle)
        center = (direction * (radius * (1 - math.cos(angle))) +
                  up * (min(station, start) + radius * math.sin(angle)) + tail * tangent)
        near((first + second) / 2, center)
        assert abs((first - second).length - 2 * p.radius) < 1e-4
        assert abs((first - second).dot(tangent)) < 1e-4
        if station < start:
            near(first, straight[i])


check_stripes()
# An anchored guide places the first winding point at its origin instead of
# placing the axis there. The mate must follow the same axis in world space.
anchored = red.copy()
ctx.collection.objects.link(anchored)
anchored['bbe_curve_start_at_origin'] = True
anchored.rotation_euler.x = .4
anchored.location = (7, -3, 4)
tools.rebuild(anchored, reset=True)
ctx.view_layer.update()
studio.choose(ctx, [anchored])
assert bpy.ops.bbe.studio_action(action='OPPOSITE_STRAND') == {'FINISHED'}
mate = ctx.active_object
ctx.view_layer.update()
axis_offset = Vector((-p.radius, 0, 0))
for a, b, original_a, original_b in zip(coordinates(anchored), coordinates(mate),
                                        coordinates(red), coordinates(white)):
    near(anchored.matrix_world @ a, anchored.matrix_world @ (axis_offset + original_a))
    near(mate.matrix_world @ b, anchored.matrix_world @ (axis_offset + original_b))

# Check a shorter bend and one which runs out of stem before reaching 180°.
for start, angle in [(45, 70), (92, 180), (50, 180)]:
    for guide in (red, white):
        guide.bbe_curve.bend_start = start
        guide.bbe_curve.bend_angle = angle
    check_stripes()

p.bend_enabled = False
for point, original in zip(coordinates(red), straight):
    near(point, original)
p.bend_enabled = True

# Edit the hook after duplicating real parts, then repeat after reopening.
seed = builder.add_part('BUILDWALL', high_res=False).object
studio.choose(ctx, [seed, red])
ctx.scene.nms_build_tool.duplicate_along_curve(14, 1.0)
ctx.view_layer.update()


def follower_locations(guide):
    return {o.name: o.matrix_world.translation.copy() for o in curve.get_all_curve_children(guide)}


def change_radius(guide, radius):
    before = follower_locations(guide)
    assert len(before) == 14
    guide.bbe_curve.bend_radius = radius
    ctx.view_layer.update()
    after = follower_locations(guide)
    assert before.keys() == after.keys()
    assert max((before[k] - after[k]).length for k in after) > .1


change_radius(red, 3.0)
original_followers = follower_locations(red)
studio.choose(ctx, [red])
assert bpy.ops.bbe.studio_action(action='OPPOSITE_STRAND') == {'FINISHED'}
new_guide = ctx.active_object
assert new_guide not in (white, red)
assert not curve.get_all_curve_children(new_guide)
assert follower_locations(red) == original_followers
guide_name = red.name
path = QA / 'corkscrew-bend.blend'
records = ctx.scene.nms_main.serialise(objects_only=True)
assert len(records) == 15 and all(item['ObjectID'] == '^BUILDWALL' for item in records)
bpy.ops.wm.save_as_mainfile(filepath=str(path))
bpy.ops.wm.open_mainfile(filepath=str(path))
red = bpy.data.objects[guide_name]
assert red.bbe_curve.bend_enabled and red.bbe_curve.bend_radius == 3
assert ctx.scene.nms_main.serialise(objects_only=True) == records
change_radius(red, 2.0)
report('corkscrew_bend', dict(opposite_stripes=True, independent_guides=True, anchored=True, short_hook=True,
                              partial_arc=True, follows_edits=True, reload=True, exported_parts=len(records)))
