"""Exercise native Move/Rotate/Scale axis drags on a selected BBE curve row."""
import os
import sys
import traceback
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module


def exercise():
    ctx = bpy.context
    win = ctx.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    overlay = area.spaces.active.overlay
    mx, my = region.x + region.width//2, region.y + region.height//2

    def key(code):
        for value in ('PRESS', 'RELEASE'):
            win.event_simulate(type=code, value=value, x=mx, y=my)

    ctx.preferences.view.show_splash = False
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    for code in ('ESC','LEFTMOUSE','LEFTMOUSE','ESC'):
        key(code)
        yield .2
    studio = module('curve_studio')
    ctx.scene.nms_main.new_file()
    with ctx.temp_override(area=area, region=region):
        seed = module('builder_v2').add_part('W_FLOOR', high_res=False).object
        guide = module('curve_tools').new_curve(ctx, 'ARC')
        studio.choose(ctx, [guide,seed])
        ctx.scene.nms_build_tool.duplicate_along_curve(10)
        bpy.data.objects.remove(seed,do_unlink=True)
        studio.select_children(ctx,guide)
    assert studio.transform_settings(ctx.scene) == ('LOCAL', 'INDIVIDUAL_ORIGINS')
    for code, ending, overlays_on in [('G','ESC',True),('R','RET',True),('S','ESC',False)]:
        overlay.show_overlays = overlays_on
        key(code)
        yield .2
        key('Y')
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=mx+45,y=my+30)
        yield .3
        ops = [op for op in win.modal_operators if op and op.bl_idname.startswith('TRANSFORM_OT_')]
        assert ops, code
        assert not overlay.show_overlays and area.spaces.active.show_gizmo, code
        key(ending)
        yield .3
        assert overlay.show_overlays == overlays_on, (code, ending)
    print('PASS Move, Rotate and Scale with local Y, gizmos enabled, confirm/cancel and existing overlay state',flush=True)
    bpy.ops.wm.quit_blender()


steps = exercise()
def advance():
    try:
        return next(steps,None)
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)

bpy.app.timers.register(advance,first_interval=1.5)
