"""Run in an isolated Blender profile with the BBE add-on enabled by test_support."""
from pathlib import Path
import sys
import math
import tempfile

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module

route = module('corvette_cables')
cables = module('cable_connections')
builder = module('builder').get_builder()
c = bpy.context
scene = c.scene

def lines(kind):
    return [o for o in scene.objects if o.get('ObjectID') == kind]

def check_lengths(kind):
    for line in lines(kind):
        first, last = cables.endpoints(line)
        span = (last.matrix_world.translation - first.matrix_world.translation).length
        assert 0 < span <= 9.9, (kind, line.name, span)
        saved = builder.get_builder_object_from_bpy_object(line).serialise()
        assert abs(Vector(saved['At']).length - 1.0 - span) < .00003, (kind, saved['At'], span)

def add_free(kind, a, b):
    return cables.connect(None, '', None, '', kind, builder, free_start=a, free_end=b)

scene.nms_main.new_file()
assert route.mode(scene) == 'UNKNOWN'
# The old build-type value may have been assigned automatically in saved files.
scene['bbe_cable_build_mode'] = 2
for base_type in ('HomePlanetBase', 'PlayerShipBase', 'PlayerSpaceStationBase'):
    scene.nms_main.deserialise_from_data({'BaseType': {'PersistentBaseTypes': base_type}})
    assert route.mode(scene) == 'UNKNOWN'
    bpy.ops.bbe.set_cable_build_mode(mode='NORMAL')
    line = add_free(cables.POWER, (0,0,0), (0,31,0))
    route.flush(scene)
    assert len(lines(cables.POWER)) == 1
    # Refreshing metadata for the current build must preserve its explicit rule.
    scene.nms_main.deserialise_from_data({'BaseType': {'PersistentBaseTypes': base_type}}, False)
    assert route.mode(scene) == 'NORMAL'
    bpy.ops.bbe.set_cable_build_mode(mode='COLLISION_SAFE')
    assert len(lines(cables.POWER)) == 4
    check_lengths(cables.POWER)
scene.nms_main.new_file()
assert route.mode(scene) == 'UNKNOWN'
bpy.ops.bbe.set_cable_build_mode(mode='COLLISION_SAFE')
for row, kind in enumerate(cables.EDITABLE_LINES):
    line = add_free(kind, (0,0,row), (0,31,row))
    left, right = cables.endpoints(line)
    if kind == cables.BYTEBEAT:
        cables.set_bytebeat_width(line, 2.5)
    route.flush(scene)
    assert len(lines(kind)) == 4, (kind, len(lines(kind)), route.PENDING)
    check_lengths(kind)
    controls = [e for o in lines(kind) for e in cables.endpoints(o)]
    assert controls.count(left) == controls.count(right) == 1 and len(set(controls)) == 5
    if kind == cables.BYTEBEAT:
        assert all(abs(o.scale.y - 2.5) < .001 for o in lines(kind))
    right.location.y += 24
    c.view_layer.update()
    route.flush(scene)
    assert len(lines(kind)) == 6, (kind,len(lines(kind)))
    check_lengths(kind)

# Across, diagonally through, and along the source's up axis. A short
# over-limit run must leave the outgoing portal before the destination.
rotation = module('builder_v2').X_ROT_90
for delta in ((80,0,0), (0,-80,0), (30,24,-56), (0,0,80), (0,0,-80), (9.901,0,0)):
    start = Vector((2,3,4))
    end = start + Vector(delta)
    axis = Vector(delta).normalized()
    previous = start
    for incoming, outgoing in route.relay_frames(start, end, rotation):
        inlet, outlet = (frame @ cables.PORTAL_SOCKET for frame in (incoming, outgoing))
        for frame in (incoming, outgoing):
            assert (frame.col[1].xyz - Vector((0,0,1))).length < .00001, (delta, frame)
        assert (((inlet + outlet) * .5 - start).cross(axis)).length < .00003
        assert 0 < (inlet-previous).dot(axis) and (inlet-previous).length <= 9.9
        assert abs(inlet.z - outlet.z) < .00003
        assert (outlet-inlet).dot(axis) >= -.00001
        previous = outlet
    assert 0 < (end-previous).dot(axis) and (end-previous).length <= 9.9

