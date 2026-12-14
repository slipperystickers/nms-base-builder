"""Exercise both surface pick modes with Blender viewport mouse events."""
from pathlib import Path
import os, sys, traceback
import bpy
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d

# Opening the UI can trigger Blender preference saves even with autosave disabled.
profile = os.environ.get("BLENDER_USER_CONFIG")
if not profile or Path(bpy.utils.user_resource("CONFIG")).resolve() != Path(profile).resolve():
    raise RuntimeError("Launch this test with BLENDER_USER_CONFIG pointing to a disposable profile.")

sys.path.insert(0,str(Path(__file__).parent))
from test_support import addon, module, QA
ui=module('shape_bend_ui')
bend=module('shape_bend')
builder=module('builder_v2')
studio=module('curve_studio')
bpy.context.preferences.use_preferences_save=False

def exercise_axes(ctx, area, region, rig, event, project):
    """Drag the visible handles at an interior control, including the face-on depth knob."""
    handles = module('shape_bend_handles')
    rest = bend.grid(rig)
    center = rest[12]
    with ctx.temp_override(area=area, region=region):
        orientation = ctx.region_data.view_rotation
        right = orientation @ Vector((1,0,0))
        up = orientation @ Vector((0,1,0))
        units_per_pixel = 1/(project(center+right)-project(center)).length
        # A foreshortened lift must not send a short drag deep into the scene.
        for sine, end_on in ((.22, True), (.4, False)):
            lift = orientation @ Vector((sine, 0, (1-sine**2)**.5))
            _, _, units, knob = handles.screen_axes(ctx, center, (right, up, lift))[2]
            assert knob == end_on and units < 2.01*units_per_pixel, (sine, units, units_per_pixel)
            if end_on:
                assert abs(units/units_per_pixel-1) < .01
    for i, (name, _, _) in enumerate(handles.AXES):
        initial = bend.grid(rig)
        center, axes = handles.frame(initial, 2, 2, 5)
        with ctx.temp_override(area=area, region=region):
            display, drag, _, _ = handles.screen_axes(ctx, center, axes)[i]
            scale = ui.panel(ctx, 202)[4]
        press = project(center) + display*44*scale
        event('MOUSEMOVE', 'NOTHING', press)
        yield .25
        event('LEFTMOUSE', 'PRESS', press)
        yield .2
        event('MOUSEMOVE', 'NOTHING', press+drag*10)
        yield .22
        event('MOUSEMOVE', 'NOTHING', press+drag*27)
        yield .25
        event('LEFTMOUSE', 'RELEASE', press+drag*27)
        yield .25
        changed = bend.grid(rig)
        delta = changed[12]-initial[12]
        assert delta.dot(axes[i]) > .005, (name, delta, axes[i])
        assert delta.cross(axes[i]).length < .001, (name, delta)
        assert all((changed[j]-initial[j]).length < .001 for j in range(25) if j!=12)
    assert (rest[0]-bend.grid(rig)[0]).length < .001
    print('PASS length, width, lift handle drags and isolated control', flush=True)


