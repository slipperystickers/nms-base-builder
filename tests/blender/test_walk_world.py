"""Static walk collision regression. Run in an isolated factory-startup Blender."""
from pathlib import Path
from random import Random
import sys
from time import perf_counter

import bpy
from mathutils import Vector


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'addons' / 'no_mans_sky_base_builder'))
from walk_world import World
from walk_motion import Walker


assert bpy.app.background and not bpy.data.filepath, "Run with --background --factory-startup"
bpy.ops.wm.read_factory_settings(use_empty=True)
ctx = bpy.context
empty = World(ctx)
assert empty.count == 0 and empty.bounds is None
empty.close()

grid = World(ctx, ground=True)
assert grid.ground == 0.
origin = Vector((40., -50., 100.))
hit, normal, _, depth = grid.ray_cast(origin, Vector((0, 0, -1)), 150.)
assert hit.z == 0. and normal.z == 1. and depth == 100.
walker = Walker(grid, origin, 1.9)
walker.grounded = False
for i in range(600):
    walker.advance(1/60, Vector())
assert walker.grounded and abs(walker.feet.z) < .001
assert walker.camera(Vector((0, .2, .98)).normalized(), True, 6., shoulder=.4).z > 0.
grid.close()

floor = bpy.data.meshes.new('Test deck')
floor.from_pydata([(-1,-1,0), (1,-1,0), (1,1,0), (-1,1,0)], [], [(0,1,2,3)])


def tile(x, y=0, z=0, collection=None):
    obj = bpy.data.objects.new('Tile', floor)
    (collection or ctx.scene.collection).objects.link(obj)
    obj.location = (x, y, z)
    return obj


main = tile(0)
main['ObjectID'] = 'CUBEFLOOR'
main.select_set(True)
ctx.view_layer.objects.active = main
# These fully overlap the deck. Neither markers nor hidden geometry should collide.
tile(0,z=1).hide_viewport = True
tile(0,z=2).display_type = 'WIRE'
tile(0,z=3)['bbe_pilot_reference'] = True
tile(0,z=4)['bbe_character_reference'] = True
tile(0,z=5)['SnapID'] = 'POWER_CONTROL'
tile(0,z=6)['bbe_bend_surface'] = True
tile(0,z=7)['bbe_chair_reference'] = True
tile(0,z=8)['zk_sieve_part'] = 'TEST'
tile(0,z=9).scale = (0,0,0)
# Holographic door across the landing ray. Check both the normal and
# serialized identifiers, plus a collection instance tagged at its root.
for i, part in enumerate(('SET_CLASS_A', '^SET_CLASS_B', 'SET_CLASS_S', 'CLASSMARKER_A')):
    tile(0, z=.2+i*.14)['ObjectID'] = part
holo = bpy.data.collections.new('Hologram')
tile(0, z=.85, collection=holo)
door = bpy.data.objects.new('Settlement marker', None)
door['ObjectID'] = 'SET_CLASS_A'
door.instance_type = 'COLLECTION'
door.instance_collection = holo
ctx.scene.collection.objects.link(door)
# Collection instance with an unlinked source object.
source = bpy.data.collections.new('Tile library')
tile(1, z=1, collection=source)
instance = bpy.data.objects.new('Instanced platform', None)
instance.instance_type = 'COLLECTION'
instance.instance_collection = source
ctx.scene.collection.objects.link(instance)
instance.location.x = 10.
instance.scale = (3,2,3)
angled = tile(18)
angled.rotation_euler = (.47,.28,.23)
angled.scale = (1.7,-.88,.3)
# Same base mesh, different evaluated geometry.
thick = tile(22)
mod = thick.modifiers.new('Floor depth', 'SOLIDIFY')
mod.thickness = .35
mod.offset = 1
for i in range(2600):
    tile(30 + 2*(i%65), 2*(i//65), (i%7)*.1)
ctx.view_layer.update()
before = [(obj, obj.matrix_world.copy()) for obj in ctx.scene.objects]
start = perf_counter()
world = World(ctx)
built = perf_counter()-start
assert world.count == 2604, world.count
assert world.bounds[0].x < -.99 and world.bounds[1].x > 158.99
down = Vector((0,0,-1))
miss = (None, None, None, None)
assert world.ray_cast(Vector((0,0,1)),down,.98) == miss
assert world.ray_cast(Vector((5,0,10)),down,50) == miss
assert world.ray_cast(Vector(),Vector(),1) == miss


def check(x, z, length, expected, normal=-down):
    hit, n, index, distance = world.ray_cast(Vector((x,0,z)),down*2,length)
    assert hit is not None and abs(hit.z-expected) < .0001, (x,hit,expected)
    assert n.dot(normal) > .9999, (x,n,normal)
    assert 0 <= index < world.count and abs(distance-(z-expected)) < .0001


check(0, 10, 20, 0)
check(0, 1, 2, 0)
check(13, 5, 4, 3)
check(13, 50000, 51000, 3)
check(18, 1, 2, 0, angled.rotation_euler.to_matrix() @ -down)
check(22, 1, 2, .35)

# Cross-check rays across the tiled deck against Blender's native world query.
rng = Random(8)
rays = []
for i in range(250):
    pos = Vector((rng.uniform(36,145), rng.uniform(10,68), rng.uniform(1,4)))
    direction = Vector((rng.uniform(-1,1), rng.uniform(-1,1), -1)).normalized()
    rays.append((pos,direction,20 if i%2 else 3.))
start = perf_counter()
hits = [world.ray_cast(*ray) for ray in rays]
elapsed = perf_counter()-start
for (origin,direction,length), (hit,normal,_,depth) in zip(rays,hits):
    found, point, _, _, _, _ = ctx.scene.ray_cast(ctx.evaluated_depsgraph_get(), origin, direction, distance=length)
    assert (hit is not None) == found
    if found:
        assert (hit-point).length < .0001 and abs(depth-(point-origin).length) < .0001
world.close()
assert world.count == 0 and world.ray_cast(Vector((0,0,1)),down,2) == miss
assert ctx.active_object == main and ctx.selected_objects == [main]
assert before == [(obj, obj.matrix_world.copy()) for obj in ctx.scene.objects]
assert len(bpy.data.meshes) == 1
print(f'WALK WORLD PASS | {len(rays)} rays on 2604 placements | build {1000*built:.2f} ms | mixed {1e6*elapsed/len(rays):.1f} µs')