srt = module('builder_v2')
p, q = [srt.add_part(route.RELAY, high_res=False, builder_object=builder).object for _ in range(2)]
p.location = (1,1,1)
q.location = (31,-20,4)
p.rotation_euler.z += .4
c.view_layer.update()
line = cables.connect(p, 'PORTAL_A', q, 'PORTAL_A', cables.TELEPORT, builder)
oute = cables.endpoints(line)
route.flush(scene)
wires = lines(cables.TELEPORT)
relays = [o for o in lines(route.RELAY) if o not in (p,q)]
assert len(wires) > 3 and len(relays) == 2*(len(wires)-1), (len(wires),len(relays))
assert all(obj['ObjectID'] == 'U_MINIPORTAL' for obj in relays)
targets = module('cable_targets')
assert bpy.ops.bbe.start_cable_connection('EXEC_DEFAULT', kind=cables.POWER) == {'FINISHED'}
visible_power = {name for name, key, kind, _ in targets.targets(c) if kind == cables.POWER and key == 'POWER_A'}
assert {obj.name for obj in relays} <= visible_power
targets.cancel(c)
for i in range(0,len(relays),2):
    a,b = relays[i:i+2]
    power_line = cables.connect(a, 'POWER_A', b, 'POWER_A', cables.POWER, builder)
    assert tuple(cables.attached_device(e) for e in cables.endpoints(power_line)) == (a, b)
    assert (a.location-b.location).length < .001
    assert abs(a.matrix_world.to_quaternion().rotation_difference(b.matrix_world.to_quaternion()).angle - math.pi) < .001
ends = [e for w in wires for e in cables.endpoints(w)]
assert set(oute).issubset(ends) and all(cables.attached_device(e) for e in ends)
origin, dest = (port.matrix_world.translation for port in oute)
axis = (dest - origin).normalized()
for a,b in zip(relays[::2],relays[1::2]):
    ports = [e.matrix_world.translation for e in ends if cables.attached_device(e) in (a,b)]
    assert len(ports) == 2
    assert ((sum(ports, Vector())*.5-origin).cross(axis)).length < .00003
check_lengths(cables.TELEPORT)
orientations = {o.name:o.matrix_world.to_quaternion() for o in lines(route.RELAY)}
q.location.z += 23
c.view_layer.update()
route.flush(scene)
check_lengths(cables.TELEPORT)
assert len(lines(route.RELAY)) > len(orientations)
for obj in lines(route.RELAY):
    if obj.name in orientations:
        assert abs(obj.matrix_world.to_quaternion().dot(orientations[obj.name])) > .99999
    assert (obj.matrix_world.col[1].xyz.normalized() - Vector((0,0,1))).length < .00001
    saved = builder.get_builder_object_from_bpy_object(obj).serialise()
    assert (Vector(saved['Up']).normalized() - Vector((0,1,0))).length < .00001
before = len(lines(cables.TELEPORT))
for obj in lines(route.RELAY):
    obj.location.x += 16
c.view_layer.update()
route.flush(scene)
assert len(lines(cables.TELEPORT)) == before
assert list(route.fractions(9.9)) == [] and len(list(route.fractions(9.901))) == 1
assert list(route.fractions(19.8)) == [.5]
records = scene.nms_main.serialise()
ids = {k:len(lines(k)) for k in (*cables.KINDS, route.RELAY)}
scene.nms_main.deserialise_from_data(records)
srt.deserialise_from_data(records)
c.view_layer.update()
route.flush(scene)
assert {k:len(lines(k)) for k in ids} == ids
for kind in cables.KINDS:
    check_lengths(kind)
for wire in lines(cables.TELEPORT):
    assert all(cables.attached_device(e) for e in cables.endpoints(wire))
q = lines(route.RELAY)[0]
bpy.ops.bbe.set_cable_build_mode(mode='NORMAL')
q.location.z += 40
c.view_layer.update()
route.flush(scene)
assert len(lines(cables.TELEPORT)) == before
with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / 'modes.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    assert route.mode(c.scene) == 'NORMAL'
print('PASS cable modes, segmentation, native export, width, relay pairing, stretch, whole-assembly move, persistence', flush=True)
