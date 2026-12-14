"""A marked side of each sphere keeps pointing out through a corkscrew hook."""
from pathlib import Path
import math
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

tools = module('curve_tools')
studio = module('curve_studio')
curve = module('utils.curve')
builder = module('builder_v2')
ctx = bpy.context


def outward(guide, pos):
    # Find the nearest point of the cane centerline: a line, a circular arc,
    # then a tangent line. This reference is independent of Blender's frames.
    p = guide.bbe_curve
    start = p.height * p.bend_start / 100
    radius = p.bend_radius
    limit = min(math.radians(p.bend_angle), (p.height - start) / radius)
    origin = Vector((0, 0, start))

    def arc(angle):
        return origin + Vector((radius * (1 - math.cos(angle)), 0, radius * math.sin(angle)))

    theta = max(0, min(limit, math.atan2(pos.z - start, radius - pos.x)))
    arc_end = arc(limit)
    direction = Vector((math.sin(limit), 0, math.cos(limit)))
    tail = max(0, min(p.height - start - radius * limit, (pos - arc_end).dot(direction)))
    candidates = [
        (Vector((0, 0, max(0, min(start, pos.z)))), 0, False),
        (arc(theta), theta, True),
        (arc_end + tail * direction, limit, False),
    ]
    center, angle, bending = min(candidates, key=lambda item: (pos - item[0]).length)
    normal = Vector((math.cos(angle), 0, -math.sin(angle)))
    along = Vector((math.sin(angle), 0, math.cos(angle)))
    radial = pos - center
    # The winding rotates the radial offset and its radius shrinks with height.
    omega = math.tau * p.turns / p.height
    tangent = (along * (1 - radial.dot(normal) / radius if bending else 1)
               + (along.cross(radial)) * omega
               - radial.normalized() * (p.radius_taper * p.radius / (100 * p.height)))
    tangent.normalize()
    return (radial - tangent * radial.dot(tangent)).normalized()


def measure(guide, seed_orientation):
    ctx.view_layer.update()
    parts = sorted(curve.get_all_curve_children(guide), key=lambda o: o['curve_factor'])
    first = parts[0]
    first_orientation = first.matrix_world.to_quaternion()
    assert abs(first_orientation.dot(seed_orientation)) > .9999
    local_mark = first_orientation.inverted() @ outward(guide, first.matrix_world.translation)
    alignment = [outward(guide, o.matrix_world.translation).dot(o.matrix_world.to_quaternion() @ local_mark)
                 for o in parts]
    return min(alignment)


def add_parts(guide, count):
    seed = builder.add_part('SPHERESHAPE', high_res=False).object
    seed.rotation_euler = (.26, -.13, .77)
    ctx.view_layer.update()
    rotation = seed.matrix_world.to_quaternion()
    studio.choose(ctx, [guide, seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(count)
    return rotation


ctx.scene.nms_main.new_file()
guide = tools.new_curve(ctx, 'HELIX')
p = guide.bbe_curve
p.height, p.radius, p.turns = 23.86, 1.26, 5.55
p.bend_enabled, p.bend_start, p.bend_radius, p.bend_angle = True, 55, 2.5, 180
p.radius_taper = 15
rotation = add_parts(guide, 84)
initial = measure(guide, rotation)
print('Initial outward alignment', initial, flush=True)
assert p.keep_side_outward
assert initial > .985

studio.choose(ctx, [guide])
assert bpy.ops.bbe.studio_action(action='OPPOSITE_STRAND') == {'FINISHED'}
mate = ctx.active_object
mate_rotation = add_parts(mate, 65)
opposite = measure(mate, mate_rotation)
assert opposite > .985, opposite
# Turning off the lock restores the native minimal-twist frame. Re-enabling it
# must not accumulate tilt on the spline or change the first part's orientation.
p.keep_side_outward = False
released = measure(guide, rotation)
assert released < .8, released
p.keep_side_outward = True
restored = measure(guide, rotation)
assert restored > .985, restored
p.bend_radius = 3
curve.duplicate_along_curve(None, guide, 57)
changed = measure(guide, rotation)
assert changed > .985, changed
report('corkscrew_roll', dict(initial=initial, opposite=opposite, released=released, restored=restored, edited=changed))
