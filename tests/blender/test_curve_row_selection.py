from pathlib import Path
import sys, bpy
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module
from curve_test_support import finish_curve_load
curve = module('utils.curve')
tools = module('curve_tools')
studio = module('curve_studio')
ctx = bpy.context
finish_curve_load()
ctx.scene.nms_main.new_file()
guide = tools.new_curve(ctx, 'ARC')
guide.rotation_euler = (.7,-.3,.21)
seed = module('builder_v2').add_part('W_FLOOR', high_res=False).object
studio.choose(ctx,[guide,seed])
ctx.scene.nms_build_tool.duplicate_along_curve(10)
bpy.data.objects.remove(seed,do_unlink=True)
layer = ctx.view_layer
layer.update()
row = curve.get_all_curve_children(guide)
assert all(not o.hide_select for o in [guide,*row])
def move(objects,delta,guide_moves):
    studio.choose(ctx,objects)
    layer.update()
    assert set(ctx.selected_objects) == set(objects)
    before = [o.matrix_world.translation.copy() for o in [guide,*row]]
    bpy.ops.transform.translate(value=delta,orient_type='GLOBAL')
    layer.update()
    positions = [o.matrix_world.translation.copy() for o in [guide,*row]]
    for o,old,new in zip([guide,*row],before,positions):
        want = Vector(delta) if o in objects or guide_moves else Vector()
        assert (new-old-want).length<.0002,(o.name,old,new,want)
    assert set(ctx.selected_objects) == set(objects)
move([guide],(2,3,1),True)
move([row[0]],(1,-2,3),False)
move([guide,*row],(12,0,0),True)
studio.select_children(ctx,guide)
move(row,(7,-2,1),True)
move(row,(-1,5,2),True)
move([row[0],guide],(-4,1,5),True)
print('PASS direct selection, guide, single panel, mixed and whole-row native translation')
# Native Shift-D of a mixed selection should produce just one additional row.
studio.choose(ctx,[guide,*row])
layer.update()
assert bpy.ops.object.duplicate()=={'FINISHED'}
layer.update()
copies=[o for o in ctx.scene.objects if o.type=='CURVE' and o!=guide]
assert len(copies)==1
assert len(curve.get_all_curve_children(guide))==len(curve.get_all_curve_children(copies[0]))==10
assert len([o for o in ctx.scene.objects if o.get('ObjectID')=='W_FLOOR'])==20
# Reopen an older array whose parts had selection disabled, then detach it.
from tempfile import TemporaryDirectory
assembly=module('curve_assembly')
old_world=[o.matrix_world.copy() for o in row]
for o in row:
    basis=o.matrix_parent_inverse @ o.matrix_basis
    o.parent=None
    o.matrix_parent_inverse.identity()
    o.matrix_basis=basis
    o.hide_select=True
assembly.remove_frame(guide)
name=guide.name
with TemporaryDirectory() as temporary:
    filename=str(Path(temporary)/'row.blend')
    bpy.ops.wm.save_as_mainfile(filepath=filename)
    bpy.ops.wm.open_mainfile(filepath=filename)
    finish_curve_load()
    layer=ctx.view_layer
    layer.update()
    guide=ctx.scene.objects[name]
    row=curve.get_all_curve_children(guide)
    assert len(row)==10 and all(not o.hide_select for o in row)
    for o,matrix in zip(row,old_world):
        assert (o.matrix_world.translation-matrix.translation).length < .0003
    guide,loose=curve.apply_curve_transforms_and_detach(guide)
    layer.update()
    assert not assembly.frame_for(guide)
    assert len(loose)==10 and all(o.parent is None and not o.hide_select for o in loose)
    for o,matrix in zip(loose,old_world):
        assert (o.matrix_world.translation-matrix.translation).length < .0003
print('PASS mixed duplication, legacy file selection and detach')
