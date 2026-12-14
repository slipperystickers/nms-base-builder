"""Verify the Deform plane controls and the curve visibility header button."""
import bpy, os, sys, traceback
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module

def exercise():
    ctx = bpy.context
    ctx.preferences.view.show_splash = False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen=True
    prefs.bbe_menu_guide_version=99
    for key in ('ESC','LEFTMOUSE','LEFTMOUSE','ESC'):
        for value in ('PRESS','RELEASE'):
            ctx.window.event_simulate(type=key,value=value,x=220,y=275)
            yield .2
    from test_support import QA
    area=next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    studio,shapes=map(module,('shape_studio','shapes'))
    with ctx.temp_override(area=area, region=region):
        ctx.scene.nms_main.new_file()
        root=shapes.build(ctx,new=True)
        s=root.bbe_shape
        s.studio_tab='DEFORM'
        bpy.ops.bbe.shape_action(action='PLANES')
        bpy.ops.bbe.shape_action(action='PICK_PINCH')
        bpy.ops.bbe.shape_action(action='PLANE_Y')
        area.tag_redraw()
    yield .6
    with ctx.temp_override(area=area,region=region):
        assert studio.valid_root(ctx)
        bpy.ops.screen.screenshot(filepath=str(QA/'planes.png'))
        bpy.ops.bbe.shape_action(action='ADD_BEND')
        bpy.ops.bbe.shape_action(action='PLANES')
        area.tag_redraw()
    yield .6
    with ctx.temp_override(area=area,region=region):
        bpy.ops.screen.screenshot(filepath=str(QA/'planes2.png'))
        toolbar=module('toolbar_surface')
        key=(ctx.window.as_pointer(),area.as_pointer(),'HEADER')
        buttons=toolbar._bounds[key]
        assert [b.options['identifier'] for b,r in buttons]==['bbe.connector_visibility','bbe.curve_visibility'],buttons
        x,y,w,h=buttons[1][1]
    for code,value in [('MOUSEMOVE','NOTHING'),('LEFTMOUSE','PRESS'),('LEFTMOUSE','RELEASE')]:
        ctx.window.event_simulate(type=code,value=value,x=int(x+w/2),y=int(y+h/2))
        yield .25
    assert ctx.scene.get('bbe_guides_hidden')
    print('PASS click Hide curves header button',flush=True)
    print('PASS deform viewport',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:return next(steps,None)
    except BaseException:
        traceback.print_exc();sys.stderr.flush();os._exit(1)
bpy.app.timers.register(tick,first_interval=2)

