"""Exercise viewport picking and a multi-event native move of an entire row."""
import bpy, os, sys, traceback
from pathlib import Path
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d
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
    studio, curves, parts, builder = [module(name) for name in ('curve_studio','curve_tools','utils.curve','builder_v2')]
    area = next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
    region = next(r for r in area.regions if r.type=='WINDOW')
    rv = area.spaces.active.region_3d
    ctx.scene.nms_main.new_file()
    seed=builder.add_part('W_FLOOR',high_res=False).object
    guide=curves.new_curve(ctx,'ARC')
    studio.choose(ctx,[guide,seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(10)
    bpy.data.objects.remove(seed,do_unlink=True)
    row=parts.get_all_curve_children(guide)
    ctx.view_layer.update()
    rv.view_location=guide.matrix_world.translation
    rv.view_distance=18
    yield .3
    # Pick a point on the actual floor mesh away from the centerline.
    with ctx.temp_override(area=area, region=region):
        bpy.ops.object.select_all(action='DESELECT')
        picked = None
        for part in row:
            for poly in part.data.polygons:
                point=location_3d_to_region_2d(region,rv,part.matrix_world @ poly.center)
                if point is None:continue
                bpy.ops.view3d.select(location=(int(point.x),int(point.y)))
                if ctx.active_object in row and ctx.active_object.select_get():
                    picked=ctx.active_object
                    break
            if picked:break
        assert picked and set(ctx.selected_objects)=={picked}
        studio.select_children(ctx,guide)
    ctx.scene.transform_orientation_slots[0].type='GLOBAL'
    yield .3
    win=ctx.window
    mx,my=region.x+region.width//2,region.y+region.height//2
    def key(code):
        for value in ('PRESS','RELEASE'):
            win.event_simulate(type=code,value=value,x=mx,y=my)
    initial=[o.matrix_world.translation.copy() for o in [guide,*row]]
    def check(expect_motion):
        delta = guide.matrix_world.translation-initial[0]
        assert (delta.length > .02) == expect_motion, (delta, row[0].matrix_world.translation-initial[1])
        for o,p in zip(row,initial[1:]):
            assert (o.matrix_world.translation-p-delta).length < .001, (o.name,delta,o.matrix_world.translation-p)
        assert set(ctx.selected_objects) == set(row)
        return delta.length
    for end in ('ESC','RET'):
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=mx,y=my)
        yield .3
        key('G')
        yield .4
        assert any(op.bl_idname=='TRANSFORM_OT_translate' for op in win.modal_operators)
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=mx+55,y=my+25)
        yield .4
        first = check(True)
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=mx+140,y=my+70)
        yield .4
        assert check(True)>first
        for value in ('PRESS','RELEASE'):
            win.event_simulate(type=end,value=value,x=mx+140,y=my+70)
        yield .4
        check(end=='RET')
    print('PASS viewport pick, selected row, live G drag, cancel and confirm',flush=True)
    # Move a single copy along a curved guide without calling the follow timer manually.
    part=row[3]
    studio.choose(ctx,[part])
    path=next(c for c in part.constraints if c.type=='FOLLOW_PATH')
    start=path.offset_factor
    yield .25
    for end in ('ESC','RET'):
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=mx,y=my)
        yield .25
        key('G')
        yield .25
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=mx+72,y=my+12)
        yield .35
        world=part.matrix_world.copy()
        assert abs(path.offset_factor-start)<.0001
        for value in ('PRESS','RELEASE'):
            win.event_simulate(type=end,value=value,x=mx+72,y=my+12)
        yield .5
        if end=='ESC':
            assert 'bbe_path_station' not in part
        else:
            assert abs(path.offset_factor-start)>.001,(path.offset_factor,start,part.location)
            assert abs(part['bbe_path_station']-path.offset_factor)<.0001
            assert (world.translation-part.matrix_world.translation).length<.001
            assert world.to_quaternion().rotation_difference(part.matrix_world.to_quaternion()).angle<.002
            assert len(parts.get_all_curve_children(guide))==len(row)
    print('PASS single follower grab, cancel and reanchor on arc',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:return next(steps,None)
    except BaseException:
        traceback.print_exc();sys.stderr.flush();os._exit(1)
bpy.app.timers.register(tick,first_interval=2)

