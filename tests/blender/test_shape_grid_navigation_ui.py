"""Exercise Surface Grid navigation via --enable-event-simulate in an isolated GUI."""
import os
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, addon, report

ctx = bpy.context
menu = module('menu_surface')
shapes = module('shapes')
ui = module('shape_bend_ui')
nav = module('wasd_navigation')


def exercise():
    win = ctx.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    key = area.as_pointer()
    region = next(r for r in area.regions if r.type == 'WINDOW')

    def override():
        return ctx.temp_override(window=win, area=area, region=region)

    def event(kind, value='PRESS', dx=0, dy=0, shift=False, position=None):
        x, y = position or (.68 * region.width, .52 * region.height)
        win.event_simulate(type=kind, value=value, x=round(region.x+x+dx),
                           y=round(region.y+y+dy), shift=shift)

    def click(x, y):
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            event(kind, value, position=(x, y))
            yield .14
        yield .25

    def button(label):
        with override():
            x, y, w, h = ui._pickers[key].card_layout(ctx)[1][label]
        yield from click(x+w/2, y+h/2)

    def cancel():
        event('ESC')
        event('ESC', 'RELEASE')
        yield .35
        assert key not in ui._pickers, 'Esc outside navigation did not close Surface Grid'

    ctx.preferences.view.show_splash = False
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    if not prefs.bbe_wasd_enabled:
        prefs.bbe_wasd_enabled = True
    yield from cancel()
    with override():
        ctx.scene.nms_main.new_file()
        s = ctx.scene.bbe_shape
        s.dimension = 'D3'
        s.shell = 'SPHERE'
        s.width = s.depth = s.height = 16
        s.fit = s.fill_gaps = True
        root = shapes.build(ctx, new=True)
        ctx.view_layer.update()
        parts = shapes.shape_parts(root)
        rv = area.spaces.active.region_3d
        rv.view_rotation = Vector((.2, -1, .16)).to_track_quat('Z', 'Y')
        rv.view_perspective = 'ORTHO'
        rv.view_location = root.matrix_world.translation+Vector((-3, 0, 0))
        rv.view_distance = 23
        area.tag_redraw()
        shapes.choose(ctx, [root])
    yield .5

    def navigate(mode):
        picker = ui._pickers[key]
        live = picker.live
        selected, active = set(ctx.selected_objects), ctx.active_object
        poses = np.array([p.matrix_world for p in parts])
        position = rv.view_location.copy()
        rotation = rv.view_rotation.copy()
        distance, perspective = rv.view_distance, rv.view_perspective
        if live:
            mask, points = live.state.mask.copy(), live.state.points.copy()

        def intact():
            assert nav._active is None, (mode, 'navigation stuck')
            assert ui._pickers.get(key) == picker and picker.live is live, (mode, 'editor closed')
            assert (live.tool if live else picker.mode) == mode, (mode, 'mode changed')
            assert selected == set(ctx.selected_objects) and ctx.active_object == active, (mode, 'selection')
            if live:
                assert not live.drag and np.array_equal(live.state.mask, mask), (mode, 'paint changed')
                assert np.array_equal(live.state.points, points), (mode, 'sculpt changed')
            assert np.array_equal(poses, [p.matrix_world for p in parts]), (mode, 'objects moved')

        # Native Blender shortcuts must still reach Blender's own keymap.
        for shift in (False, True):
            before = rv.view_location.copy() if shift else rv.view_rotation.copy()
            event('MOUSEMOVE', 'NOTHING', shift=shift)
            event('MIDDLEMOUSE', shift=shift)
            yield .13
            event('MOUSEMOVE', 'NOTHING', 18, 9, shift)
            yield .13
            event('MOUSEMOVE', 'NOTHING', 43, 23, shift)
            event('MIDDLEMOUSE', 'RELEASE', 43, 23, shift)
            yield .18
            if shift:
                assert (rv.view_location-before).length > .01, (mode, 'pan')
            else:
                assert before.rotation_difference(rv.view_rotation).angle > .001, (mode, 'orbit')
            intact()
        if mode == 'SCULPT':
            # Use Blender's on-screen pan button in the factory layout. It
            # must win over the brush, even with an active sculpt operator.
            top = min(r.y for r in area.regions if r.type in {'HEADER','TOOL_HEADER'})
            scale = ctx.preferences.system.ui_scale
            handle = (region.width-23*scale, top-region.y-140*scale)
            before = rv.view_location.copy()
            event('MOUSEMOVE', 'NOTHING', position=handle)
            yield .18
            event('LEFTMOUSE', position=handle)
            yield .15
            event('MOUSEMOVE', 'NOTHING', 14, 6, position=handle)
            yield .15
            event('MOUSEMOVE', 'NOTHING', 20, 12, position=handle)
            event('LEFTMOUSE', 'RELEASE', 20, 12, position=handle)
            yield .25
            assert (rv.view_location-before).length > .01, (mode, 'pan gizmo', picker.notice)
            intact()
            print('PASS viewport pan gizmo', flush=True)
        before = rv.view_distance
        event('MOUSEMOVE', 'NOTHING')
        event('WHEELUPMOUSE')
        yield .28
        assert rv.view_distance < before, (mode, 'zoom')
        intact()

        # Click and release without travelling. The next real RMB press must
        # still reach the viewport, with no context menu eating events.
        event('MOUSEMOVE', 'NOTHING')
        event('RIGHTMOUSE')
        yield .2
        assert nav._active is not None, (mode, 'RMB did not start WASD')
        event('RIGHTMOUSE', 'RELEASE')
        yield .2
        intact()
        event('RIGHTMOUSE')
        yield .2
        assert nav._active is not None, (mode, 'RMB blocked after click')
        before = rv.view_location.copy()
        event('W')
        yield .4
        assert (rv.view_location-before).length > .01, (mode, 'W did not move view')
        event('W', 'RELEASE')
        event('RIGHTMOUSE', 'RELEASE')
        yield .2
        intact()

        # Esc while holding RMB exits navigation only.
        event('RIGHTMOUSE')
        yield .2
        assert nav._active is not None, (mode, 'RMB blocked after MMB')
        event('ESC')
        event('ESC', 'RELEASE')
        event('RIGHTMOUSE', 'RELEASE')
        yield .22
        intact()
        if mode == 'PAINT':
            # Independently bound the painted panels. With no Blender selection
            # active both shortcuts should focus this patch of the sphere.
            corners = np.array([part.matrix_world @ Vector(corner)
                                for part, selected_part in zip(live.state.parts, mask) if selected_part
                                for corner in part.bound_box])
            target = Vector((corners.min(axis=0) + corners.max(axis=0)) * .5)
            assert (target-root.matrix_world.translation).length > 1.
            for shortcut in ('F', 'NUMPAD_PERIOD'):
                rv.view_location = position
                rv.view_distance = 90
                event(shortcut)
                event(shortcut, 'RELEASE')
                yield .25
                assert (rv.view_location-target).length < .001, (shortcut, 'painted area center')
                assert rv.view_distance < 90, (shortcut, 'painted area zoom')
                intact()
            print('PASS F and Numpad . frame the painted area', flush=True)
        rv.view_location, rv.view_rotation = position, rotation
        rv.view_distance, rv.view_perspective = distance, perspective
        area.tag_redraw()
        yield .2
        print('PASS', mode, 'RMB click, WASD, orbit, pan, zoom, navigation Esc', flush=True)

    with override():
        assert bpy.ops.bbe.custom_menu('INVOKE_DEFAULT', menu='SHAPES') == {'RUNNING_MODAL'}
    yield .4
    panel = menu._sessions[key]
    node, geom = next((n, g) for n, g in panel.leaves if n.options.get('identifier') == 'bbe.bend_existing_parts')
    x, y, w, h = panel.rect(geom)
    assert panel.visible((x, y, w, h)) and node.can_click
    yield from click(x+w/2, y+h/2)
    assert key not in menu._sessions
    yield from navigate('SHELL')
    yield from button('WHOLE')
    yield from navigate('GRID')
    yield from button('SCULPT')
    yield from navigate('SCULPT')
    yield from button('PAINT')
    with override():
        center = location_3d_to_region_2d(region, rv, root.matrix_world.translation)
    yield from click(*center)
    mask = ui._pickers[key].live.state.mask
    assert mask.any() and not mask.all(), 'Expected partial painted selection'
    yield from navigate('PAINT')
    yield from cancel()
    assert all(p.parent == root and p.select_get() for p in parts) and ctx.active_object == root
    report('shape_grid_navigation_gui', dict(passed=True, parts=len(parts)))
    bpy.ops.wm.quit_blender()


steps = exercise()


def tick():
    try:
        return next(steps, None)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2)