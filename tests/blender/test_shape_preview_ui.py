"""Click Preview, recover selection in the viewport, then click Apply/Resume."""
import os,sys,traceback
from pathlib import Path
import bpy
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d
bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,addon,QA,report
surface=module('shape_surface');studio=module('shape_studio');shapes=module('shapes')
# Observe actual drawn button positions; all actions still use native mouse events.
buttons={}
group=studio.BBE_GGT_shape_studio
original=group.draw_prepare
bpy.utils.unregister_class(group)
def observe(self,context):
    original(self,context)
    buttons.clear()
    for g in self.buttons:
        if not g.hide:
            p=g.matrix_basis.translation
            buttons[g.label]=(int(p.x+g.width/2),int(p.y+g.height/2))
group.draw_prepare=observe
bpy.utils.register_class(group)

def exercise():
    ctx=bpy.context;win=ctx.window
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    ctx.preferences.view.show_splash=False
    prefs=ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen=True;prefs.bbe_menu_guide_version=99
    def event(kind,value='NOTHING',xy=None):
        x,y=xy or (region.width//2,region.height//2)
        win.event_simulate(type=kind,value=value,x=region.x+x,y=region.y+y)
    def click(xy):
        event('MOUSEMOVE',xy=xy)
        event('LEFTMOUSE','PRESS',xy=xy);event('LEFTMOUSE','RELEASE',xy=xy)
    event('ESC','PRESS');event('ESC','RELEASE');yield .4
    with ctx.temp_override(area=area,region=region):
        ctx.scene.nms_main.new_file();root=shapes.build(ctx,new=True);surface.begin(ctx,root)
        root.bbe_shape.sculpt_count=128
        obj=surface.control(root)
        for o in ctx.selected_objects:o.select_set(False)
        obj.select_set(True);ctx.view_layer.objects.active=obj
        view=area.spaces.active.region_3d
        view.view_location=root.matrix_world.translation
        view.view_rotation=Vector((0,-1,0)).to_track_quat('Z','Y')
        view.view_perspective='ORTHO';view.view_distance=26
        area.spaces.active.show_region_ui=False;area.tag_redraw()
    yield .7
    region=next(r for r in area.regions if r.type=='WINDOW')
    click(buttons['Preview tiles']);yield 1.
    assert root.get('bbe_sculpt_pending'),'Preview click did not run'
    assert ctx.active_object==root
    assert {'Apply tiles','Keep sculpting','Cancel'}<=buttons.keys(),list(buttons)
    bpy.ops.screen.screenshot(filepath=str(QA/'preview-menu.png'))
    # Deselect, then recover the editor by clicking visible preview geometry.
    with ctx.temp_override(area=area,region=region):
        for o in ctx.selected_objects:o.select_set(False)
        ctx.view_layer.objects.active=None;area.tag_redraw()
    yield .3
    holder=next(o for o in root.children if o.get(surface.PREVIEW))
    piece=min(holder.children,key=lambda p:p.matrix_world.translation.y)
    xy=location_3d_to_region_2d(region,view,piece.matrix_world.translation)
    click((int(xy.x),int(xy.y)));yield .6
    with ctx.temp_override(area=area,region=region):assert studio.valid_root(ctx)==root
    assert {'Apply tiles','Keep sculpting'}<=buttons.keys()
    click(buttons['Keep sculpting']);yield .6
    assert not root.get('bbe_sculpt_pending') and not obj.hide_get()
    assert 'Preview tiles' in buttons
    click(buttons['Preview tiles']);yield 1.
    assert 'Apply tiles' in buttons
    count=__import__('json').loads(root['bbe_sculpt_pending'])['count']
    click(buttons['Apply tiles']);yield 1.
    assert not root.get(surface.DRAFT) and len(shapes.shape_parts(root))==count
    assert 'Fill gaps' in buttons
    name=root.name
    with ctx.temp_override(area=area,region=region):
        bpy.ops.ed.undo_push(message='Applied tiles before refill')
        assert bpy.ops.bbe.shape_exact('EXEC_DEFAULT',True,field='size',value=.5)=={'FINISHED'}
    yield .5
    filled=len(shapes.shape_parts(root));assert filled>count*2
    with ctx.temp_override(area=area,region=region):bpy.ops.ed.undo()
    yield 1.8
    root=bpy.data.objects[name]
    assert len(shapes.shape_parts(root))==count and abs(root.bbe_shape.size-1)<1e-6
    with ctx.temp_override(area=area,region=region):bpy.ops.ed.redo()
    yield 1.8
    root=bpy.data.objects[name]
    assert len(shapes.shape_parts(root))==filled and abs(root.bbe_shape.size-.5)<1e-6
    assert 'Fill gaps' in buttons
    report('shape_preview_ui',dict(preview=True,menu_visible=True,viewport_reselection=True,resume=True,apply=True,
                                  pieces=count,refilled=filled,undo=True,redo=True))
    bpy.ops.wm.quit_blender()

steps=exercise()
def advance():
    try:return next(steps,None)
    except Exception:traceback.print_exc();sys.stderr.flush();os._exit(1)
bpy.app.timers.register(advance,first_interval=1.5)
