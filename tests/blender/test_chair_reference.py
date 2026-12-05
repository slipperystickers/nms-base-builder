"""Measured chair displacement, full-size attachment, export and lifecycle checks."""
from pathlib import Path
from unittest.mock import patch
import sys,math,json
import bpy
from mathutils import Matrix,Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,QA
p=module('chair_reference');Part=module('part').Part
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
chair=module('builder').Builder().add_part('S_CHAIR0',build_rigs=False).object
chair.matrix_world=Part.create_matrix_from_vectors([0,0,0],[0,1,0],[0,0,1])
chair.select_set(True);bpy.context.view_layer.objects.active=chair
bpy.context.view_layer.update()
bpy.context.scene.bbe_detailed_proxies=False
before=bpy.context.scene.nms_main.serialise(objects_only=True)
assert p.BBE_GGT_chair_character.poll(bpy.context) and p.BBE_PT_chair_character.poll(bpy.context)
assert bpy.ops.bbe.chair_character_preview(action='SHOW',race='ASTRO_ARMOURED')=={'FINISHED'}
model=p.reference(bpy.context.scene,chair)
assert model and 'ObjectID' not in model and model['excluded_from_nms_export']
characters=module('character_references')
for race,label in characters.RACES:
 assert p.choose(bpy.context,race)==model
 assert model.data==characters.mesh_for(race,'CHAIR',False)
 assert model[p.RACE]==chair[p.RACE]==race and not model[p.DETAIL]
assert bpy.ops.bbe.chair_character_preview(action='REMOVE')=={'FINISHED'}
assert p.reference(bpy.context.scene,chair) is None
assert bpy.ops.bbe.chair_character_preview(action='SHOW')=={'FINISHED'}
model=p.reference(bpy.context.scene,chair)
assert model[p.RACE]==characters.RACES[-1][0], 'Replacing a removed preview lost its chair style'

