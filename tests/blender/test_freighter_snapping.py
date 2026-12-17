"""Blender test for every freighter catalog ID, including legacy placement frames."""
import csv
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import D, module, report

snap = module('base_snapping')
markers = module('snap_markers')
v2 = module('builder_v2')
pivot = module('utils.mirror_pivot')
with (D/'resources/DT_PartDefinition.csv').open(encoding='utf16') as stream:
    parts = sorted({r[0].lstrip('^') for r in csv.reader(stream) if r[4] in {'Freighter', 'Freighter Storage'}})
assert len(parts) >= 78
assert all(snap.catalog()['parts'][p]['freighter'] for p in parts)
ports = {p: [f for f in snap.freighter_faces(p) if f.kind != 'Blocked'] for p in parts}
frames = {p: {c: frame for _, c, _, _, frame in snap._sockets(p)} for p in parts}
assert not snap.freighter_faces('W_WALL')
assert {p for p in parts if not ports[p]} == {'FRE_ROOM_LADDER', 'TELEPORTER_F'}
for pid in ('FRE_EXT_W_STA', 'FRE_CORR_STA', 'FRE_CORR_STA_B', 'FRE_CORR_G_STA'):
    assert {f.position for f in ports[pid]} == {(0, 0, 4), (0, 8, -12)}
    assert sum(f.kind == 'Blocked' for f in snap.freighter_faces(pid)) == 10
assert {f.position for f in ports['CORSTAIRS_SPACE']} == {(4, 0, 0), (-4, 4, 0)}
assert {f.position for f in ports['FRE_EXT_WALKWAY']} == {(4, 0, 0), (-4, 0, 0), (0, 0, 4), (0, 0, -4)}
assert {f.position for f in ports['FRE_CORR_A_L']} == {(4, 0, 0), (0, 0, 4)}
assert not snap._local_options('FRE_FACE_WALL', 'FRE_EXT_W_STA')
assert not snap._local_options('FRE_FACE_WINDOW', 'FRE_EXT_WALKWAY')
walk_pairs = snap._local_options('FRE_EXT_WALKWAY', 'FRE_EXT_WALKWAY')
assert len(walk_pairs) == 16 and all(abs(point.y) < .001 for _, _, point, _ in walk_pairs)
assert len(snap._local_options('FRE_ROOM_LADDER', 'FRE_CORR_A')) == 16
assert len(snap._local_options('TELEPORTER_F', 'FRE_ROOM_B')) == 4


def near(a, b):
    assert max(abs(v) for row in a-b for v in row) < 2.e-4, (a, b)


def expected(sid, tid):
    if not ports[sid] or not ports[tid]:
        return None
    if sid.startswith('FRE_FACE_') or tid.startswith('FRE_FACE_'):
        face, host = (sid, tid) if sid.startswith('FRE_FACE_') else (tid, sid)
        return 2 * sum(ports[face][0].kind in f.attachments for f in ports[host])
    stacked = all(any(kind == 'Top' for _, _, kind, _, _ in snap._sockets(pid)) for pid in (sid, tid))
    return len(ports[sid]) * len(ports[tid]) + 2 * int(stacked)


placements = compatible = 0
for sid in parts:
    peers = set()
    for tid in parts:
        pairs = snap._local_options(sid, tid)
        count = expected(sid, tid)
        if count is not None:
            assert len(pairs) == count, (sid, tid, len(pairs), count)
        if pairs:
            peers.add(tid)
            compatible += 1
        seen = set()
        for key, channel, position, relative in pairs:
            sc, tc = channel.split('>')
            near(relative @ frames[sid][sc], frames[tid][tc])
            assert (position-frames[tid][tc].translation).length < 2.e-4
            assert abs(relative.to_3x3().determinant()-1) < 2.e-4
            signature = key, tuple(round(x, 4) for row in relative for x in row)
            assert signature not in seen, (sid, tid, signature)
            seen.add(signature)
            placements += 1
    assert peers, sid


# Exercise physical FBX and HD parts through selection, click, cycle and export.
clicks = 0
for detailed in (False, True):
    bpy.context.scene.bbe_detailed_proxies = detailed
    for sid, tid in [('FRE_EXT_WALKWAY', 'FRE_EXT_W_STA'), ('FRE_EXT_W_STA', 'FRE_EXT_WALKWAY'),
                     ('FRE_EXT_PLATFOR', 'FRE_CORR_STA'), ('CORSTAIRS_SPACE', 'FRE_CORR_A_STR'),
                     ('FRE_FACE_DOOR_A', 'FRE_EXT_W_STA'), ('S_CONTAINER0', 'FRE_ROOM_B')]:
        moving = v2.add_part(sid, build_rigs=False, high_res=detailed)
        anchor = v2.add_part(tid, build_rigs=False, high_res=detailed)
        world = Matrix.Translation((34, 15, 3)) @ Matrix.Rotation(.64, 4, 'Z') @ v2.X_ROT_90 @ Matrix.Scale(.4, 4)
        anchor.matrix_world = pivot.display_matrix(world, tid) if pivot.is_normalized(anchor.object) else world
        for obj in bpy.context.selected_objects:
            obj.select_set(False)
        moving.object.select_set(True)
        anchor.object.select_set(True)
        bpy.context.view_layer.objects.active = anchor.object
        bpy.context.view_layer.update()
        before = anchor.matrix_world.copy()
        assert bpy.ops.bbe.quick_snap() == {'FINISHED'}, (sid, tid)
        points = markers.options(moving.object, anchor.object)
        if tid == 'FRE_EXT_W_STA':
            assert len(points) == 2
        if sid == 'FRE_EXT_W_STA':
            # The browser uses quick snap's initial placement. Start upwards,
            # click again to descend, then keep descending on the next edge.
            assert abs((world.inverted() @ moving.matrix_world.translation).y) < 1.e-4
            for i in (0, 1):
                assert bpy.ops.bbe.click_snap_point(target_key=points[i][0]) == {'FINISHED'}
                bpy.context.view_layer.update()
                assert abs((world.inverted() @ moving.matrix_world.translation).y + 8) < 1.e-4
                clicks += 1
        for key, pos in points:
            native = world.inverted() @ pos
            options = [p for p in snap._local_options(sid, tid) if p[0] == key]
            assert options and (options[0][2]-native).length < 1.e-4
            visited = set()
            for _ in options:
                assert bpy.ops.bbe.click_snap_point(target_key=key) == {'FINISHED'}
                bpy.context.view_layer.update()
                near(anchor.matrix_world, before)
                exported = v2.deserialise_matrix_world(moving.serialise())
                channel = snap.CACHE[moving.object.name, anchor.object.name][1]
                pose = next(p[3] for p in options if p[1] == channel)
                near(exported, world @ pose)
                if sid == 'FRE_EXT_WALKWAY':
                    center = (0, 8, -16) if native.y > 4 else (0, 0, 8)
                    assert (exported.translation - world @ Vector(center)).length < 1.e-4
                visited.add(channel)
                clicks += 1
            assert len(visited) == len(options)
        bpy.data.objects.remove(moving.object, do_unlink=True)
        bpy.data.objects.remove(anchor.object, do_unlink=True)

report('freighter_snapping', dict(freighter_ids=len(parts), pairs=len(parts)**2, compatible=compatible,
                                  placements=placements, registered_clicks=clicks))
