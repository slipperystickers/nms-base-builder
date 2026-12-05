"""Check the circuit picker creates native wiring that survives a build round trip."""
import sys
from collections import Counter
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).parent))
from test_support import module

plans = module('circuit_plans')
cables = module('cable_connections')
builder = module('builder_v2')
ctx = bpy.context
scene = ctx.scene
scene.bbe_detailed_proxies = False
scene.cursor.location = (4, 7, 3)

def key(v):
    return tuple(round(x, 3) for x in v)

def verify(plan):
    devices = {key(o.matrix_world.translation): o for o in scene.objects
               if o.get('ObjectID') and o.get('ObjectID') != cables.POWER}
    assert len(devices) == len(plan.devices)
    terminals = {}
    for spec in plan.devices:
        loc = scene.cursor.location
        obj = devices[key((loc.x + 1.8*spec.x, loc.y + 1.8*spec.y, loc.z + spec.z))]
        assert obj['ObjectID'] == spec.part
        if spec.wall_panel:
            face = obj.matrix_world.to_3x3().col[1]
            assert face.normalized().y < -.999 and abs(face.length - plans.PANEL_SCALE) < .001
        terminals.update({(obj, pin): net for pin,net in spec.pins.items()})
    neighbors = {pin:set() for pin in terminals}
    wires = [o for o in scene.objects if o.get('ObjectID') == cables.POWER]
    for wire in wires:
        a,b = (cables.socket_identity(end) for end in cables.endpoints(wire))
        assert a in terminals and b in terminals, (wire.name,a,b)
        assert terminals[a] == terminals[b] and a != b
        neighbors[a].add(b)
        neighbors[b].add(a)
    for net,size in Counter(terminals.values()).items():
        stack = [next(pin for pin,n in terminals.items() if n==net)]
        seen=set()
        while stack:
            pin=stack.pop()
            if pin not in seen:
                seen.add(pin)
                stack.extend(neighbors[pin]-seen)
        assert len(seen)==size, net
    assert len(wires)==len(terminals)-len(set(terminals.values()))
    return len(wires)

for index,kind in enumerate(plans.CATALOG):
    scene.nms_main.new_file()
    plan = plans.build_plan(kind,3)
    assert bpy.ops.bbe.circuit_library(index=index,seconds=3) == {'FINISHED'}
    ctx.view_layer.update()
    n=verify(plan)
    rows=scene.nms_main.serialise(objects_only=True)
    assert len(rows)==len(plan.devices)+n
    scene.nms_main.new_file()
    builder.deserialise_from_data({'Objects':rows})
    ctx.view_layer.update()
    verify(plan)
    print('Circuit round trip',kind,len(plan.devices),n,flush=True)
print('CIRCUIT LIBRARY PASS',flush=True)
