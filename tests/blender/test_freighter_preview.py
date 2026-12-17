"""Place the real BBE kits on both tiers. Check geometry as well as metadata."""
import math
import time
import sys
from pathlib import Path
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report, QA

v2 = module('builder_v2')
preview = module('freighter_preview')
repeat = module('repeat_ports')
overlay = module('viewport_overlay')
for pid in repeat.CORRIDORS:
    assert len(repeat.ports(pid)) == preview.CORRIDORS[pid].bit_count(), pid
assert not repeat.plan(preview.WALKWAY, (0, 0, 4), (0, 0, 1), (0, 1, 0))
scene = bpy.context.scene
walk = preview.WALKWAY
directions = {1: (1, 0, 0), 2: (-1, 0, 0), 4: (0, 0, 1), 8: (0, 0, -1)}
origin = Matrix.Translation((43, -21, 66)) @ Matrix.Rotation(.61, 4, 'Z') @ v2.X_ROT_90 @ Matrix.Scale(1.4, 4)


def put(pid, x=0, z=0, y=0, yaw=0):
    part = v2.add_part(pid, high_res=detailed, build_rigs=False)
    part.object.matrix_world = origin @ Matrix.Translation((x, y, z)) @ Matrix.Rotation(yaw, 4, 'Y')
    return part


def refresh():
    bpy.context.view_layer.update()
    count = preview.refresh(scene)
    bpy.context.view_layer.update()
    assert not preview.refresh(scene), 'non-idempotent refresh'
    return count


def drop(*objects):
    for part in objects:
        bpy.data.objects.remove(part.object, do_unlink=True)


def mask(part):
    return part.object.data.get(preview.MASK, 0)


def blocked(mesh, bit):
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices], [p.vertices[:] for p in mesh.polygons])
    axis = Vector(directions[bit])
    return tree.ray_cast(2.6 * axis + Vector((.013, 1.62, .013)), axis, 3.1)[0] is not None


tested = []
for detailed in (False, True):
    scene.bbe_detailed_proxies = detailed
    center = put(walk)
    bpy.context.view_layer.update()
    record = center.serialise()
    refresh()
    assert mask(center) == 12, (center.object.name, center.object.data.items())
    if detailed:
        assert center.object.data.get(v2.MESH_TAG) == walk
    for target in (3, 12, 5, 6, 9, 10, 7, 11, 13, 14, 15):
        neighbors = [put(walk, 8*x, 8*z) for bit, (x, _, z) in directions.items() if target & bit]
        refresh()
        assert mask(center) == target, (mask(center), target)
        assert center.serialise() == record, (center.serialise(), record)
        mesh = center.object.data
        for bit, axis in directions.items():
            extent = max(v.co.dot(Vector(axis)) for v in mesh.vertices)
            assert (extent > 3.8) == bool(target & bit) and extent < 4.15, (bit, target, extent)
        drop(*neighbors)
        refresh()
        assert mask(center) == 12
    a, b = put(walk, 8, 0), put(walk, 0, 8)
    above = put(walk, -8, 0, 8)
    refresh()
    assert mask(center) == 5
    center.object.select_set(True)
    assert overlay.object_details(center.object)['Auto fit'] == 'Corner'
    b.object.matrix_world = origin @ Matrix.Translation((-8, 0, 0))
    refresh()
    assert mask(center) == 3
    drop(a, b, above, center)

    stairs = put('FRE_EXT_W_STA')
    platform = put(preview.PLATFORM, 0, 8)
    exit_part = put(walk, 0, -16, 8, math.pi / 2)
    side = put(walk, 8, 0)
    refresh()
    assert mask(platform) == 8 and mask(exit_part) == 3
    assert mask(side) == 12 and max(v.co.y for v in stairs.object.data.vertices) < 9.1
    drop(stairs, exit_part, side, platform)

    # Repeat and preview should agree on the same slightly rounded imported join.
    straight = put('FRE_CORR_A_STR')
    legacy = put('CUBEROOM_SPACE', 0, 8.012)
    refresh()
    assert mask(straight) == 4
    lanes = repeat.connections([straight.object], scene.objects)
    assert {tuple(p) for _, p, _, _, taken in lanes if taken} == {(0, 0, 4)}
    drop(straight, legacy)

    first = put('FRE_ROOM_TECH')
    second = put('FRE_ROOM_IND', 8)
    outside = put('FRE_CORR_A_STR', 0, -8)
    invalid = put('FRE_CORR_A_STR', -8)
    bpy.context.view_layer.update()
    before = first.serialise()
    refresh()
    assert mask(first) == 1 | 8 | (8 << 8), mask(first)
    assert mask(second) == 2 and mask(outside) == 4
    assert blocked(first.object.data, 2) and not blocked(first.object.data, 1)
    assert not blocked(first.object.data, 8) and blocked(first.object.data, 4)
    assert not blocked(second.object.data, 2)
    drop(second, outside, invalid)
    refresh()
    assert mask(first) == 0 and blocked(first.object.data, 1)
    assert first.serialise() == before
    door = put('FRE_FACE_DOOR_A', 0, 4)
    refresh()
    assert mask(first) == 4 | (4 << 4) and not blocked(first.object.data, 4)
    drop(door)
    window = put('FRE_FACE_WINDOW', 0, 4)
    refresh()
    assert mask(first) == 4 | (4 << 12)
    assert not blocked(first.object.data, 4) and blocked(first.object.data, 8)
    drop(window, first)
    tested.append('detailed' if detailed else 'simple')

# Re-open a saved elbow, then remove one connection and recover its straight.
center, east, front = put(walk), put(walk, 8), put(walk, 0, 8)
refresh()
assert mask(center) == 5
names = [part.object.name for part in (center, east, front)]
filename = str(QA / 'freighter_fixture.blend')
bpy.ops.wm.save_as_mainfile(filepath=filename)
bpy.ops.wm.open_mainfile(filepath=filename)
scene = bpy.context.scene
center, east, front = [bpy.data.objects[n] for n in names]
assert center.data[preview.MASK] == 5 and center.data.get(preview.SOURCE)
bpy.data.objects.remove(east, do_unlink=True)
# Let the real load/undo guard expire before rebuilding previews.
while not preview.undo_guard.history_ready():
    time.sleep(.05)
refresh()
assert center.data[preview.MASK] == 12
report('freighter_preview', dict(tiers=tested, walkway_layouts=22, saved_elbow=True))
