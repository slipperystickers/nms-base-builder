"""Run in Blender background mode with factory defaults (no add-on install required)."""
from math import isclose, pi, sin
from pathlib import Path
import sys
import time

from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/addons/no_mans_sky_base_builder'))
from walk_motion import Walker, walkable

ZERO = Vector((0, 0, 0))
X = Vector((1, 0, 0))
Y = Vector((0, 1, 0))
UP = Vector((0, 0, 1))


def quad(a, b, c, d):
    return [a, b, c, d]


def floor(z=0, start=-20, end=20):
    return quad((start,-20,z), (end,-20,z), (end,20,z), (start,20,z))


def wall(x=2, low=0, high=5):
    return quad((x,-20,low), (x,20,low), (x,20,high), (x,-20,high))


def world(*faces):
    verts = [v for face in faces for v in face]
    return BVHTree.FromPolygons(verts, [tuple(range(i, i + 4)) for i in range(0,len(verts),4)])


def walk(actor, seconds=1., wish=X, *, fps=60, **buttons):
    for _ in range(round(seconds*fps)):
        actor.advance(1/fps, wish, **buttons)


def check_movement():
    assert walkable(-UP) and walkable(UP) and not walkable(X)
    assert not walkable(None)
    plane = world(floor()[::-1])
    distances = []
    for fps in (12, 30, 60, 120):
        actor = Walker(plane, ZERO, 1.8)
        walk(actor, fps=fps)
        assert actor.grounded and abs(actor.feet.z) < 1e-4
        distances.append(actor.feet.length)
        walk(actor, .5, ZERO, fps=fps)
        assert actor.speed < 1e-4
    assert max(distances) - min(distances) < .06, distances
    actor = Walker(plane, ZERO, 1.8)
    walk(actor, wish=X + Y, sprint=True)
    assert distances[0]*1.6 < actor.feet.length < distances[0]*2.1
    assert isclose(actor.feet.x, actor.feet.y)
    actor.place(ZERO)
    actor.advance(1/60, ZERO, jump=True)
    assert not actor.grounded and actor.velocity.z > 0
    walk(actor, .35, X)
    assert .45 < actor.feet.z/actor.height < .72
    actor.advance(1/60, ZERO, jump=True)
    assert actor.velocity.z <= 0
    walk(actor, .5, ZERO)
    assert actor.grounded and actor.feet.x > .25
    for height in (1.446, 1.8, 2.066):
        for buttons, expected in [({'slow': True}, 2.), ({}, 4.4), ({'sprint': True}, 8.)]:
            actor = Walker(plane, ZERO, height)
            walk(actor, 1., X+Y, **buttons)
            assert abs(actor.speed - expected) < .01
            walk(actor, .5, -X, **buttons)
            assert actor.velocity.x < -expected*.9
    print('Walk, sprint, jump and timing', distances)


def check_walls():
    actor = Walker(world(floor(), wall()), ZERO, 1.8)
    assert actor.can_place(ZERO)
    assert not actor.can_place(X * 1.97)
    walk(actor, 2., X+Y, fps=12, sprint=True)
    assert abs(actor.feet.x - (2 - actor.radius)) < .01, actor.feet
    assert actor.feet.y > 5, actor.feet
    walk(actor, .5, -X)
    assert actor.feet.x < 1
    cross = quad((-20,2,5), (20,2,5), (20,2,0), (-20,2,0))
    actor = Walker(world(floor(), wall()[::-1], cross), ZERO, 1.8)
    walk(actor, 2., X+Y, sprint=True)
    assert 1.6 < actor.feet.x < 1.8 and 1.6 < actor.feet.y < 1.8, actor.feet
    actor = Walker(world(floor(), floor(1.3, start=1)), ZERO, 1.8)
    assert not actor.can_place(X * 2)
    walk(actor)
    assert actor.feet.x < 1., actor.feet
    print('Oblique wall sliding, corner contacts and headroom')


