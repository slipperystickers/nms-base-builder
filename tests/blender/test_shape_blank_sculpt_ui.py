"""Exercise Blank Studio across Object and Sculpt modes with --enable-event-simulate."""
import os
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

ctx = bpy.context
bl = module('shape_blanks')
ui = module('shape_blank_ui')
surface = module('shape_surface')
health = module('shape_surface_health')


def exercise():
    win = ctx.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')

    def override():
        return ctx.temp_override(window=win, area=area, region=region)

    def event(kind, value, x, y):
        win.event_simulate(type=kind, value=value, x=round(region.x+x), y=round(region.y+y))

    def capture(name):
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA / (name + '.png')))

    def button(left, down):
        with override():
            x, y, w, h, scale = ui.rect(ctx)
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            event(kind, value, x+left*scale, y+h-down*scale)
            yield .15
        yield .52
        # Move the sculpt cursor and tooltips clear of the card for screenshots.
        event('MOUSEMOVE', 'NOTHING', region.width*.2, region.height*.44)
        yield .16

    def check_header(sculpt):
        key = win.as_pointer(), area.as_pointer()
        header = module('toolbar_surface')
        with override():
            assert bool(header._bounds.get((*key,'TOOL_HEADER'))) != sculpt
            assert (key in header._records) != sculpt
            assert module('asset_strip').visible(ctx) != sculpt
            if sculpt:
                assert not header._bounds.get((*key,'HEADER'))
                assert not header.HeaderEvents.poll(ctx)

    def check_mode(mode, obj):
        assert ctx.mode == mode, (ctx.mode, mode)
        assert ctx.active_object == obj, (ctx.active_object, obj)
        assert not hidden.select_get() and hidden.hide_get()
        assert hidden.name in ctx.scene.objects and hidden.matrix_world == hidden_pose

    ctx.preferences.view.show_splash = False
    event('ESC', 'PRESS', 350, 330)
    event('ESC', 'RELEASE', 350, 330)
    yield .35
    with override():
        ctx.scene.nms_main.new_file()
        ctx.scene.cursor.location = (0, 0, 0)
        hidden = bl.create(ctx, 'BOX')
        hidden.location.x = 20
        hidden.hide_set(True)
        body = bl.create(ctx, 'CYLINDER', 6, 6, 6)
        top = bl.create(ctx, 'SPHERE', 6, 6, 6)
        top.location.z = 3
        bottom = bl.create(ctx, 'SPHERE', 6, 6, 6)
        bottom.location.z = -3
        ctx.view_layer.update()
        hidden_pose = hidden.matrix_world.copy()
        visible = {body, top, bottom}
        rv = area.spaces.active.region_3d
        rv.view_rotation = Vector((.35, -1, .18)).to_track_quat('Z', 'Y')
        rv.view_perspective = 'ORTHO'
        rv.view_location = Vector((-2, 0, 0))
        rv.view_distance = 19
        area.tag_redraw()
    yield .65
    check_mode('OBJECT', bottom)
    assert set(ctx.selected_objects) == {bottom}
    original = {obj: surface.positions(obj.data) for obj in visible}
    capture('blank-single')
    check_header(False)
    yield from button(226, 67)  # Sculpt blank
    capture('blank-sculpt')
    check_header(True)
    check_mode('SCULPT', bottom)
    yield from button(225, 99)  # Next
    capture('blank-next')
    other = ctx.active_object
    assert other in {body, top}, other
    check_mode('SCULPT', other)
    yield from button(80, 99)  # Previous
    check_mode('SCULPT', bottom)
    yield from button(225, 99)  # Next
    check_mode('SCULPT', other)
    yield from button(154, 65)  # Return to BBE
    capture('blank-return')
    check_header(False)
    print('PASS unobstructed native Sculpt header, BBE toolbar restored on return',flush=True)
    check_mode('OBJECT', other)
    assert set(ctx.selected_objects) == {other}
    for obj, vertices in original.items():
        np.testing.assert_array_equal(surface.positions(obj.data), vertices, err_msg=obj.name)
    print('PASS Sculpt blank, Next, Previous, Next and Return to BBE without brush edits', flush=True)

    yield from button(225, 103)  # Select all blanks
    capture('blank-select-all')
    assert set(ctx.selected_objects) == visible, ctx.selected_objects
    assert not hidden.select_get()
    yield from button(80, 103)  # Merge 3 blanks
    capture('blank-merged')
    merged = ctx.active_object
    check_mode('OBJECT', merged)
    assert merged.get(bl.BLANK) == 'MERGED' and set(ctx.selected_objects) == {merged}
    assert {item['source'] for item in merged[bl.SOURCES].values()} == visible
    assert {o for o in ctx.scene.objects if o.get(bl.BLANK)} == {hidden, merged}
    topology = health.topology(merged.data)
    assert not topology['invalid'] and not topology['boundary'] and topology['components'] == 1, topology
    np.testing.assert_allclose(merged.dimensions, (6, 6, 12), atol=1.e-3)
    print('PASS Select all visible blanks and merge equal-radius cylinder with both spheres', flush=True)

    # A real brush stroke must edit the merged exterior and survive returning.
    before = surface.positions(merged.data)
    yield from button(226, 67)  # Sculpt blank
    check_mode('SCULPT', merged)
    with override():
        x, y = location_3d_to_region_2d(region, rv, merged.matrix_world.translation + Vector((.7, 0, 0)))
    event('MOUSEMOVE', 'NOTHING', x, y)
    yield .2
    event('LEFTMOUSE', 'PRESS', x, y)
    for step in range(1, 7):
        yield .08
        event('MOUSEMOVE', 'NOTHING', x+step*3, y+step*5)
    event('LEFTMOUSE', 'RELEASE', x+18, y+30)
    yield .35
    capture('blank-merged-sculpt')
    yield from button(154, 65)
    capture('blank-merged-return')
    check_mode('OBJECT', merged)
    assert set(ctx.selected_objects) == {merged}
    after = surface.positions(merged.data)
    assert before.shape != after.shape or np.max(np.abs(after-before)) > 1.e-5, 'No sculpt edit after returning'
    assert not any(o.get('ObjectID') for o in ctx.scene.objects)
    # Returning from a real brush stroke should let us edit the joined blank
    # through its normal dimensions without losing that stroke.
    yield from button(80, 135)
    assert merged.bbe_shape.studio_tab == 'SHAPE'
    start_height = merged.bbe_shape.height
    with override():
        assert bpy.ops.bbe.shape_exact(field='height', value=start_height * .8) == {'FINISHED'}
    yield .22
    np.testing.assert_allclose(surface.positions(merged.data), after * [1.,1.,.8], atol=2.e-6)
    with override():
        assert bpy.ops.bbe.shape_exact(field='height', value=start_height) == {'FINISHED'}
        assert bpy.ops.bbe.shape_action(action='HOME') == {'FINISHED'}
    yield .22
    np.testing.assert_allclose(surface.positions(merged.data), after, atol=2.e-6)
    print('PASS exact resize of a merged blank preserves the brush stroke', flush=True)
    # The optional repair must work from the sculpted surface and be undoable.
    dims = merged.dimensions.copy()
    with override():
        bpy.ops.ed.undo_push(message='Sculpted blank')
    yield from button(151, 314)
    assert ctx.active_object == merged and health.valid_geometry(merged.data)
    assert len(merged[bl.SOURCES])==3
    rebuilt = surface.positions(merged.data)
    assert after.shape != rebuilt.shape or np.max(np.abs(after-rebuilt))>1.e-5
    np.testing.assert_allclose(merged.dimensions, dims, atol=1.e-4)
    with override():
        assert bpy.ops.ed.undo()=={'FINISHED'}
    yield .45
    np.testing.assert_allclose(surface.positions(ctx.active_object.data), after, atol=1.e-5)
    print('PASS Smooth seams and Undo on the current sculpt', flush=True)
    report('shape_blank_sculpt_gui', dict(passed=True, merged=3, vertices=len(after)))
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