def exercise():
    ctx=bpy.context
    win=ctx.window
    area=next(a for a in win.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    def e(kind,value,xy):
        win.event_simulate(type=kind,value=value,x=round(region.x+xy[0]),y=round(region.y+xy[1]))
    def click(xy):
        e('MOUSEMOVE','NOTHING',xy)
        e('LEFTMOUSE','PRESS',xy)
        e('LEFTMOUSE','RELEASE',xy)
    def project(p):
        return location_3d_to_region_2d(region,area.spaces.active.region_3d,Vector(p))
    def button(picker,k):
        with ctx.temp_override(area=area,region=region):
            x,y,w,h=picker.card_layout(ctx)[1][k]
        click((x+w/2,y+h/2))
    ctx.preferences.view.show_splash=False
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    for key in ('ESC', 'LEFTMOUSE', 'LEFTMOUSE', 'ESC'):
        for value in ('PRESS','RELEASE'):
            win.event_simulate(type=key, value=value, x=220, y=275)
            yield .15
    with ctx.temp_override(area=area,region=region):
        ctx.scene.nms_main.new_file()
        parts=[builder.add_part('STORAGEPANEL',high_res=False).object for _ in range(5)]
        for i,obj in enumerate(parts):
            # The native part spawns rotated onto the floor; present its broad face to the camera.
            obj.rotation_euler = (0, 0, 0)
            obj.location = ((i-2)*obj.dimensions.x*.95,0,0)
        ctx.view_layer.update()
        studio.choose(ctx,parts)
        bounds=[parts[2].matrix_world @ Vector(p) for p in parts[2].bound_box]
        middle=sum(bounds,Vector())/8
        side=min(p.y for p in bounds)
        middle.y=side
        area.spaces.active.region_3d.view_rotation=Vector((0,-1,.04)).to_track_quat('Z','Y')
        area.spaces.active.region_3d.view_location=middle
        area.spaces.active.region_3d.view_distance=12
        area.spaces.active.region_3d.view_perspective='ORTHO'
        area.spaces.active.show_region_ui=False
        area.tag_redraw()
    yield .7
    region=next(r for r in area.regions if r.type=='WINDOW')
    center = project(middle)
    part_names = [obj.name for obj in parts]
    # A mesh in front of the selected panel must block both the tint and the pick.
    with ctx.temp_override(area=area,region=region):
        bpy.ops.mesh.primitive_cube_add(size=.4, location=middle+Vector((0,-.8,0)))
        blocker = ctx.active_object
        studio.choose(ctx,parts)
        bpy.ops.ed.undo_push(message='Selected storage panels')
        assert bpy.ops.bbe.bend_existing_parts('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .3
    picker = ui._pickers[area.as_pointer()]
    e('MOUSEMOVE','NOTHING',center)
    yield .3
    assert picker.hover.location is None, 'An unselected occluder must block the face'
    button(picker, 'CANCEL')
    yield .3
    assert not any(obj.get(bend.RIG) for obj in ctx.scene.objects)
    bpy.data.objects.remove(blocker,do_unlink=True)
    with ctx.temp_override(area=area,region=region):
        ctx.view_layer.update()
        bpy.ops.ed.undo_push(message='Unobscured storage panels')
    for second in (False,True):
        with ctx.temp_override(area=area,region=region):
            assert bpy.ops.bbe.bend_existing_parts('INVOKE_DEFAULT')=={'RUNNING_MODAL'}
        yield .3
        picker=ui._pickers[area.as_pointer()]
        if second:
            with ctx.temp_override(area=area,region=region):
                assert 'POINTS' not in picker.card_layout(ctx)[1]
            click(center)
            yield .6
        else:
            e('MOUSEMOVE','NOTHING',center)
            yield .75
            assert picker.hover.fill and picker.hover.border and picker.hover.batches
            assert (picker.hover.location - middle).length < .35
            with ctx.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'bend-existing-face-hover.png'))
            click(center)
            yield .6
        with ctx.temp_override(area=area,region=region):
            assert area.as_pointer() not in ui._pickers, 'Expected the face click to open the bend editor'
            rig = bend.selected_rig(ctx)
            assert rig and len(bend.members(rig))==5
            if not second:
                bpy.ops.ed.undo()
        if not second:
            yield .4
            parts=[ctx.scene.objects[name] for name in part_names]
            assert all(obj.parent is None for obj in parts)
            with ctx.temp_override(area=area,region=region):
                studio.choose(ctx,parts)
    with ctx.temp_override(area=area,region=region):
        rig=bend.selected_rig(ctx)
        assert rig and len(bend.members(rig))==5
        rest=bend.grid(rig)
    assert len(rest)==25
    handle=project(rest[12])
    e('MOUSEMOVE','NOTHING',handle)
    yield .25
    e('LEFTMOUSE','PRESS',handle)
    yield .18
    dest=handle+Vector((4,54))
    e('MOUSEMOVE','NOTHING',handle+Vector((2,9)))
    yield .25
    e('MOUSEMOVE','NOTHING',dest)
    yield .3
    e('LEFTMOUSE','RELEASE',dest)
    yield .4
    moved = bend.grid(rig)
    screen_delta = project(moved[12]) - handle
    assert (screen_delta-(dest-handle)).length < 2, ('free drag', screen_delta, dest-handle)
    yield from exercise_axes(ctx, area, region, rig, e, project)
    with ctx.temp_override(area=area,region=region):
        members = bend.members(rig)
        studio.choose(ctx, [members[0]])
        transforms = [o.matrix_world.copy() for o in members]
        rv = area.spaces.active.region_3d
        view_rotation = rv.view_rotation.copy()
        rv.view_distance = 285
        area.tag_redraw()
        x,y,w,h,s = ui.panel(ctx, ui.panel_height(ui.editor(ctx,rig)))
    yield .4
    click((x+w*.75,y+h-130*s))
    yield .5
    assert rv.view_distance < 100 and view_rotation.rotation_difference(rv.view_rotation).angle < .0001
    assert ctx.active_object == members[0]
    for obj, matrix in zip(members, transforms):
        assert max(abs(a-b) for ra,rb in zip(obj.matrix_world,matrix) for a,b in zip(ra,rb)) < .00001
    screen = [project(p) for p in bend.grid(rig)]
    assert all(0 < p.x < region.width and 0 < p.y < region.height for p in screen)
    print('PASS Frame bend button with a selected child, view direction and part transforms preserved', flush=True)
    with ctx.temp_override(area=area,region=region):
        bpy.ops.screen.screenshot(filepath=str(QA/'bend-existing-viewport.png'))
        for action,count in [('ROW_ADD',30),('COL_ADD',36),('ROW_SUB',30),('COL_SUB',25)]:
            assert bpy.ops.bbe.bend_surface_action(action=action)=={'FINISHED'}
            assert len(bend.grid(rig))==count
        assert rig['bbe_grid_auto_detail']
        assert bpy.ops.bbe.bend_surface_action(action='AUTO')=={'FINISHED'}
        assert not rig['bbe_grid_auto_detail']
        assert bpy.ops.bbe.bend_surface_action(action='RELEASE')=={'FINISHED'}
        assert len([o for o in ctx.scene.objects if o.get('ObjectID')])==5
    print('PASS occluded face, hover fill and outline, direct face click and undo, adaptive toggle, mouse drag, release',flush=True)
    bpy.ops.wm.quit_blender()

steps=exercise()
def tick():
    try:
        return next(steps,None)
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
bpy.app.timers.register(tick,first_interval=1.2)