def check_stairs():
    stairs = [floor(end=1)]
    for i in range(4):
        x = 1+i*.5
        stairs.extend([floor((i+1)*.28, x, x+.5), wall(x, i*.28, (i+1)*.28)])
    stairs.extend([floor(1.12, 3), wall(4, 1.12, 2)])
    actor = Walker(world(*stairs), ZERO, 1.8)
    walk(actor, 2.)
    assert abs(actor.feet.z-1.12) < 1e-4 and 3.6 < actor.feet.x < 4, actor.feet
    walk(actor, 1.5, -X)
    assert abs(actor.feet.z) < 1e-4 and actor.grounded, actor.feet
    actor = Walker(world(*stairs, floor(1.94, .5, 2)), ZERO, 1.8)
    walk(actor, 1.)
    assert actor.feet.x < 1. and actor.grounded, actor.feet
    ramp = quad((.5,-2,0), (3,-2,1.25), (3,2,1.25), (.5,2,0))
    actor = Walker(world(floor(end=.5), ramp, floor(1.25,3)), ZERO, 1.8)
    walk(actor, 2.)
    assert abs(actor.feet.z-1.25) < .001, actor.feet
    walk(actor, 2.5, -X)
    assert actor.grounded and abs(actor.feet.z) < .001, actor.feet
    actor.place(Vector((1.,0,.25)))
    actor.advance(1/60, ZERO, jump=True)
    assert actor.velocity.z > 0 and actor.can_place(actor.spawn)
    walk(actor, 1., ZERO)
    assert actor.grounded and abs(actor.feet.z-.25) < .001
    actor = Walker(world(floor(end=1), floor(start=1.08)), ZERO, 1.8)
    walk(actor)
    assert actor.feet.x > 2 and actor.grounded
    print('Stairs, low doorway, ramps and short seams')


def check_hulls():
    # Moving forward while descending used to put the feet below the upper
    # face. A second ray then interpreted that same panel as an overhead beam.
    for height in (1.446, 1.8, 2.066):
        for fps in (12, 30, 60, 90, 144):
            for slope in (.58, .84, 1., 1.3, 2., 3.):
                ramp = quad((0,-5,0), (15,-5,15*slope), (15,5,15*slope), (0,5,0))
                actor = Walker(world(floor(end=0), ramp), -X*2, height)
                walk(actor, .25, X, fps=fps, sprint=True, thrust=True)
                for _ in range(round(1.4*fps)):
                    actor.advance(1/fps, X, sprint=True)
                    assert actor.feet.z >= max(0., actor.feet.x*slope)-.001, actor.feet
                if slope <= 1.:
                    assert actor.grounded and actor.feet.x > 6., actor.feet
                else:
                    walk(actor, 4., ZERO, fps=fps)
                    assert actor.grounded and abs(actor.feet.z) < .001, actor.feet

    # Uneven overlapping panels, alternating winding, convex crown, downhill exit.
    def hull(x):
        return 3*sin(pi*x/11.)

    faces = [floor(end=0), floor(start=11)]
    for i in range(14):
        x, y = i*11/14-.015, (i+1)*11/14+.015
        a, b = hull(x)+.03*(i%2), hull(y)+.03*(i%2)
        plate = quad((x,-5,a), (y,-5,b), (y,5,b), (x,5,a))
        faces.append(plate[::-1] if i%2 else plate)
    actor = Walker(world(*faces), -X*2, 1.8)
    walk(actor, .25, X, thrust=True)
    for _ in range(126):
        actor.advance(1/60, X, sprint=True)
        assert actor.feet.z >= max(0., hull(actor.feet.x))-.04
    assert actor.grounded and actor.feet.x > 11., actor.feet

    # Synthetic embedding in a seam: step out locally instead of treating
    # the hull as a ceiling or moving the spawn point.
    actor = Walker(world(floor(), floor(.54, start=1)), ZERO, 1.8)
    actor.feet = 2*X
    walk(actor, .1)
    assert actor.grounded and actor.feet.x >= 2. and abs(actor.feet.z-.54) < .001
    assert actor.spawn == ZERO
    print('Angled hull landings, sliding, mirrored plate seams and local recovery')


