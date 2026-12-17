"""Camera-relative travel and third-person facing. All angles in radians.

The body and view have different headings. Input is resolved in view space.
The rig follows actual travel, which also accounts for wall slides and braking.
This layer has no Blender or scene dependencies.
"""
import math


# Property, label, display unit, minimum, maximum, resolution, default.
JET = (
    ('lift', 'Lift strength', '×', .25, 2.5, .05, 1.),
    ('drive', 'Forward thrust', '×', .25, 2.5, .05, 1.),
    ('burn', 'Fuel use', '%/s', 0., 40., 1., 10.),
    ('refill', 'Full recharge', ' s', .5, 10., .1, 2.),
)


def tune(player, prefs):
    player.thrust = prefs.bbe_walk_lift
    player.boost_speed = prefs.bbe_walk_drive
    rate = prefs.bbe_walk_burn
    player.fuel_seconds = 100./rate if rate > 0. else math.inf
    player.recharge_seconds = prefs.bbe_walk_refill


def facing(current, camera, velocity, dt, *, strafe, sprint, flying):
    """Turn the shortest way. Preserve body heading at rest during an orbit."""
    x, y = velocity[:2]
    if strafe:
        target = camera
        rate = 13.
    elif x*x + y*y > .12**2:
        target = math.atan2(x, y)
        rate = 3. if flying else 10. if sprint else 4.
    else:
        return current, 0.
    angle = math.remainder(target-current, math.tau)
    # Cover large reversals promptly and ease out near the new heading.
    delta = math.copysign(min(rate * 2.5 * dt, abs(angle)*(1.-math.exp(-3.*rate*dt))), angle)
    if abs(angle) < .01:
        delta = angle
    return current + delta, delta / max(.0001, dt)


def camera_boom(speed, inside, airborne, sprint, corvette):
    """Desired follow distance and rightward offset before wall correction."""
    if inside:
        near, far, limit, offset = 2., 2.3, 1., .8
    elif corvette:
        near, far, limit, offset = 3.4, 3.6, 1., .2
    elif airborne:
        near, far, limit, offset = 4., 7.2, 10., .8
    elif sprint:
        near, far, limit, offset = 4., 6.5, 8.8, .6
    else:
        near, far, limit, offset = 4., 5.4, 4., .8
    return near + (far-near)*min(1., speed/limit), offset
