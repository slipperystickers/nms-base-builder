"""Click Bend Existing Parts in the graphical menu with a generated sphere."""
import numpy as np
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
        s.dimension='D3'
        s.shell='SPHERE'
        s.width=s.depth=s.height=16
        s.fit=s.fill_gaps=True
        root=shapes.build(ctx,new=True)
        ctx.view_layer.update()
        region=next(r for r in area.regions if r.type=='WINDOW')
        parts=shapes.shape_parts(root)
        rv=area.spaces.active.region_3d
        rv.view_rotation=Vector((.2,-1,.16)).to_track_quat('Z','Y')
        rv.view_perspective='ORTHO'
        rv.view_location=root.matrix_world.translation+Vector((-3,0,0))
        rv.view_distance=23
        area.tag_redraw()
        shapes.choose(ctx,[root])
    yield .5
    def capture(name):
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA/(name+'.png')))
    def button(label):
        with override():
            x,y,w,h=ui._pickers[key].card_layout(ctx)[1][label]
        yield from click(x+w/2,y+h/2)
    def drag(point, navigate=False):
        for typ,val,dx,dy in [('MOUSEMOVE','NOTHING',0,0),('LEFTMOUSE','PRESS',0,0),
                              ('MOUSEMOVE','NOTHING',11,15),('MOUSEMOVE','NOTHING',44,55),
                              ('LEFTMOUSE','RELEASE',44,55)]:
            x,y=round(region.x+point[0]+dx),round(region.y+point[1]+dy)
            if navigate and val=='RELEASE':
                # Starting navigation before lifting LMB can swallow its release.
                # Keep this stroke in local undo, with no extra dab after moving.
                nav=module('wasd_navigation')
                assert live.drag
                points=live.state.points.copy()
                history=len(live.history)
                win.event_simulate(type='RIGHTMOUSE',value='PRESS',x=x,y=y)
                yield .18
                assert nav._active and not live.drag and len(live.history)==history+1
                win.event_simulate(type='LEFTMOUSE',value='RELEASE',x=x,y=y)
                win.event_simulate(type='RIGHTMOUSE',value='RELEASE',x=x,y=y)
                yield .18
                win.event_simulate(type='MOUSEMOVE',value='NOTHING',x=x+32,y=y+16)
                yield .18
                assert nav._active is None and np.array_equal(live.state.points,points)
                assert key in ui._pickers and len(live.history)==history+1
                return
            win.event_simulate(type=typ,value=val,x=x,y=y)
            yield .19
    yield from start()
    picker=ui._pickers[key]
    assert picker.mode=='SHELL',(picker.mode,picker.notice)
    capture('surface-pick')
    yield from button('WHOLE')
    live=picker.live
    assert live,picker.notice
    assert not ctx.selected_objects
    with override():
        screen,front=live.project(ctx)
    ids=live.ids[front[live.ids]]
    target=max(ids,key=lambda i:screen[i][0]-abs(screen[i][1]-region.height/2))
    capture('surface-grid')
    yield from drag(screen[target],navigate=True)
    assert live.state.changed().any()
    yield from button('UNDO')
    assert not live.state.changed().any()
    print('PASS navigation mid-drag preserves one undoable stroke',flush=True)
    yield from drag(screen[target])
    assert live.state.changed().any(),picker.notice
    assert live.state.count>len(parts)
    def preview_count():
        return sum(not o.hide_viewport for o in live.state.preview.pool)
    assert preview_count()==live.state.count-len(parts)
    assert all('ObjectID' not in o for o in live.state.preview.pool)
    assert all(o in live.state.lookup for o in live.state.preview.pool)
    yield from button('UNDO')
    assert not live.state.changed().any() and not preview_count()
    yield from button('REDO')
    assert live.state.changed().any()
    yield from button('MORE')
    assert live.state.density==6
    yield from button('AUTO')
    assert not live.state.auto and live.state.count==len(parts) and not preview_count()
    yield from button('SCULPT')
    yield from button('INFLATE')
    assert live.brush=='INFLATE'
    capture('surface-brush')
    yield from cancel()
    print('PASS entire surface, drag, undo, redo, density and detail toggle, cancel',flush=True)
    assert not live.state.preview.pool
    assert all(p.parent==root and p.select_get() for p in parts) and ctx.active_object==root
    yield from start()
    picker=ui._pickers[key]
    yield from button('PAINT')
    live=picker.live
    assert live and live.tool=='PAINT',picker.notice
    with override():
        center=location_3d_to_region_2d(region,rv,root.matrix_world.translation)
    yield from click(*center)
    assert live.state.mask.any() and not live.state.mask.all(),picker.notice
    capture('surface-area')
    yield from button('ACCEPT')
    assert live.tool=='GRID',picker.notice
    yield from button('SCULPT')
    yield from button('PULL')
    yield from click(*center)
    assert live.state.changed().any() and not live.state.changed()[~live.state.mask|live.pinned].any(),picker.notice
    count=live.state.count
    capture('surface-sculpt')
    yield from button('DONE')
    assert key not in ui._pickers
    shell=module('shape_grid').selected(ctx)
    assert shell and len(shell.children)==count and not live.state.preview.pool
    print('PASS painted region, pinned border, Pull and Done',count,flush=True)
    yield from start()
    assert ui._pickers[key].live.state.rig==shell
    yield from button('RELEASE')
    assert not any(o.get('bbe_grid_surface') for o in ctx.scene.objects)
    print('PASS resumed, released',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:return next(steps,None)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
bpy.app.timers.register(tick,first_interval=2)