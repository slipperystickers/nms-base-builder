"""Real viewport events must redraw the brush while staying on one gizmo."""
import json, os, sys, traceback
from pathlib import Path
import bpy
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d

bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, addon, QA, report
shapes=module('shapes');sculpt=module('shape_sculpt');surface=module('shape_surface')
draws=[]
picks=[]
original_pick=sculpt.pick
def observe_pick(context,root,xy):
    hit=original_pick(context,root,xy)
    picks.append(dict(xy=tuple(xy),hit=hit is not None))
    return hit
sculpt.pick=observe_pick
original_outline=sculpt.outline
def observe_outline(context,root,hit):
    xy=location_3d_to_region_2d(context.region,context.region_data,hit[1])
    if xy is not None:draws.append(tuple(xy))
    original_outline(context,root,hit)
sculpt.outline=observe_outline

def exercise():
    ctx=bpy.context;win=ctx.window
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    ctx.preferences.view.show_splash=False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen=True;prefs.bbe_menu_guide_version=99
    for value in ('PRESS','RELEASE'):
        win.event_simulate(type='ESC',value=value,x=region.x+region.width//2,y=region.y+region.height//2)
    yield .4
    with ctx.temp_override(area=area,region=region):
        ctx.scene.nms_main.new_file()
        root=shapes.build(ctx,new=True)
        surface.begin(ctx,root)
        view=area.spaces.active.region_3d
        view.view_location=root.matrix_world.translation
        view.view_rotation=Vector((0,-1,0)).to_track_quat('Z','Y')
        view.view_perspective='ORTHO';view.view_distance=26
        area.spaces.active.show_region_ui=False
        area.tag_redraw()
    yield .5
    region=next(r for r in area.regions if r.type=='WINDOW')
    with ctx.temp_override(area=area,region=region):
        center=location_3d_to_region_2d(region,view,root.matrix_world.translation)
        edge=location_3d_to_region_2d(region,view,root.matrix_world@Vector((6,0,0)))
    radius=(edge-center).length
    samples=[(int(center.x+radius*x),int(center.y+radius*y)) for x,y in
             ((-.45,0),(-.2,.2),(.1,.3),(.4,.1),(.2,-.3),(-.35,-.2))]
    geometry=surface.positions(surface.control(root).data).tobytes()
    outcomes=[]
    for xy in samples:
        draws.clear();picks.clear()
        win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=region.x+xy[0],y=region.y+xy[1])
        yield .25
        outcomes.append(dict(mouse=xy,draws=draws.copy(),picks=picks.copy(),follows=bool(draws and (Vector(draws[-1])-Vector(xy)).length<1.5)))
    # Moving off the sphere should clear the previous marker as well.
    draws.clear()
    win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=region.x+region.width-12,y=region.y+region.height//3)
    yield .25
    data=dict(samples=outcomes,off_surface_clears=not draws)
    report('shape_sculpt_hover_ui',data)
    assert all(item['follows'] for item in outcomes),outcomes
    assert not draws,'Stale marker remains off the surface'
    # Mouse-only hovering cannot edit geometry.
    assert surface.positions(surface.control(root).data).tobytes()==geometry
    assert root.get(surface.DRAFT) and not root.get('bbe_sculpt_pending')
    bpy.ops.wm.quit_blender()

steps=exercise()
def advance():
    try:return next(steps,None)
    except Exception:
        traceback.print_exc();sys.stderr.flush();os._exit(1)
bpy.app.timers.register(advance,first_interval=1.5)
