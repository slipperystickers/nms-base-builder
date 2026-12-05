"""Windowed regression for undoing a moved SRT after automatic Corvette routing."""
import os
from pathlib import Path
import sys
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module

cables = module('cable_connections')


def snapshot(scene):
    parts = {}
    connections = {}
    for obj in scene.objects:
        kind = obj.get('ObjectID')
        if kind:
            parts[obj.name] = (kind, tuple(round(v, 4) for row in obj.matrix_world for v in row))
        if kind == 'U_MINIPORTAL':
            assert obj.matrix_world.col[1].xyz.normalized().z > .99999, obj.name
        if kind == cables.TELEPORT:
            ends = cables.endpoints(obj)
            owners = [cables.attached_device(end) for end in ends]
            assert all(owner and owner['ObjectID'] == 'U_MINIPORTAL' for owner in owners)
            assert all(end['bbe_socket_key'] == 'PORTAL_A' for end in ends)
            span = (ends[1].matrix_world.translation - ends[0].matrix_world.translation).length
            assert 0 < span <= 9.9, span
            connections[obj.name] = tuple((end.name, owner.name) for end, owner in zip(ends, owners))
    return parts, connections, {obj.name for obj in scene.objects}


def workflow():
    ctx = bpy.context
    window = ctx.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    override = dict(window=window, area=area, region=region)
    for key in ('ESC', 'LEFTMOUSE', 'LEFTMOUSE'):
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type=key, value=value, x=220, y=275)
            yield .12

    with ctx.temp_override(**override):
        ctx.scene.nms_main.new_file()
        ctx.scene.bbe_cable_distance_mode = 'COLLISION_SAFE'
        detailed = os.environ.get('BBE_TEST_SIMPLE') != '1'
        ctx.scene.bbe_detailed_proxies = detailed
        area.spaces.active.shading.type = 'MATERIAL' if detailed else 'SOLID'
        names = []
        for _ in range(2):
            bpy.ops.object.nms_asset_browser_object_selected('EXEC_DEFAULT', True, object_id='U_MINIPORTAL')
            names.append(ctx.view_layer.objects.active.name)
        assert len(set(names)) == 2
        bpy.ops.transform.translate('EXEC_DEFAULT', True, value=(20.84, 0, 0))
        ctx.view_layer.update()
        bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=cables.TELEPORT,
                                           repeat_placement=True, launch_ready=True)
        for name in names:
            bpy.ops.bbe.click_cable_target('EXEC_DEFAULT', True, owner=name, key='PORTAL_A', kind=cables.TELEPORT)
        module('cable_targets').cancel(ctx)
    yield .7

    with ctx.temp_override(**override):
        for obj in ctx.selected_objects:
            obj.select_set(False)
        end = ctx.scene.objects[names[-1]]
        end.select_set(True)
        ctx.view_layer.objects.active = end
        before = snapshot(ctx.scene)
        bpy.ops.transform.translate('EXEC_DEFAULT', True, value=(0, 0, 34.8971))
    yield .7
    moved = snapshot(ctx.scene)
    assert len(moved[1]) > len(before[1])
    for _ in range(3):
        for redo, expected in ((False, before), (True, moved)):
            for value in ('PRESS', 'RELEASE'):
                window.event_simulate(type='Z', value=value, ctrl=True, shift=redo, x=440, y=330)
            yield .7
            assert snapshot(ctx.scene) == expected, 'Redo mismatch' if redo else 'Undo mismatch'
    print('PASS teleporter move, Ctrl+Z and redo with attached, length-limited relay pairs', flush=True)


steps = workflow()


def advance():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(advance, first_interval=1.5)
