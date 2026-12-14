"""A native move of one follower keeps its new distance and normal offset."""
from pathlib import Path
import bpy,sys
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).parent))
from test_support import module,QA
from curve_test_support import finish_curve_load
tools,studio,curve,follow,builder = map(module,('curve_tools','curve_studio','utils.curve','curve_follow','builder_v2'))
ctx=bpy.context
finish_curve_load()
ctx.scene.nms_main.new_file()
guide=tools.new_curve(ctx,'LINE')
seed=builder.add_part('W_FLOOR',high_res=False).object
studio.choose(ctx,[guide,seed])
ctx.scene.nms_build_tool.duplicate_along_curve(6)
ctx.view_layer.update()
row=curve.get_all_curve_children(guide)
a,b=row[1],row[3]
def path(o):
    return next(c for c in o.constraints if c.type=='FOLLOW_PATH')
studio.choose(ctx,[a])
ctx.view_layer.update()
origin=b.matrix_world.translation.copy()
lift=Vector((0,0,.5))
bpy.ops.transform.translate(value=origin-a.matrix_world.translation+lift,orient_type='GLOBAL')
ctx.view_layer.update()
before=a.matrix_world.copy()
follow.flush()
print('factors',path(a).offset_factor,path(b).offset_factor, list(a.keys()))
assert abs(path(a).offset_factor-path(b).offset_factor)<.001
assert (a.matrix_world.translation-before.translation).length<.0002
assert a.matrix_world.to_quaternion().rotation_difference(before.to_quaternion()).angle<.001
studio.select_parent(ctx,guide)
tools.value_set(guide,'width',13)
ctx.view_layer.update()
assert (origin-b.matrix_world.translation).length>.01
assert abs((a.matrix_world.translation-b.matrix_world.translation).length-.5)<.002
other=tools.new_curve(ctx,'CIRCLE')
other.hide_viewport=True
studio.choose(ctx,[a])
assert bpy.ops.bbe.curve_visibility()=={'FINISHED'}
ctx.view_layer.update()
assert guide.hide_viewport and a.visible_get() and other.hide_viewport
assert bpy.ops.bbe.curve_visibility()=={'FINISHED'}
ctx.view_layer.update()
assert not guide.hide_viewport and other.hide_viewport
print('PASS individual station and visibility',flush=True)

# Native Delete, save and reopen, then recover from one surviving copy.
from mathutils import Matrix
reconnect=module('curve_reconnect')
ctx.view_layer.update()
def poses():
    return {o.name:o.matrix_world.copy() for o in row}
def check(before):
    for name,pose in before.items():
        obj = ctx.scene.objects.get(name)
        assert obj is not None,name
        diff=max(abs(x-y) for a,b in zip(obj.matrix_world,pose) for x,y in zip(a,b))
        assert diff<.0002,(name,diff,pose,obj.matrix_world)
before=poses()
name=a.name
studio.choose(ctx,[guide])
ctx.view_layer.update()
assert bpy.ops.object.delete()=={'FINISHED'}
ctx.view_layer.update()
check(before)
assert reconnect.DATA in a and not a.constraints
file=str(QA/'lost-guide.blend')
bpy.ops.wm.save_as_mainfile(filepath=file)
bpy.ops.wm.open_mainfile(filepath=file)
finish_curve_load()
a=ctx.scene.objects[name]
studio.choose(ctx,[a])
assert bpy.ops.bbe.reconnect_curve()=={'FINISHED'}
ctx.view_layer.update()
guide=ctx.active_object
print(guide.name,guide.bbe_curve.kind)
assert guide.bbe_curve.kind=='LINE'
row=curve.get_all_curve_children(guide)
assert len(row)==6
check(before)
assert abs(path(a).offset_factor-.6)<.001
guide.location.z+=2
ctx.view_layer.update()
check({k:Matrix.Translation((0,0,2))@m for k,m in before.items()})
print('PASS native guide deletion, save/reload and reconnect',flush=True)

# An explicit detach followed by the loss of the empty guide also works.
guide=tools.new_curve(ctx,'ARC')
seed=builder.add_part('W_FLOOR',high_res=False).object
studio.choose(ctx,[guide,seed])
ctx.scene.nms_build_tool.duplicate_along_curve(8)
ctx.view_layer.update()
row=curve.get_all_curve_children(guide)
before=poses()
curve.apply_curve_transforms_and_detach(guide)
ctx.view_layer.update()
check(before)
bpy.data.objects.remove(guide,do_unlink=True)
ctx.view_layer.update()
studio.choose(ctx,[row[2]])
assert bpy.ops.bbe.reconnect_curve()=={'FINISHED'}
ctx.view_layer.update()
guide=ctx.active_object
assert guide.bbe_curve.kind=='ARC'
check(before)
assert all(path(o).target==guide for o in row)
print('PASS reconnect after explicit detach and deleting the empty arc')

# Removing a loose copy should leave its slot empty after reconstruction.
curve.apply_curve_transforms_and_detach(guide)
victim=row.pop(3)
before.pop(victim.name)
bpy.data.objects.remove(victim,do_unlink=True)
ctx.view_layer.update()
studio.choose(ctx,[row[0]])
menu=module('menu_surface')
area=next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')
with ctx.temp_override(area=area,region=region):
    for key,command in [('CURVES','bbe.reconnect_curve'),('SHAPES','bbe.bend_existing_parts')]:
        nodes,_=menu.layout_tree(menu.draw_definition(key,ctx),410)
        item=next(n for n,_ in nodes if n.options.get('identifier')==command)
        assert item.is_enabled() and menu.operation(command).poll()
        print('PASS',key,menu.leaf_text(item),flush=True)
assert bpy.ops.bbe.reconnect_curve()=={'FINISHED'}
ctx.view_layer.update()
assert ctx.active_object==guide
curve.update_curve_children(guide)
ctx.view_layer.update()
check(before)
print('PASS missing copy kept its empty slot when reusing a guide')