# Check the furnished mesh as seen from the front of a full-sized chair.
# Gek's short legs dangle when seated; its hip crease must meet the cushion.
def measure_gek_fit(chair, model):
    chair_points = [chair.matrix_world @ v.co for v in chair.data.vertices]
    front = min(v.y for v in chair_points)
    floor = min(v.z for v in chair_points)
    sample_y = .4 * front
    inverse = chair.matrix_world.inverted()
    hit, local_top, _, _ = chair.ray_cast(inverse @ Vector((.035, sample_y, 2)),
                                         inverse.to_3x3() @ Vector((0, 0, -1)))
    assert hit, 'Missing upholstered seat under the Gek'
    cushion = (chair.matrix_world @ local_top).z
    body = [model.matrix_world @ v.co for v in model.data.vertices]
    # Use the low surface percentile across the width of the hips. This
    # accommodates seam/decimation differences between the two qualities.
    hips = sorted(v.z for v in body if abs(v.x) < .22 and abs(v.y - sample_y) < .05)
    assert hips, 'Character hips are no longer over the seat'
    hip = hips[len(hips) // 40]
    sole = min(v.z for v in body)
    heel = max(v.y for v in body if v.z < sole + .04)
    assert abs(hip - cushion) < .06, (hip, cushion)
    assert floor + .12 < sole < cushion - .15, (floor, sole, cushion)
    assert heel < front + .01, (heel, front)
    return dict(hip=hip, cushion=cushion, sole=sole, heel=heel, front=front)

gek_fit = {}
for detailed in (False, True) if characters.character_pack_available() else (False,):
    bpy.context.scene.bbe_detailed_proxies = detailed
    model = p.choose(bpy.context, 'GEK_DEFAULT')
    bpy.context.view_layer.update()
    assert bool(model[p.DETAIL]) == detailed
    gek_fit['detailed' if detailed else 'simple'] = measure_gek_fit(chair, model)
bpy.context.scene.bbe_detailed_proxies=False
assert p.choose(bpy.context,'ASTRO_ARMOURED')==model
after=bpy.context.scene.nms_main.serialise(objects_only=True)
assert before==after,'Preview changed game export'
dimensions=model.dimensions.copy()
samples=[]
for scale in (1,.75,.5,.25,.1,.03,.01,.001):
 for yaw in (0,math.pi/2):
  chair.matrix_world=Part.create_matrix_from_vectors([3,5,7],[0,scale,0],[math.sin(yaw)*scale,0,math.cos(yaw)*scale])
  bpy.context.view_layer.update()
  expected=chair.matrix_world.translation+chair.matrix_world.to_quaternion()@Vector((0,scale-1,1.032332*(scale-1)))
  error=(model.matrix_world.translation-expected).length
  assert error<1e-4,(scale,yaw,error)
  assert max(abs(x-1) for x in model.matrix_world.to_scale())<1e-5,'Person was scaled'
  samples.append(dict(scale=scale,yaw=yaw,position_error_m=error))
# Nonuniform/negative input rejected without losing existing preview.
for invalid in ((1,.5,1),(-1,1,1)):
 chair.scale=invalid;bpy.context.view_layer.update()
 try:p.choose(bpy.context)
 except ValueError:pass
 else:raise AssertionError('Invalid scale accepted')
 assert p.reference(bpy.context.scene,chair)==model
# Parent transform: world scale drives offset; position/rotation still follow.
parent=bpy.data.objects.new('Parent',None);bpy.context.collection.objects.link(parent)
parent.location=(8,2,-4);parent.rotation_euler=(.2,.3,.7);parent.scale=(.5,)*3
chair.parent=parent;chair.matrix_parent_inverse=Matrix.Identity(4);chair.location=(2,3,4);chair.rotation_euler=(math.pi/2,0,.4);chair.scale=(.2,)*3
bpy.context.view_layer.update()
scale=chair.matrix_world.to_scale().y
expected=chair.matrix_world.translation+chair.matrix_world.to_quaternion()@Vector((0,scale-1,1.032332*(scale-1)))
assert (model.matrix_world.translation-expected).length<1e-4
assert max(abs(x-1) for x in model.matrix_world.to_scale())<1e-5
# Hidden previews can be shown and removed through the actual registered operator.
assert bpy.ops.bbe.chair_character_preview(action='HIDE')=={'FINISHED'} and model.hide_get()
assert bpy.ops.bbe.chair_character_preview(action='SHOW')=={'FINISHED'} and not model.hide_get()
# Quality swaps preserve calibration, the hidden state, and each chair's style.
second=chair.copy()
bpy.context.collection.objects.link(second)
bpy.context.view_layer.objects.active=second
second.select_set(True)
second_model=p.choose(bpy.context,'GEK_DEFAULT')
second_model.hide_set(True)
switched,missing=p.sync_scene_quality(bpy.context.scene,True)
assert switched==2
if characters.character_pack_available():
 assert missing==0 and model[p.DETAIL] and second_model[p.DETAIL]
 assert second_model.data==characters.mesh_for('GEK_DEFAULT','CHAIR',True)
else:
 assert missing==2 and not model[p.DETAIL] and model[p.WARNING]
with patch.object(module('hd_library'),'characters_root',return_value=None):
 assert p.sync_scene_quality(bpy.context.scene,True)==(2,2)
 assert not model[p.DETAIL] and model[p.WARNING] and not second_model[p.DETAIL]
assert p.sync_scene_quality(bpy.context.scene,False)==(2,0)
assert second_model.hide_get() and not model.hide_get()
assert chair[p.RACE]=='ASTRO_ARMOURED' and second[p.RACE]=='GEK_DEFAULT'
p.remove_model(second_model)
bpy.data.objects.remove(second,do_unlink=True)
bpy.context.view_layer.objects.active=chair
# Emulate a saved preview made before chair styles were stored on the target.
del chair[p.RACE]
del model[p.DETAIL]
legacy_mesh=model.data.copy()
del legacy_mesh['bbe_character_asset']
legacy_mesh['bbe_chair_asset']='ASTRO_ARMOURED:chair:1'
model.data=legacy_mesh
bpy.ops.wm.save_as_mainfile(filepath=str(QA/'chair-reference-test.blend'))
bpy.ops.wm.open_mainfile(filepath=str(QA/'chair-reference-test.blend'))
chair=next(o for o in bpy.context.scene.objects if p.chair_id(o)=='S_CHAIR0')
model=p.reference(bpy.context.scene,chair);assert model and model.parent
assert chair[p.RACE]==model[p.RACE]=='ASTRO_ARMOURED'
assert not model[p.DETAIL] and model.data==characters.mesh_for('ASTRO_ARMOURED','CHAIR',False)
bpy.context.view_layer.update();assert max(abs(x-1) for x in model.matrix_world.to_scale())<1e-5
# Deferred cleanup is tested directly after history guards settle.
module('undo_guard')._resume_at=0
bpy.data.objects.remove(chair,do_unlink=True)
p.prune()
assert not any(o.get(p.TAG) or o.get(p.ROOT_TAG) for o in bpy.context.scene.objects)
report=dict(passed=True,transform_samples=samples,export_unchanged=True,parented_transform=True,
            save_reload=True,delete_cleanup=True,styles_checked=len(characters.RACES),
            detailed_pack_checked=characters.character_pack_available(),missing_pack_checked=True,
            legacy_preview_restored=True,independent_chairs=True,gek_seat_fit=gek_fit)
(QA/'chair-reference-results.json').write_text(json.dumps(report,indent=2))
print('CHAIR_REFERENCE_PASS',json.dumps(report),flush=True)
