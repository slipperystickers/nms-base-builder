"""Click Bend Existing Parts in the graphical menu with a generated square."""
import bpy, os, sys, traceback
from pathlib import Path
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, addon, QA

ctx=bpy.context
menu,studio,shapes,ui,bend=map(module,('menu_surface','shape_studio','shapes','shape_bend_ui','shape_bend'))

def exercise():
    win=ctx.window
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    key=area.as_pointer()
    region=next(r for r in area.regions if r.type=='WINDOW')
    def override():
        return ctx.temp_override(window=win,area=area,region=region)
    def click(x,y):
        for typ,value in [('MOUSEMOVE','NOTHING'),('LEFTMOUSE','PRESS'),('LEFTMOUSE','RELEASE')]:
            win.event_simulate(type=typ,value=value,x=round(region.x+x),y=round(region.y+y))
            yield .14
        yield .25
    def start():
        with override():
            assert bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='SHAPES')=={'RUNNING_MODAL'}
        yield .4
        panel=menu._sessions[key]
        node,geom=next((n,g) for n,g in panel.leaves if n.options.get('identifier')=='bbe.bend_existing_parts')
        x,y,w,h=panel.rect(geom)
        assert panel.visible((x,y,w,h)) and node.can_click
        yield from click(x+w/2,y+h/2)
        assert key not in menu._sessions
    def cancel():
        for value in ('PRESS','RELEASE'):
            win.event_simulate(type='ESC',value=value,x=350,y=330)
            yield .2
        assert key not in ui._pickers
    ctx.preferences.view.show_splash=False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_wasd_enabled=True
    prefs.bbe_menu_guide_seen=True
    prefs.bbe_menu_guide_version=99
    yield from cancel()
    with override():
        ctx.scene.nms_main.new_file()
        s=ctx.scene.bbe_shape
        s.dimension='D2'
        s.outline='RECTANGLE'
        s.width=s.depth=10
        s.fit=s.filled_2d=s.fill_gaps=True
        root=shapes.build(ctx,new=True)
        region=next(r for r in area.regions if r.type=='WINDOW')
        parts=shapes.shape_parts(root)
        ctx.view_layer.update()
        print('Square',len(parts),parts[0].get('ObjectID'),parts[0].dimensions,len(ctx.selected_objects),flush=True)
        rv=area.spaces.active.region_3d
        rv.view_rotation=Vector((0,0,1)).to_track_quat('Z','Y')
        rv.view_perspective='ORTHO'
        rv.view_location=root.matrix_world.translation
        rv.view_distance=15
        area.tag_redraw()
    yield .5
    def capture(name):
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA/(name+'.png')))
    def project(point):
        return location_3d_to_region_2d(region,rv,point)
    def button(label):
        with override():
            x,y,w,h=ui._pickers[key].card_layout(ctx)[1][label]
        yield from click(x+w/2,y+h/2)
    def select(objects):
        with override():
            shapes.choose(ctx,objects)
            ctx.view_layer.update()
        yield .3
    assert len(parts)>1
    poses={p.name:p.matrix_world.copy() for p in parts}
    def unchanged():
        for obj in parts:
            assert max(abs(a-b) for r,s in zip(obj.matrix_world,poses[obj.name]) for a,b in zip(r,s))<1e-4
    original_name=root.name
    center=project(root.matrix_world @ Vector((.3,.3,0)))
    yield from select([])
    yield from start()
    picker=ui._pickers[key]
    with override():
        assert picker.mode=='SELECT' and picker.card_layout(ctx)[2]
    def check_navigation():
        nav=module('wasd_navigation')
        x,y=round(region.x+center.x),round(region.y+center.y)
        win.event_simulate(type='RIGHTMOUSE',value='PRESS',x=x,y=y)
        yield .18
        assert nav._active and nav._active._owner==picker
        win.event_simulate(type='RIGHTMOUSE',value='RELEASE',x=x,y=y)
        yield .18
        assert not nav._active and ui._pickers[key]==picker
        unchanged()
    yield from check_navigation()
    capture('bend-selection')
    yield from click(*center)
    assert any(o in ctx.selected_objects for o in parts),ctx.selected_objects
    yield from button('USE')
    assert picker.mode=='FACE',picker.notice
    assert set(picker.targets)==set(parts)
    yield from check_navigation()
    yield from cancel()
    print('PASS empty selection, choose a generated piece, Use Selection, cancel',flush=True)
    yield from select(parts[:2])
    yield from start()
    assert ui._pickers[key].mode=='SELECT' and 'whole' in ui._pickers[key].notice
    prefs.bbe_wasd_enabled=False
    for value in ('PRESS','RELEASE'):
        win.event_simulate(type='RIGHTMOUSE',value=value,x=350,y=330)
        yield .2
    assert key not in ui._pickers and not module('wasd_navigation')._active
    prefs.bbe_wasd_enabled=True
    print('PASS navigation in selection and face picker, RMB cancel when disabled',flush=True)
    for objects in (parts,[root]):
        yield from select(objects)
        with override():
            bpy.ops.ed.undo_push(message='Square selected')
        yield from start()
        picker=ui._pickers[key]
        assert picker.mode=='FACE' and picker.has_shape,picker.notice
        assert set(picker.targets)==set(parts)
        capture('bend-square-face')
        if objects==parts:
            yield from cancel()
            unchanged()
            assert all(o.parent==root for o in parts)
    yield from click(*center)
    with override():
        rig=bend.selected_rig(ctx)
        assert rig,ui._pickers[key].notice if key in ui._pickers else 'No rig'
        assert set(bend.members(rig))==set(parts)
        assert all(shapes.INDEX not in p for p in parts)
        unchanged()
        grid=bend.grid(rig)
        assert len(grid)==25
        for j in range(5):
            for i in range(5):
                expected=grid[0]+(grid[4]-grid[0])*(i/4)+(grid[20]-grid[0])*(j/4)
                assert (grid[j*5+i]-expected).length<.001
        assert min((grid[i]-grid[0]).length for i in (4,20))>9.8
    capture('bend-square-grid')
    print('PASS square from menu, all poses preserved, 25 controls',flush=True)
    with override():
        bend.set_point(ctx,rig,12,grid[12]+Vector((0,0,.6)))
        ctx.view_layer.update()
        assert max((p.matrix_world.translation-poses[p.name].translation).length for p in parts)>.25
        print('PASS lifting grid center moves original game parts',flush=True)
        assert rig[bend.FILL]
        rv.view_distance=22
        bend.set_point(ctx,rig,24,grid[24]+(grid[24]-grid[20])*.30)
        fitted=[p.scale.x for p in parts]
        assert max(fitted[i]/poses[p.name].to_scale().x for i,p in enumerate(parts))>1.15
    yield .4
    capture('bend-fill-on')
    for enabled in (False, True):
        with override():
            x,y,w,h,s=ui.panel(ctx,ui.panel_height(ui.editor(ctx,rig)))
        yield from click(x+w-30*s,y+h-159*s)
        assert bool(rig[bend.FILL])==enabled
        for i,p in enumerate(parts):
            expected=fitted[i] if enabled else poses[p.name].to_scale().x
            assert abs(p.scale.x-expected)<1.e-4
        if not enabled:
            capture('bend-fill-off')
    print('PASS Fill gaps switch resizes and restores the same panels',flush=True)
    with override():
        for _ in range(3):
            bpy.ops.ed.undo()
    yield .6
    root=ctx.scene.objects.get(original_name)
    assert root and root.get(shapes.ROOT)
    parts=shapes.shape_parts(root)
    assert len(parts)==len(poses)
    unchanged()
    assert not any(o.get(bend.RIG) for o in ctx.scene.objects)
    print('PASS Undo restores original editable square',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:return next(steps,None)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
bpy.app.timers.register(tick,first_interval=2)