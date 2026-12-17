"""Exercise the Walk header, jetpack tuning, locomotion and exit in an isolated GUI profile."""
import os
from pathlib import Path
import sys
import traceback

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, QA


def exercise():
    c = bpy.context
    win = c.window_manager.windows[0]
    walk = module('walk_around')
    toolbar = module('toolbar_surface')
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
    region = next(r for r in area.regions if r.type == 'WINDOW')

    def override():
        return c.temp_override(window=win, area=area, region=region)

    def event(kind, value='PRESS', x=None, y=None):
        win.event_simulate(type=kind, value=value,
                           x=round(region.x+region.width/2 if x is None else x),
                           y=round(region.y+region.height/2 if y is None else y))

    def click(rect):
        x, y, w, h = rect
        for k, v in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            event(k,v,x+w/2,y+h/2)

    def shot(name):
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA/(name+'.png')))

    def key(name):
        event(name)
        event(name, 'RELEASE')

    for _ in range(2):
        key('ESC')
        yield .3
    with override():
        if area.width < win.width*.94:
            bpy.ops.screen.screen_full_area(use_hide_panels=False)
    yield .45
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    rv = region.data
    with override():
        c.scene.nms_main.new_file()
        bpy.ops.mesh.primitive_cube_add(location=(0,0,-.1))
        floor = c.active_object
        floor.scale = (12, 26, .1)
        floor.color = (.27,.42,.58,1.)
        panel = addon.BUILDER.add_part('CUBEFLOOR',build_rigs=False).object
        panel.location = (7,0,.1)
        c.view_layer.update()
        space.shading.type = 'SOLID'
        space.shading.color_type = 'OBJECT'
        space.show_region_ui = False
        strip = module('asset_strip').state_for(c)
        strip['enabled'] = True
        rv.view_location = (0,0,0)
        rv.view_distance = 16.
        rv.view_rotation = Vector((0,1,-.75)).to_track_quat('-Z','Y')
        rv.view_perspective = 'ORTHO'
        rv.update()
    yield .6

    def snapshot():
        return (tuple(round(t,4) for t in (*rv.view_location, *rv.view_rotation, rv.view_distance, space.lens,
                                            space.clip_start)), rv.view_perspective, space.shading.type,
                space.shading.color_type, space.show_gizmo, space.overlay.show_overlays, strip['enabled'],
                space.show_region_ui, space.show_region_toolbar,
                {o.name for o in c.selected_objects}, c.view_layer.objects.active,
                len(bpy.data.objects), len(bpy.data.meshes), c.scene.frame_current,
                len(bpy.data.actions), len(bpy.data.materials), addon.BUILDER.serialise(for_save=True)['Objects'])

    before = snapshot()
    buttons = [entry for kind in ('HEADER','TOOL_HEADER')
               for entry in toolbar._bounds.get((win.as_pointer(),area.as_pointer(),kind),())]
    rect = next(r for n,r in buttons if n.options.get('identifier') == 'bbe.walk_around')
    opacity = next(r for n,r in buttons if n.options.get('identifier') == 'BBE_MT_viewport_opacity')
    assert abs(rect[0]-(opacity[0]+opacity[2])) < 1.
    shot('header')
    click(rect)
    yield 1.
    s = walk._session
    assert s and not s.playing and not s.failed
    event('MOUSEMOVE','NOTHING')
    yield .45
    shot('place')
    print('Picking',s.hit,s.message,s.buttons,flush=True)
    assert s.hit is not None and not s.message
    def press(button, fraction=.5):
        x,y,w,h = s.buttons[button]
        click((region.x+x+w*fraction,region.y+y,0,h))

    press('settings')
    yield .35
    assert s.settings and not s.playing
    shot('settings')
    for option, prop, expected in [('lift','thrust',1.4), ('drive','boost_speed',1.4),
                                    ('burn','fuel_seconds',5.), ('refill','recharge_seconds',5.3)]:
        press(option)
        yield .1
        assert abs(getattr(s.player,prop)-expected) < .11
    press('burn', 0.)
    yield .2
    assert s.player.fuel_seconds == float('inf')
    press('reset')
    yield .2
    assert s.player.fuel_seconds==10.
    press('travel')
    yield .15
    press('settings')
    yield .25
    assert not s.settings
    print('TUNING PASS', s.avatar.textured,flush=True)
    race = s.race
    key('C')
    yield .65
    assert s.race != race
    x,y,w,h = s.buttons['prev']
    click((region.x+x,region.y+y,w,h))
    yield .65
    assert s.race == race
    click((region.x,region.y,region.width,region.height))
    yield .65
    assert s.playing and s.player.grounded
    start = s.player.feet.copy()
    print('Started',start,s.world.count,s.fps,flush=True)
    event('D')
    yield .48
    assert s.forward.x>.98 and abs(s.yaw-s.start_yaw)<.01
    event('D','RELEASE')
    event('S')
    yield .55
    assert s.forward.y<-.96
    event('S','RELEASE')
    key('J')
    yield .25
    assert s.paused and s.settings
    press('strafe')
    yield .2
    press('settings')
    yield .2
    press('pause')
    yield .2
    event('A')
    yield .4
    assert s.forward.y>.98 and s.player.velocity.x < -3.
    event('A','RELEASE')
    event('S')
    yield .38
    assert s.forward.y>.98 and -2.25 < s.player.velocity.y < -2.
    event('S','RELEASE')
    key('J')
    yield .3
    press('travel')
    yield .15
    key('J')
    yield .25
    assert not s.settings and not s.paused
    key('R')
    event('W')
    yield .55
    shot('walk')
    assert (s.player.feet-start).length > .2
    heading = s.forward.copy()
    event('MIDDLEMOUSE')
    event('MOUSEMOVE','NOTHING', region.width*.72,region.height*.5)
    yield .2
    assert abs(s.orbit) > .05 and s.forward.dot(heading) > .999
    event('MIDDLEMOUSE', 'RELEASE')
    previous = s.player.speed
    event('LEFT_SHIFT')
    yield .55
    assert s.player.speed > previous and abs(s.orbit) < .02
    event('LEFT_SHIFT','RELEASE')
    event('W','RELEASE')
    key('SPACE')
    yield .22
    assert not s.player.grounded and not s.player.jetpack
    yield .8
    assert s.player.grounded
    event('SPACE')
    yield .53
    shot('boost')
    assert not s.player.grounded and s.player.jetpack and s.player.fuel < 1
    event('SPACE','RELEASE')
    key('V')
    yield .3
    assert not s.third and not s.player.camera_distance
    event('MOUSEMOVE','NOTHING',region.width*.53,region.height*.45)
    yield .25
    assert abs(s.yaw-s.start_yaw) > .01
    print('Flight',s.player.feet,s.fps,s.yaw,flush=True)
    key('R')
    key('TAB')
    yield .25
    assert s.paused and (s.player.feet-start).length < .001
    shot('paused')
    key('TAB')
    yield .15
    key('P')
    yield .45
    assert not s.playing and not s.paused
    click((region.x,region.y,region.width,region.height))
    yield .35
    assert s.playing
    key('ESC')
    yield .5
    assert walk._session is None and not s.failed
    after = snapshot()
    assert before == after, [(i,str(a)[:130],str(b)[:130]) for i,(a,b) in enumerate(zip(before,after)) if a!=b]
    with override():
        assert bpy.ops.bbe.walk_around('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .3
    click((region.x,region.y,region.width,region.height))
    yield .35
    assert walk._session.playing
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'exit.blend'),copy=True)
    yield .45
    assert walk._session is None and before == snapshot()
    # A scripted save releases resources immediately. Blender removes its
    # modal handler on the next event, before users can invoke the menu again.
    event('MOUSEMOVE','NOTHING')
    yield .3
    assert not any(op and op.bl_idname == 'BBE_OT_walk_around' for op in win.modal_operators)
    # A sliced roof can be used for picking, but the full hull must return
    # while walking and the slice must be restored on exit.
    cutaway = module('viewport_cutaway')
    cut = c.scene.bbe_cutaway
    cut.shown = cut.fitted = cut.slicing = cut.hull_fitted = True
    cut.bounds = (-15.,15.,-30.,30.,-2.,4.)
    cut.handles = (0.,1.,0.,1.,0.,.6)
    cutaway.queue_sync()
    yield .4
    assert rv.use_clip_planes
    with override():
        assert bpy.ops.bbe.walk_around('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .3
    click((region.x,region.y,region.width,region.height))
    yield .35
    assert walk._session.playing and not rv.use_clip_planes
    key('ESC')
    yield .4
    assert walk._session is None and rv.use_clip_planes
    cut.shown = False
    yield .45
    # Eevee requires a depth pass to composite the third-person character.
    space.shading.type = 'MATERIAL'
    space.overlay.show_overlays = False
    yield .6
    before = snapshot()
    with override():
        assert bpy.ops.bbe.walk_around('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .5
    s = walk._session
    assert not s.fast and space.overlay.show_overlays
    assert s.grid is not None
    assert ('hangar' in s.buttons) == hasattr(bpy.types, 'BBE_OT_hangar')
    click((region.x,region.y,region.width,region.height))
    yield .5
    assert s.playing and not s.fast and space.shading.type == 'MATERIAL' and space.overlay.show_overlays
    # Leave the narrow side of the real platform, land and boost from the virtual grid.
    s.player.place(Vector((11.8, 0., 0.)))
    s.body_yaw = s.yaw = 1.5707963
    event('W')
    yield .85
    event('W','RELEASE')
    for _ in range(30):
        yield .1
        if s.player.grounded and abs(s.player.feet.z-s.world.ground)<.002:
            break
    print('Material Preview grid', s.player.feet, s.world.ground, s.fps, flush=True)
    assert s.player.grounded and s.player.feet.x > 13 and abs(s.player.feet.z-s.world.ground)<.002, s.player.feet
    shot('walk-material-ground')
    event('SPACE')
    for _ in range(24):
        yield .1
        if s.player.jetpack and s.player.feet.z > s.world.ground + 1:
            break
    assert s.player.jetpack and s.player.feet.z > s.world.ground + 1 and space.shading.type == 'MATERIAL'
    event('SPACE','RELEASE')
    shot('walk-material-air')
    key('ESC')
    yield .5
    assert walk._session is None and not s.failed and before == snapshot()
    print('PASS Walk header, pick, character, travel, strafe, sprint, jump, jetpack tuning, first person, pause, exit, save, export, cutaway and Material Preview',flush=True)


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


bpy.app.timers.register(step, first_interval=1.1)
