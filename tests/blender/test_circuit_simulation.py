"""Exercise the viewport tester on editable and imported native wiring."""
from pathlib import Path
import sys
import re
import bpy
from mathutils import Vector
sys.path.insert(0, str(Path(__file__).parent))
from test_support import module

ctx = bpy.context
sim = module('circuit_test')
plans = module('circuit_plans')
cables = module('cable_connections')
builder = module('builder_v2')
scene = ctx.scene
scene.bbe_detailed_proxies = False


def operate(obj):
    assert bpy.ops.bbe.test_circuit(action='INPUT', owner=obj.name) == {'FINISHED'}


def start(obj):
    assert bpy.ops.bbe.test_circuit(action='START', owner=obj.name) == {'FINISHED'}
    return sim.current(ctx)


def settle(study, n=8):
    for _ in range(n):
        study.tick()


def place(kind, **options):
    scene.nms_main.new_file()
    assert bpy.ops.bbe.circuit_library(index=tuple(plans.CATALOG).index(kind), seconds=3, **options) == {'FINISHED'}
    ctx.view_layer.update()
    return {re.sub(r'\.\d{3,}$', '', obj.name.split(' - ', 1)[1]): obj for obj in scene.objects if ' - ' in obj.name and
            obj.get('ObjectID') not in (None, cables.POWER)}


def stop():
    assert bpy.ops.bbe.test_circuit(action='STOP') == {'FINISHED'}
    assert sim.current(ctx) is None and not sim._handles and not bpy.app.timers.is_registered(sim.advance)


# Output in the order 00, 01, 11, 10. Change one switch per step, then
# return to 00 to catch a back-fed input or an unintended latch.
gate_outputs = {
    'AND': '0010', 'OR': '0111', 'NAND': '1101', 'NOR': '1000',
    'XOR': '0101', 'XNOR': '1010', 'NOT': '10',
}
assert gate_outputs.keys() == plans.GATE_TERMS.keys()

for mode in plans.CATALOG:
    parts = place(mode)
    s = start(parts['Power'])
    before = scene.nms_main.serialise(objects_only=True)
    assert s.intact() and all(o in s.ids for o in parts.values())
    if mode in gate_outputs:
        changes = ('A', 'A') if mode == 'NOT' else ('B', 'A', 'B', 'A')
        for step, input_name in enumerate((None, *changes)):
            if input_name:
                operate(parts['Input ' + input_name])
            settle(s)
            expected = gate_outputs[mode][step % len(changes)] == '1'
            assert s.powered(parts['Output Q']) == expected, (mode, step, expected)
    if mode in ('BLINK','ALTERNATE'):
        operate(parts['Run'])
        for i in range(6):
            s.tick()
            assert s.powered(parts['Phase A']) == (i%2 == 0)
            if mode == 'ALTERNATE':
                assert s.powered(parts['Phase B']) == (i%2 == 1)
    if mode in ('TIMER','CHASE'):
        operate(parts['Start'])
        s.tick()
        for t in range(1,6):
            s.tick()
            for key,obj in parts.items():
                if key.startswith('Lamp '):
                    assert s.powered(obj) == (t == int(key.split()[1]))
    if mode == 'COUNTER':
        for n in (1,2,3,3):
            operate(parts['Count'])
            settle(s)
            assert [s.powered(parts[f'Lamp {i}']) for i in (1,2,3)] == [i<=n for i in (1,2,3)]
        operate(parts['Reset'])
        settle(s)
        assert not s.powered(parts['Lamp 1'])
    if mode == 'MEMORY':
        for btn,expected in [('Set',True),('Reset',False)]:
            operate(parts[btn])
            settle(s)
            assert s.powered(parts['Stored bit']) == expected
    if mode == 'RAM':
        a = d = False
        bits = [False,False]
        for target,val in [(0,1),(1,1),(0,0),(1,0)]:
            if a != target:
                operate(parts['Address'])
            if d != val:
                operate(parts['Data'])
            a,d = target,val
            settle(s)
            operate(parts['Write'])
            settle(s)
            bits[a] = bool(d)
            assert [s.powered(parts[f'Stored {i}']) for i in (0,1)] == bits
            for _ in range(2):
                operate(parts['Address'])
                a = not a
                settle(s)
                assert s.powered(parts['Read output']) == bits[a]
    assert before == scene.nms_main.serialise(objects_only=True)
    stop()

for loop in (True, False):
    parts = place('SEQUENCER', steps=3, loop=loop)
    s = start(parts['Power'])
    for button, expected in [(None, 1), ('Next', 2), ('Next', 3),
                             ('Next', 1 if loop else 3), ('Reset', 1)]:
        if button:
            operate(parts[button])
        settle(s)
        assert [i for i in range(1,4) if s.powered(parts[f'Output {i}'])] == [expected]
    stop()

