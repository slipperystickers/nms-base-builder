"""Exercise actual viewport clipboard shortcuts on a live row and after Builder Ungroup."""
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
    point = dict(x=region.x + region.width // 2, y=region.y + region.height // 2)
    def key(code, ctrl=False):
        for value in ('PRESS', 'RELEASE'):
            win.event_simulate(type=code, value=value, ctrl=ctrl, **point)
    ctx.preferences.view.show_splash = False
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    for code in ('ESC', 'LEFTMOUSE', 'LEFTMOUSE', 'ESC'):
        key(code)
        yield .2
    studio, curves, parts, builder = [module(name) for name in
                                      ('curve_studio','curve_tools','utils.curve','builder_v2')]
    ctx.scene.nms_main.new_file()
    guide = curves.new_curve(ctx, 'ARC')
    guide.location = (4, 5, -2)
    seed = builder.add_part('W_FLOOR', high_res=False).object
    studio.choose(ctx, [guide, seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(10)
    bpy.data.objects.remove(seed, do_unlink=True)
    ctx.view_layer.update()
    row = parts.get_all_curve_children(guide)
    poses = {o: o.matrix_world.copy() for o in row}
    def same(a, b):
        return max(abs(x-y) for ra,rb in zip(a,b) for x,y in zip(ra,rb)) < .0003
    for selection in ([row[4]], [row[1], row[6]], [row[5]]):
        studio.choose(ctx, selection)
        yield .2
        before = set(ctx.scene.objects)
        key('C', True)
        yield .3
        key('V', True)
        yield .5
        added = set(ctx.scene.objects) - before
        assert len(added) == len(selection), [obj.name for obj in added]
        assert all(obj.get('ObjectID') == 'W_FLOOR' and obj.parent is None for obj in added)
        assert all(any(same(obj.matrix_world, poses[original]) for obj in added) for original in selection)
        assert all(same(obj.matrix_world, matrix) for obj, matrix in poses.items())
        if len(selection) == 2:
            studio.choose(ctx, row)
            with ctx.temp_override(window=win, area=area, region=region):
                assert bpy.ops.object.nms_ungroup_objects() == {'FINISHED'}
            assert set(ctx.selected_objects) == set(row)
            assert all(obj.parent is None and not parts.follows_guide(obj, guide) for obj in row)
    print('PASS Ctrl+C/V one panel, subset, Builder Ungroup and single-panel paste again', flush=True)
    bpy.ops.wm.quit_blender()


steps = exercise()
def advance():
    try:
        return next(steps, None)
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)

bpy.app.timers.register(advance, first_interval=1.5)
