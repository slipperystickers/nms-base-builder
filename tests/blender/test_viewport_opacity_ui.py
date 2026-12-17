"""Real header interactions on a blank, a part and an image in Blender 5.1."""
import os
from pathlib import Path
import sys
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, addon, module


def exercise():
    ctx = bpy.context
    win = ctx.window_manager.windows[0]
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a:a.width)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    key = win.as_pointer(), area.as_pointer(), 'HEADER'
    toolbar = module('toolbar_surface')
    menus = module('menu_surface')
    opacity = module('viewport_opacity')

    def event(kind, value, x, y):
        win.event_simulate(type=kind, value=value, x=round(x), y=round(y))

    def click(x, y):
        event('MOUSEMOVE', 'NOTHING', x, y)
        event('LEFTMOUSE', 'PRESS', x, y)
        event('LEFTMOUSE', 'RELEASE', x, y)

    def header():
        return next(r for n,r in toolbar._bounds[key] if n.options.get('identifier') == opacity.MENU)

    def action(name, target=None):
        menu = menus._sessions[area.as_pointer()]
        for node, geom in menu.leaves:
            if node.options.get('identifier') != 'bbe.opacity_action':
                continue
            props = node.options['props']
            if props.action == name and (target is None or props.name_key == target.name):
                x, y, w, h = menu.rect(geom)
                click(region.x+x+w/2, region.y+y+h/2)
                return
        raise AssertionError(name)

    for _ in range(2):
        event('ESC','PRESS',400,300)
        event('ESC','RELEASE',400,300)
        yield .3
    with ctx.temp_override(window=win, area=area, region=region):
        if area.width < win.width * .9:
            bpy.ops.screen.screen_full_area(use_hide_panels=False)
    yield .55
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a:a.width)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    key = win.as_pointer(), area.as_pointer(), 'HEADER'
    with ctx.temp_override(window=win, area=area, region=region):
        ctx.scene.nms_main.new_file()
        space.shading.type = 'SOLID'
        space.show_region_ui = False
        module('asset_strip').state_for(ctx)['enabled'] = False
        panel = addon.BUILDER.add_part('CUBEFLOOR', build_rigs=False).object
        # Detailed proxies already manage Material/Object colour when parts load.
        space.shading.color_type = 'RANDOM'
        panel.bbe_view_opacity = 0
        ref = bpy.data.objects.new('Reference', None)
        ctx.collection.objects.link(ref)
        ref.empty_display_type = 'IMAGE'
        ref.data = bpy.data.images.new('Guide', 32, 24)
        ref.bbe_view_opacity = 25
        blank = module('shape_blanks').create(ctx,'OBLATE')
    yield .8
    print('Header', area.width, ctx.preferences.system.ui_scale, [rect for n,rect in toolbar._bounds[key]],flush=True)
    x, y, width, h = header()
    scale = ctx.preferences.system.ui_scale
    left, track = toolbar.opacity_track(header(),scale)
    if track > 0:
        event('LEFTMOUSE', 'PRESS', left+track, y+h/2)
        event('MOUSEMOVE', 'NOTHING', left+track*.4, y+h/2)
        event('LEFTMOUSE', 'RELEASE', left+track*.4, y+h/2)
        yield .5
        assert abs(blank.bbe_view_opacity-40)<=1
        event('LEFTMOUSE', 'PRESS', left+track*.8, y+h/2)
        event('ESC', 'PRESS', left+track*.8, y+h/2)
        event('LEFTMOUSE', 'RELEASE', left+track*.8, y+h/2)
        yield .4
        assert abs(blank.bbe_view_opacity-40)<=1
    else:
        blank.bbe_view_opacity = 40
    click(x+width-9*scale, y+h/2)
    yield .5
    assert space.shading.type == 'SOLID' and space.shading.color_type == 'OBJECT'
    assert len(opacity.changed(ctx.scene)) == 3
    with ctx.temp_override(window=win, area=area, region=region):
        bpy.ops.screen.screenshot(filepath=str(QA/'opacity-menu.png'))
    action('SELECT', panel)
    yield .5
    assert ctx.active_object == panel
    action('RESET', ref)
    yield .5
    assert ref.bbe_view_opacity == 100 and panel.bbe_view_opacity == 0
    action('ALL')
    yield .5
    assert not opacity.changed(ctx.scene)
    assert space.shading.color_type == 'RANDOM'
    print('PASS: opacity menu, select at zero, one and all resets. Slider width',track,flush=True)


steps = exercise()
def step():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)

bpy.app.timers.register(step, first_interval=1)