parts = place('BLINK')
# Hand-wire a door to the Run switch on a different socket from the clock.
door = builder.add_part('T_GDOOR', high_res=False).object
door.location.x += 15
isolated = builder.add_part('WALLLIGHTGREEN', high_res=False).object
isolated.location.y -= 15
ctx.view_layer.update()
cables.connect(parts['Run'], plans.OUT, door, plans.FEED, cables.POWER, module('builder').get_builder())
ctx.view_layer.update()
rows = scene.nms_main.serialise(objects_only=True)
scene.nms_main.new_file()
builder.deserialise_from_data({'Objects':rows})
ctx.view_layer.update()
door = next(obj for obj in scene.objects if obj.get('ObjectID')=='T_GDOOR')
wire = next(obj for obj in scene.objects if obj.get('ObjectID')==cables.POWER)
s = start(wire)
switch = next(obj for obj in s.ids if obj.get('ObjectID')==plans.SWITCH)
assert not s.powered(door) and all(pid!='WALLLIGHTGREEN' for pid in s.ids.values())
operate(switch)
s.tick()
assert s.powered(door)
operate(switch)
s.tick()
assert not s.powered(door)
bpy.data.objects.remove(wire, do_unlink=True)
assert not s.intact()
sim.stop()
s = start(next(o for o in scene.objects if o.get('ObjectID')=='WALLLIGHTGREEN'))
assert not s.sources and not s.high
stop()
for pid,output in [(sim.PROX, plans.OUT), (sim.PRESSURE, plans.OUT), (sim.BEAT, plans.CTRL)]:
    scene.nms_main.new_file()
    get_builder = module('builder').get_builder()
    source, sensor, door = [builder.add_part(part, high_res=False).object
                            for part in ('U_SOLAR_S', pid, 'C_GDOOR')]
    for i, obj in enumerate((source,sensor,door)):
        obj.location.x += 5*i
    ctx.view_layer.update()
    cables.connect(source, plans.FEED, sensor, plans.FEED, cables.POWER, get_builder)
    cables.connect(sensor, output, door, plans.FEED, cables.POWER, get_builder)
    ctx.view_layer.update()
    s = start(sensor)
    assert not s.powered(door)
    for on in (True, False):
        operate(sensor)
        s.tick()
        assert s.powered(door) == on
    if pid == sim.PROX:
        before = scene.nms_main.serialise(objects_only=True)
        modifier, pair, _ = s.switch_preview.devices[sensor]
        for target in (sensor, None):
            s.set_hover(target)
            active = target is not None
            assert modifier.node_group == pair[active]
            assert s.powered(door) == active
            sim.advance()
            assert s.powered(door) == active
        sim.before_save()
        assert sim.current(ctx) is None
        assert not any(group.name.startswith('BBE circuit switch pose') for group in bpy.data.node_groups)
        assert scene.nms_main.serialise(objects_only=True) == before
    stop()
# The generated proximity kit responds between clock edges. A parallel auto
# switch seeing the same sensor signal must still wait for the next edge.
scene.nms_main.new_file()
source = builder.add_part('U_SOLAR_S', high_res=False).object
source.location.x = 8
door = builder.add_part('F_GDOOR', high_res=False).object
ctx.view_layer.update()
module('utils.blend_utils').select(door)
assert bpy.ops.bbe.add_door_proximity(owner=door.name) == {'FINISHED'}
sensor = next(o for o in scene.objects if o.get('ObjectID') == sim.PROX)
gate = builder.add_part(plans.AUTO, high_res=False).object
gate.location.y = 5
ctx.view_layer.update()
cables.connect(source, plans.FEED, gate, plans.FEED, cables.POWER, get_builder)
cables.connect(sensor, plans.OUT, gate, plans.CTRL, cables.POWER, get_builder)
ctx.view_layer.update()
s = start(door)
inverter = next(o for o in s.ids if s.ids[o] == sim.INV)
modifier, poses, _ = s.switch_preview.devices[inverter]
assert modifier.node_group == poses[True]
motion = s.doors.motions[door]
assert s.powered(door) and motion.position == 0
tick = s.tick_count
s.set_hover(sensor)
assert modifier.node_group == poses[False]
assert not s.powered(door) and motion.target == 1 and s.tick_count == tick
assert not s.powered(gate) and bpy.app.timers.is_registered(sim.animate_doors)
motion.apply(motion.started + .2)
assert 0 < motion.position < 1
operate(sensor)  # Hold while moving the pointer away.
s.set_hover(None)
assert motion.target == 1 and not s.powered(gate)
sim.advance()
assert s.powered(gate)
operate(sensor)  # Release mid-travel.
assert modifier.node_group == poses[True]
assert s.powered(door) and motion.target == 0 and motion.origin == motion.position
assert s.powered(gate) and s.tick_count == tick + 1
sim.advance()
assert not s.powered(gate)
stop()
scene.nms_main.new_file()
inverter = builder.add_part(sim.INV, high_res=False).object
s = start(inverter)
modifier, poses, _ = s.switch_preview.devices[inverter]
assert inverter in s.closed and not s.powered(inverter) and modifier.node_group == poses[False]
stop()
print('PASS inverter output indicator: idle powered, triggered, restored and disconnected')
print('PASS immediate sensor edges and mid-travel reversal, independently clocked auto switch')
print('PASS seven native circuits, two-address RAM, imported custom door and network isolation')

