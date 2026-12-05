"""Verify both proxy modes, evaluated door geometry, wiring and test teardown."""
from pathlib import Path
from types import SimpleNamespace
import sys
import bpy
from mathutils import Vector

sys.path.insert(0,str(Path(__file__).parent))
from test_support import module
sim = module('circuit_test')
doors = module('circuit_doors')
builder = module('builder_v2')
cables = module('cable_connections')
ctx = bpy.context


def blocked(obj, x):
    evaluated = obj.evaluated_get(ctx.evaluated_depsgraph_get())
    return evaluated.ray_cast((x,1.5,2),(0,0,-1), distance=6)[0]


for hd in (False,True):
    ctx.scene.nms_main.new_file()
    ctx.scene.bbe_detailed_proxies = hd
    parts = [builder.add_part(pid, high_res=hd).object for pid in sorted(doors.DOORS)]
    originals = [obj.data for obj in parts]
    for i,obj in enumerate(parts):
        obj.location.x += 8*i
    ctx.view_layer.update()
    study = SimpleNamespace(ids={o:o['ObjectID'] for o in parts}, powered=lambda o:True)
    sockets = [cables.sockets(o,cables.POWER) for o in parts]
    preview = doors.DoorPreview()
    preview.build(study)
    ctx.view_layer.update()
    for obj in parts:
        assert all(blocked(obj,x) for x in (-.2,.2)), (hd,obj.name,'closed')
    # Drive the native joint through its arc, then reverse from mid-travel.
    for move in preview.motions.values():
        move.retarget(1,0)
        assert move.apply(doors.TRAVEL_SECONDS/2)
        assert .49 < move.position < .51
        if move.obj['ObjectID'] == 'BUILDDOOR':
            assert move.transforms[0].inputs['Translation'].default_value.x > .02
            assert move.transforms[1].inputs['Translation'].default_value.x < -.02
        else:
            assert -1.2 < move.transforms[0].inputs['Rotation'].default_value.x < -.8
        move.retarget(0,doors.TRAVEL_SECONDS/2)
        assert move.apply(doors.TRAVEL_SECONDS*.75)
        assert .24 < move.position < .26
        move.retarget(1,2)
        assert not move.apply(3)
    ctx.view_layer.update()
    for obj,original,pins in zip(parts,originals,sockets):
        assert not any(blocked(obj,x) for x in (-.2,.2)), (hd,obj.name,'open')
        assert obj.data == original
        assert all((pos-cables.sockets(obj,cables.POWER)[key]).length < 1e-5 for key,pos in pins.items())
    duplicate=parts[0].copy()
    ctx.scene.collection.objects.link(duplicate)
    preview.close()
    assert not any(mod.name=='Circuit test door' for obj in [*parts,duplicate] for mod in obj.modifiers)
    assert not any(ob.name.startswith('BBE door preview geometry') for ob in bpy.data.objects)
    assert not any(m.name.startswith('BBE door preview') for m in bpy.data.meshes)
    print('PASS',len(parts),'door variants, detailed' if hd else 'door variants, simple',flush=True)

# Use real wiring and stop the timer + remove all preview IDs before saving.
ctx.scene.nms_main.new_file()
ctx.scene.bbe_detailed_proxies=False
plans=module('circuit_plans')
assert bpy.ops.bbe.circuit_library(index=tuple(plans.CATALOG).index('AIRLOCK'))=={'FINISHED'}
obj=next(o for o in ctx.scene.objects if o.name.endswith(' - Inner door'))
button=next(o for o in ctx.scene.objects if o.name.endswith(' - Inner request'))
real=sim.start(ctx,obj)
real.operate(button)
for i in range(6):
    sim.advance()
assert real.doors.motions[obj].target == 1
assert bpy.app.timers.is_registered(sim.animate_doors)
sim.before_save()
assert not sim.current(ctx) and not bpy.app.timers.is_registered(sim.animate_doors)
assert not any(n.name.startswith('BBE circuit door motion') for n in bpy.data.node_groups)
print('PASS airlock input, animation scheduling and save cleanup',flush=True)


# Recovery can restore a stopped test's output-only node modifier. Repeat Along
# used to copy it, leaving a frozen mesh downstream of each fresh animation.
ctx.scene.nms_main.new_file()
door = builder.add_part('F_GDOOR', high_res=True).object
supply = builder.add_part('U_SOLAR_S', high_res=True).object
supply.location.x += 12
ctx.view_layer.update()
select = module('utils.blend_utils').select
select(door)
assert bpy.ops.bbe.add_door_proximity(owner=door.name) == {'FINISHED'}
old = doors.DoorPreview()
old.build(SimpleNamespace(ids={door:'F_GDOOR'}, powered=lambda _: True))
for group in old.groups:
    del group[doors.GROUP_TAG]  # Existing builds predate the tag.
repeat = module('repeat_along')
step = next(v.step for _,ds in repeat.socket_handles((door,),door) for v in ds
            if v.step.x > 1 and not v.pivot_transform)
row = [door, *repeat.place(ctx, [door], step, 2)]
for obj in row[1:]:
    select(obj)
    assert bpy.ops.bbe.add_door_proximity(owner=obj.name) == {'FINISHED'}
real = sim.start(ctx, door)
kit = module('door_circuit')
links, _ = kit.electrical_grid(ctx.scene)
for obj in row:
    assert len([m for m in obj.modifiers if m.name.startswith('Circuit test door')]) == 1
    sensor = kit.installed_pair([(obj,k) for k in real.pins[obj]], links)[1]
    for target in (sensor, None):
        real.set_hover(target)
        for motion in real.doors.motions.values():
            motion.apply(motion.started + doors.TRAVEL_SECONDS + .1)
        ctx.view_layer.update()
        assert [blocked(d,.2) for d in row] == [target is None or d != obj for d in row]
sim.stop()
print('PASS all three repeated doors open independently after recovering a frozen modifier')
