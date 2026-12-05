"""A real brush release remeshes safely and remains one native Undo step."""
import os,sys,traceback
from pathlib import Path
import bpy,numpy as np
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d
bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,addon,report
s=module('shape_surface');h=module('shape_surface_health');shapes=module('shapes')

def exercise():
    ctx=bpy.context;win=ctx.window
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    ctx.preferences.view.show_splash=False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen=True;prefs.bbe_menu_guide_version=99
    def event(kind,value='NOTHING',ctrl=False,xy=None):
        x,y=xy or (region.width//2,region.height//2)
        win.event_simulate(type=kind,value=value,ctrl=ctrl,x=region.x+x,y=region.y+y)
    event('ESC','PRESS');event('ESC','RELEASE');yield .4
    with ctx.temp_override(area=area,region=region):
        ctx.scene.nms_main.new_file();root=shapes.build(ctx,new=True);s.begin(ctx,root)
        name=root.name
        view=area.spaces.active.region_3d
        view.view_location=root.matrix_world.translation
        view.view_rotation=Vector((0,-1,0)).to_track_quat('Z','Y')
        view.view_perspective='ORTHO';view.view_distance=26
        area.spaces.active.show_region_ui=False;area.tag_redraw()
        bpy.ops.ed.undo_push(message='Before sculpt stroke')
    yield .5
    region=next(r for r in area.regions if r.type=='WINDOW')
    with ctx.temp_override(area=area,region=region):
        center=location_3d_to_region_2d(region,view,root.matrix_world.translation)
    start=(int(center.x+80),int(center.y));end=(start[0]+55,start[1]+35)
    before=s.positions(s.control(root).data)
    event('MOUSEMOVE',xy=start);yield .15
    event('LEFTMOUSE','PRESS',xy=start);yield .15
    event('MOUSEMOVE',xy=end);yield .15
    event('LEFTMOUSE','RELEASE',xy=end);yield 1.
    after=s.positions(s.control(root).data)
    assert len(after)!=len(before),'Brush release did not redistribute surface vertices'
    assert h.valid_geometry(s.control(root).data)
    event('Z','PRESS',ctrl=True,xy=end);event('Z','RELEASE',ctrl=True,xy=end);yield 1.8
    root=bpy.data.objects[name]
    np.testing.assert_array_equal(s.positions(s.control(root).data),before)
    # Blender's native redo key is Ctrl-Shift-Z; direct operator uses the same history.
    with ctx.temp_override(area=area,region=region):bpy.ops.ed.redo()
    yield 1.8
    root=bpy.data.objects[name]
    np.testing.assert_array_equal(s.positions(s.control(root).data),after)
    assert h.valid_geometry(s.control(root).data)
    report('shape_surface_integrity_ui',dict(before=len(before),after=len(after),release=True,undo=True,redo=True))
    bpy.ops.wm.quit_blender()

steps=exercise()
def advance():
    try:return next(steps,None)
    except Exception:traceback.print_exc();sys.stderr.flush();os._exit(1)
bpy.app.timers.register(advance,first_interval=1.5)