def check_flight():
    actor = Walker(world(floor(), floor(2.5)), ZERO, 1.8)
    walk(actor, 1., ZERO, thrust=True)
    assert actor.jetpack and 0 < actor.fuel < 1
    assert .65 < actor.feet.z < .701 and abs(actor.velocity.z) < 1e-5
    walk(actor, 1., ZERO)
    assert actor.grounded
    actor = Walker(world(floor(start=-100,end=100)), ZERO, 1.8)
    walk(actor, 1., X, thrust=True)
    assert actor.feet.z > 4 and actor.feet.x > 1
    assert actor.fuel_seconds == 10.
    walk(actor, 2.1, Y, thrust=True)
    assert actor.fuel > .6 and actor.jetpack
    walk(actor, 7., ZERO, thrust=True)
    assert actor.fuel == 0 and not actor.jetpack and actor.feet.y > 2
    walk(actor, 7., ZERO, thrust=True)
    assert actor.grounded and actor.fuel == 1 and not actor.jetpack
    walk(actor, .1, ZERO)
    walk(actor, .3, ZERO, thrust=True)
    assert actor.jetpack and not actor.grounded
    actor = Walker(world(floor(end=1)), ZERO, 1.8)
    walk(actor)
    assert not actor.grounded
    walk(actor, 6., ZERO)
    assert actor.grounded and actor.feet.length < .001, actor.feet
    for fps in (30, 60, 90, 120, 144, 240):
        gentle = Walker(world(floor()), ZERO, 1.8)
        gentle.thrust = .25
        walk(gentle, .5, ZERO, fps=fps, thrust=True)
        assert not gentle.grounded and .85 < gentle.feet.z < 1., (fps, gentle.feet)
    tuned = Walker(world(floor()), ZERO, 1.8)
    baseline = Walker(tuned.world, ZERO, 1.8)
    tuned.thrust, tuned.boost_speed = 1.5, .5
    tuned.fuel_seconds, tuned.recharge_seconds = 2., 4.
    for a in (baseline, tuned):
        walk(a, .5, X, thrust=True)
    assert tuned.feet.z > baseline.feet.z and tuned.speed < baseline.speed
    assert abs(tuned.fuel-.75) < 1e-5
    walk(tuned, .5, ZERO)
    assert abs(tuned.fuel-.8125) < 1e-5
    verticals = []
    for drive in (.25, 1., 2.5):
        pack = Walker(tuned.world, ZERO, 1.8)
        pack.boost_speed, pack.fuel_seconds = drive, float('inf')
        walk(pack, .5, X, thrust=True)
        assert pack.fuel == 1.
        verticals.append(pack.feet.z)
    assert max(verticals)-min(verticals) < .03
    tuned.place(ZERO)
    tuned.fuel = 0.
    walk(tuned, .5, ZERO)
    assert abs(tuned.fuel-.125) < 1e-5
    print('Jetpack, steering, independent tuning, fuel, ceiling, auto-respawn')


def check_camera():
    actor = Walker(world(floor(), wall(-1)), ZERO, 1.8)
    eye = actor.camera(X, False, 4)
    assert abs(eye.z - actor.eye_height) < .001
    camera = actor.camera(X, True, 4)
    assert -1 < camera.x < -.75 and actor.camera_distance > .75
    walk(actor, 1., X)
    camera = actor.camera(X, True, 4)
    assert actor.camera_distance < 2.
    for _ in range(60):
        actor.advance(1/60, ZERO)
        camera = actor.camera(X, True, 4)
    assert camera.x > -1 and actor.camera_distance > 3
    actor.place(Vector((-.65,0,0)))
    camera = actor.camera(X, True, 4)
    assert actor.camera_distance == 0 and abs(camera.x + .65) < .001
    actor.place(ZERO)
    assert actor.camera(UP, True, 4).z > 0
    actor = Walker(world(floor(), wall(.8)), ZERO, 1.8)
    camera = actor.camera(Y, True, 4., shoulder=.6)
    assert camera.x > .59 and camera.y < -3.9
    actor.place(X*.5)
    camera = actor.camera(Y, True, 4., shoulder=.6)
    assert .5 <= camera.x < .7 and camera.y < -3.9
    assert actor.camera(Y, False, 4., shoulder=.6).x == actor.feet.x
    print('Camera wall and floor occlusion, spring return, first-person fallback')


if __name__ == '__main__':
    start = time.perf_counter()
    check_movement()
    check_walls()
    check_stairs()
    check_hulls()
    check_flight()
    check_camera()
    print('PASS walk motion', round(time.perf_counter()-start, 3))
