"""Run with --enable-event-simulate and isolated Blender 5.1 factory settings."""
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
health = module('shape_surface_health')
surface = module('shape_surface')


def closed(mesh):
    topology = health.topology(mesh)
    assert topology == dict(invalid=0, boundary=0, components=1, euler=2), topology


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
        yield .25
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA / ('seams-' + name + '.png')))

    def button(left, down):
        with override():
            x, y, w, h, scale = ui.rect(ctx)
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            event(kind, value, x+left*scale, y+h-down*scale)
            yield .14
        yield .45

    ctx.preferences.view.show_splash = False
    event('ESC', 'PRESS', 350, 330)
    event('ESC', 'RELEASE', 350, 330)
    yield .35
    with override():
        ctx.scene.nms_main.new_file()
        ctx.scene.cursor.location = (0, 0, 0)
        body = bl.create(ctx, 'CYLINDER', 6, 6, 6)
        top = bl.create(ctx, 'SPHERE', 6, 6, 6)
        top.location.z = 3
        bottom = bl.create(ctx, 'SPHERE', 6, 6, 6)
        bottom.location.z = -3
        ctx.view_layer.update()
        space = area.spaces.active
        rv = space.region_3d
        rv.view_rotation = Vector((0, -1, 0)).to_track_quat('Z', 'Y')
        rv.view_perspective = 'ORTHO'
        rv.view_location = Vector((-1.45, 0, 0))
        rv.view_distance = 10 * max(region.width, region.height) / min(region.width, region.height)
        space.overlay.show_floor = space.overlay.show_cursor = False
        area.tag_redraw()
    yield .65
    yield from button(225, 103)  # Select all blanks
    assert set(ctx.selected_objects) == {body, top, bottom}
    yield from button(225, 67)  # Merge & Sculpt
    yield from capture('before')
    merged = ctx.active_object
    assert merged.get(bl.BLANK) == 'MERGED' and ctx.mode == 'SCULPT'
    assert {item['source'] for item in merged[bl.SOURCES].values()} == {body, top, bottom}
    mesh = merged.data
    closed(mesh)
    original = surface.positions(mesh)
    edges = np.array([e.vertices[:] for e in mesh.edges])
    lengths = np.linalg.norm(original[edges[:, 0]] - original[edges[:, 1]], axis=1)
    typical = float(np.median(lengths))
    valid_initially = health.valid_geometry(mesh)
    # Distance to the capsule's center segment should be the original radius.
    line = np.zeros_like(original)
    line[:, 2] = np.clip(original[:, 2], -3., 3.)
    deviation = float(np.max(np.abs(np.linalg.norm(original - line, axis=1) - 3.)))
    print('Merged shell', len(original), 'edge lengths min, median, max', lengths.min(), typical, lengths.max(),
          'valid geometry', valid_initially, 'max radial error', deviation, flush=True)

    def stroke(z, reverse):
        # Cross the ring where a hemisphere is tangent to the cylinder.
        with override():
            path = [location_3d_to_region_2d(region, rv, Vector((.65, -2.93, z+offset)))
                    for offset in np.linspace(-.65, .65, 11)]
        if reverse:
            path.reverse()
        event('MOUSEMOVE', 'NOTHING', *path[0])
        yield .13
        event('LEFTMOUSE', 'PRESS', *path[0])
        for point in path[1:]:
            yield .05
            event('MOUSEMOVE', 'NOTHING', *point)
        event('LEFTMOUSE', 'RELEASE', *path[-1])
        yield .17

    for brush, repeats in [('Draw', 2), ('Smooth', 3)]:
        with override():
            asset = 'brushes/essentials_brushes-mesh_sculpt.blend/Brush/' + brush
            assert bpy.ops.brush.asset_activate(asset_library_type='ESSENTIALS',
                                                relative_asset_identifier=asset) == {'FINISHED'}
        yield .4
        assert ctx.tool_settings.sculpt.brush.name == brush, ctx.tool_settings.sculpt.brush.name
        for z in (3, -3):
            for i in range(repeats):
                before = surface.positions(mesh)
                yield from stroke(z, i % 2)
                after = surface.positions(mesh)
                delta = np.linalg.norm(after-before, axis=1)
                near = np.abs(original[:, 2] - z) < .5
                print(brush, z, i+1, 'peak change', delta[near].max(), flush=True)
                assert delta[near].max() > 1.e-5, (brush, z, i, 'No brush feedback at join')
                assert delta[~near & (np.abs(original[:, 2] - z) > 4)].max() < 1.e-5, 'Other join moved'
        yield from capture(brush.lower())
        closed(mesh)

    yield from button(154, 65)  # Return to BBE
    yield from capture('return')
    assert ctx.mode == 'OBJECT' and ctx.active_object == merged and set(ctx.selected_objects) == {merged}
    closed(merged.data)
    np.testing.assert_allclose(surface.positions(merged.data), after, atol=1.e-5)
    assert not any(o.get('ObjectID') for o in ctx.scene.objects)
    assert valid_initially, 'Intersection or degenerate triangle at merge'
    assert deviation < .06, ('Shape changed by more than 1% of diameter', deviation)
    assert health.valid_geometry(merged.data), 'Intersection or degenerate triangle after sculpting'
    assert lengths.min() > .01 * typical, 'Near-coincident vertices left on the merged shell'
    report('shape_blank_seams_gui', dict(passed=True, vertices=len(after), min_edge=float(lengths.min()),
                                         median_edge=typical, max_radial_error=deviation,
                                         draw_strokes=4, smooth_strokes=6))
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