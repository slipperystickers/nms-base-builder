"""Roll a corkscrew's path frame with its winding, relative to the first knot."""
import math
from mathutils import Vector

TILT_KEY = 'bbe_curve_winding_tilt'


def _outward(guide, t, tangent):
    p = guide.bbe_curve
    phase = math.radians(p.strand_phase) + math.tau * p.turns * t
    angle = 0.0
    if p.bend_enabled:
        distance = abs(p.height) * max(0.0, t - p.bend_start / 100)
        angle = min(distance / p.bend_radius, math.radians(p.bend_angle))
    z = -math.sin(angle) * math.cos(phase)
    if (p.height < 0) != bool(guide.get('bbe_curve_reflected_z')):
        z = -z
    radial = Vector((math.cos(angle) * math.cos(phase), math.sin(phase), z))
    normal = radial - tangent * radial.dot(tangent)
    return normal.normalized()


def roll_at_knots(guide, spline):
    """Measure the winding's roll relative to Blender's minimum-twist frame."""
    knots = spline.bezier_points
    if len(knots) < 2:
        return [0.0] * len(knots)
    tangent = (knots[0].handle_right - knots[0].co).normalized()
    normal = _outward(guide, 0.0, tangent)
    angles = [0.0]
    steps = max(4, spline.resolution_u or guide.data.resolution_u)
    for i in range(len(knots) - 1):
        a, b = knots[i], knots[i + 1]
        first = a.handle_right - a.co
        middle = b.handle_left - a.handle_right
        last = b.co - b.handle_left
        for j in range(1, steps + 1):
            t = j / steps
            direction = (first * ((1 - t)**2) + middle * (2*t*(1-t)) + last * (t*t)).normalized()
            if direction.length_squared:
                if tangent.length_squared:
                    normal = tangent.rotation_difference(direction) @ normal
                tangent = direction
        outward = _outward(guide, (i + 1) / (len(knots) - 1), tangent)
        turn = math.atan2(tangent.dot(normal.cross(outward)), normal.dot(outward))
        angles.append(angles[-1] + turn)
        normal = outward
    return angles


def update(guide):
    if not guide.data.splines:
        return
    previous = guide.get(TILT_KEY, ())
    enabled = guide.bbe_curve.kind == 'HELIX' and guide.bbe_curve.keep_side_outward
    if not enabled and not len(previous):
        return
    spline = guide.data.splines[0]
    angles = roll_at_knots(guide, spline) if enabled else [0.0] * len(spline.bezier_points)
    for i, (bp, angle) in enumerate(zip(spline.bezier_points, angles)):
        delta = angle - (previous[i] if i < len(previous) else 0)
        if abs(delta) > 1e-7:
            bp.tilt += delta
    if enabled:
        guide[TILT_KEY] = angles
    elif TILT_KEY in guide:
        del guide[TILT_KEY]
