"""Exercise regular Shape Studio pages on a blank with two other visible blanks.

Use Blender 5.1 with --enable-event-simulate in an isolated GUI session.
"""
import os
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, QA, report

ctx = bpy.context
bl = module('shape_blanks')
ui = module('shape_blank_ui')
studio = module('shape_studio')
surface = module('shape_surface')


def exercise():
    win = ctx.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')

    def override():
        return ctx.temp_override(window=win, area=area, region=region)

    def event(kind, value, x, y):
        win.event_simulate(type=kind, value=value, x=round(region.x+x), y=round(region.y+y))

    def capture(name):
        event('MOUSEMOVE', 'NOTHING', region.width*.2, region.height*.44)
        yield .22
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA / ('blank-edit-' + name + '.png')))

    def click(x, y):
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            event(kind, value, x, y)
            yield .14
        yield .25

    def open_page(left, tab):
        with override():
            x, y, w, h, scale = ui.rect(ctx)
        yield from click(x+left*scale, y+h-135*scale)
        with override():
            assert studio.valid_root(ctx) == root and s.studio_tab == tab, (tab, s.studio_tab)
        check_scene()

    def page_button(left, down):
        with override():
            x, y, w, h, scale = studio.rect(ctx, root)
        yield from click(x+left*scale, y+h-down*scale)

    def home():
        with override():
            x, y, w, h, scale = studio.rect(ctx, root)
        yield from click(x+80*scale, y+41*scale)
        assert s.studio_tab == 'HOME', s.studio_tab
        check_scene()

    def drag(start, end, cancel=False):
        before = surface.positions(root.data)
        event('MOUSEMOVE', 'NOTHING', *start)
        yield .13
        event('LEFTMOUSE', 'PRESS', *start)
        for point in (start.lerp(end, .5), end):
            yield .12
            event('MOUSEMOVE', 'NOTHING', *point)
        yield .18
        preview = surface.positions(root.data)
        assert not np.allclose(before, preview), (s.studio_tab, start, 'preview did not update')
        check_scene()
        if cancel:
            event('ESC', 'PRESS', *end)
            event('ESC', 'RELEASE', *end)
            yield .2
        event('LEFTMOUSE', 'RELEASE', *end)
        yield .3
        np.testing.assert_allclose(surface.positions(root.data), before if cancel else preview, atol=1.e-5)
        check_scene()

    def slider(down, start, end, cancel=False):
        with override():
            x, y, w, h, scale = studio.rect(ctx, root)
        row = y+h-down*scale
        yield from drag(Vector((x+start*scale, row)), Vector((x+end*scale, row)), cancel)

    def check_scene():
        assert ctx.mode == 'OBJECT' and ctx.active_object == root and set(ctx.selected_objects) == {root}
        assert {o for o in ctx.scene.objects if o.get(bl.BLANK)} == {root, *others}
        assert not any(o.get('ObjectID') or o.get('bbe_shape_controller') for o in ctx.scene.objects)
        for obj, (pose, vertices) in others.items():
            assert obj.matrix_world == pose
            np.testing.assert_array_equal(surface.positions(obj.data), vertices)

    ctx.preferences.view.show_splash = False
    event('ESC', 'PRESS', 350, 330)
    event('ESC', 'RELEASE', 350, 330)
    yield .35
    with override():
        ctx.scene.nms_main.new_file()
        ctx.scene.cursor.location = (0, 0, 0)
        head = bl.create(ctx, 'SPHERE', 2)
        head.location.z = 4.4
        leg = bl.create(ctx, 'CYLINDER', 2, 2, 2.8)
        leg.location.z = -4.4
        root = bl.create(ctx, 'OBLATE', 6)
        s = root.bbe_shape
        ctx.view_layer.update()
        others = {obj: (obj.matrix_world.copy(), surface.positions(obj.data)) for obj in (head, leg)}
        rv = area.spaces.active.region_3d
        rv.view_rotation = Vector((.3, -1, .18)).to_track_quat('Z', 'Y')
        rv.view_perspective = 'ORTHO'
        rv.view_location = Vector((-2.3, 0, 0))
        rv.view_distance = 11 * max(region.width, region.height) / min(region.width, region.height)
        area.tag_redraw()
    yield .65
    check_scene()
    assert s.shell == 'OBLATE'
    yield from capture('home')
    yield from open_page(80, 'SHAPE')
    yield from slider(81, 86, 108)  # Width
    assert s.width > 7 and abs(root.dimensions.x-s.width) < .001, (root.dimensions, s.width)
    yield from slider(167, 55, 74)  # Height
    assert s.height > 4 and abs(root.dimensions.z-s.height) < .001, (root.dimensions, s.height)
    size = (s.width, s.depth, s.height)
    yield from slider(124, 86, 111, cancel=True)  # Cancel a depth change
    assert (s.width, s.depth, s.height) == size
    yield from capture('dimensions')
    yield from home()
    print('PASS live dimensions, cancel depth and return to blank card', size, flush=True)

    yield from open_page(226, 'DEFORM')
    yield from slider(182, 154, 169)  # Bend
    assert .1 < s.bend < .6, s.bend
    bent = surface.positions(root.data)
    yield from page_button(246, 92)  # Planes
    assert s.plane_mode
    yield from page_button(80, 121)  # Bend
    yield from page_button(154, 150)  # YZ
    assert studio.plane_label(s, 'bend') == 'YZ'
    assert not np.allclose(surface.positions(root.data), bent)
    yield from capture('deform')
    yield from page_button(55, 92)  # Strength
    assert not s.plane_mode
    yield from slider(225, 161, 184)  # Pinch
    assert s.pinch > .05, s.pinch
    edited = surface.positions(root.data)
    yield from home()
    yield from capture('return')
    yield from open_page(80, 'SHAPE')
    assert (s.width, s.depth, s.height) == size
    np.testing.assert_allclose(surface.positions(root.data), edited, atol=1.e-5)
    # The grip sits on the deformed surface. Drag it inward in the viewport.
    local = module('shape_deform').map_points(np.array([[s.width/2, 0., 0.]]), s)[0]
    grip = location_3d_to_region_2d(region, rv, root.matrix_world @ Vector(local))
    deform = (s.bend, s.bend_plane, s.pinch)
    yield from drag(grip, grip - Vector((26, 0)))
    assert s.width < size[0]-.1 and (s.depth, s.height) == size[1:]
    assert (s.bend, s.bend_plane, s.pinch) == deform
    yield from capture('grip')
    yield from home()
    assert not addon.BUILDER.serialise(for_save=True)['Objects']
    report('shape_blank_edit_gui', dict(passed=True, dimensions=size, grip_width=s.width,
                                       bend=s.bend, pinch=s.pinch, parts=0))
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