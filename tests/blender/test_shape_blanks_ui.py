"""Click Blank Studio controls in an isolated Blender UI."""
from pathlib import Path
import sys,os,traceback
import bpy
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,addon,QA
ctx=bpy.context
bl=module("shape_blanks")
ui=module("shape_blank_ui")
menu=module("menu_surface")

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
            yield .13
        yield .3
    def capture(name):
        with override():
            bpy.ops.screen.screenshot(filepath=str(QA/(name+'.png')))
    def button(left,down):
        with override():
            x,y,w,h,s=ui.rect(ctx)
        yield from click(x+left*s,y+h-down*s)
    def pick(identifier,index=0):
        panel=menu._sessions[key]
        choices=[(n,g) for n,g in panel.leaves if n.options.get('identifier')==identifier]
        node,geom=choices[index]
        x,y,w,h=panel.rect(geom)
        assert panel.visible((x,y,w,h)) and node.can_click
        yield from click(x+w/2,y+h/2)
    ctx.preferences.view.show_splash=False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen=True
    prefs.bbe_menu_guide_version=99
    for value in ('PRESS','RELEASE'):
        win.event_simulate(type='ESC',value=value,x=350,y=330)
        yield .2
    with override():
        ctx.scene.nms_main.new_file()
        region=next(r for r in area.regions if r.type=='WINDOW')
        assert bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='SHAPES')=={'RUNNING_MODAL'}
    yield .45
    yield from pick('bbe.blank_menu')
    capture('blank-picker')
    yield from pick('bbe.add_blank',[k for k,_ in bl.KINDS].index('CYLINDER'))
    with override():
        assert ctx.active_object[bl.BLANK]=='CYLINDER'
        body=ctx.active_object
        body.location.x+=1.5
        rv=area.spaces.active.region_3d
        rv.view_rotation=Vector((.4,-.9,.22)).to_track_quat('Z','Y')
        rv.view_perspective='ORTHO'
        rv.view_location=Vector((-1.5,0,2))
        rv.view_distance=14
        area.tag_redraw()
    yield .7
    capture('blank')
    yield from button(191,66)
    assert ctx.mode=='SCULPT'
    yield from button(154,65)
    assert ctx.mode=='OBJECT' and ctx.active_object==body
    yield .35
    yield from button(113,248)
    assert body.bbe_shape.sculpt_count!=320,body.bbe_shape.sculpt_count
    yield from button(133,188)
    capture('part')
    yield from pick('bbe.apply_shape_pick',2)
    assert body.bbe_shape.part_id=='STORAGEPANEL'
    yield from button(88,66)
    capture('add')
    yield from pick('bbe.add_blank',0)
    head=ctx.active_object
    assert head[bl.BLANK]=='SPHERE'
    head.location=body.location+Vector((0,0,4))
    ctx.view_layer.update()
    yield .5
    # The most recent blank is still the only one selected. The prominent
    # merge action must include an explicit way to choose all visible blanks.
    assert set(ctx.selected_objects)=={head}
    yield from button(80,101)
    capture('merge-options')
    yield from pick('bbe.merge_blanks')
    assert key not in menu._sessions
    assert ctx.active_object.get(bl.BLANK)=='MERGED' and len(ctx.active_object[bl.SOURCES])==2
    yield from button(80,278)
    assert len(bl.selected(ctx))==2
    capture('multi')
    yield from button(221,66)
    assert ctx.mode=='SCULPT' and ctx.active_object.get(bl.BLANK)=='MERGED'
    with override():
        area.spaces.active.show_gizmo=False
        assert bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='SHAPES')=={'RUNNING_MODAL'}
    yield .45
    capture('return-menu')
    yield from pick('bbe.blank_sculpt_control')
    assert key not in menu._sessions
    assert ctx.mode=='OBJECT' and area.spaces.active.show_gizmo
    print('PASS Merge all, Restore inputs, Merge & Sculpt, Shapes return with gizmos hidden',flush=True)
    merged=ctx.active_object
    assert merged[bl.BLANK]=='MERGED'
    capture('merged')
    yield from button(231,279)
    yield .8
    capture('populated')
    assert ctx.active_object.get('bbe_shape_controller')
    print('PASS blank card, slider, part, add, merge, populate',flush=True)
    studio=module('shape_studio')
    picker=module('shape_bend_ui')
    root=ctx.active_object
    with override():
        x,y,w,h,s=studio.rect(ctx,root)
    yield from click(x+82*s,y+99*s)
    owner=picker._pickers[key]
    assert owner.mode=='SHELL',owner.notice
    with override():
        x,y,w,h=owner.card_layout(ctx)[1]['WHOLE']
    yield from click(x+w/2,y+h/2)
    assert owner.live and len(owner.live.state.parts)==root['bbe_shape_count'],owner.notice
    for value in ('PRESS','RELEASE'):
        win.event_simulate(type='ESC',value=value,x=350,y=330)
        yield .18
    assert key not in picker._pickers and ctx.active_object==root
    print('PASS Shape Studio Home opens Surface Grid on the populated blank',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:return next(steps,None)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
bpy.app.timers.register(tick,first_interval=2)
