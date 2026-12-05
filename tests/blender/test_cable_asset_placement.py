"""Exercise ordinary browser placement from stretched spans and loose endpoints."""
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module

cables = module('cable_connections')
builder = module('builder_v2')
select = module('utils.blend_utils').select
browser = module('tools.asset_browser_operators').asset_browser_utils
ctx = bpy.context


def place(target, part_id, auto_snap=True):
    select(target)
    with patch.object(browser, 'auto_snap_enabled', return_value=auto_snap):
        result = bpy.ops.object.nms_asset_browser_object_selected(object_id=part_id)
    assert result == {'FINISHED'}, result
    ctx.view_layer.update()
    obj = ctx.view_layer.objects.active
    assert obj['ObjectID'] == part_id
    assert (obj.matrix_world.to_scale() - Vector((1, 1, 1))).length < 1e-5
    return obj


for kind, part_id in ((cables.POWER, 'U_SOLAR_S'), (cables.SUPPLY, 'U_SILO_S'),
                      (cables.BYTEBEAT, 'BYTEBEAT'), (cables.TELEPORT, 'U_MINIPORTAL')):
    ctx.scene.nms_main.new_file()
    source = builder.add_part(part_id, high_res=False).object
    start_key = next(iter(cables.local_sockets(source, kind)))
    end = cables.junction(addon.BUILDER, kind, (11, 3, 7))
    ctx.view_layer.update()
    wire = cables.connect(source, start_key, end, 'ENDPOINT', kind, addon.BUILDER)
    ctx.view_layer.update()
    assert wire.matrix_world.to_scale().z > 2
    before = end.matrix_world.translation.copy()
    place(wire, part_id, auto_snap=False)
    assert cables.free_control(end)
    place(wire, 'F_WALL')
    assert cables.free_control(end)
    device = place(end if kind == cables.BYTEBEAT else wire, part_id)
    assert cables.attached_device(end) == device
    assert (device.matrix_world.to_quaternion().rotation_difference(builder.X_ROT_90.to_quaternion()).angle < 1e-4)
    assert (cables.sockets(device, kind)[end['bbe_socket_key']] - before).length < 1e-4
    assert cables.attached_device(cables.endpoints(wire)[0]) == source
    device.location.x += 3
    ctx.view_layer.update()
    assert (end.matrix_world.translation - before - Vector((3, 0, 0))).length < 1e-4
    place(wire, part_id)
    assert cables.attached_device(end) == device

ctx.scene.nms_main.new_file()
a, b, c = (cables.junction(addon.BUILDER, cables.POWER, (x, 0, 0)) for x in (0, 10, 20))
ctx.view_layer.update()
left, right = (cables.connect(u, 'ENDPOINT', v, 'ENDPOINT', cables.POWER, addon.BUILDER)
               for u, v in ((a, b), (b, c)))
place(b, 'U_SOLAR_S')
assert cables.free_control(b)
panel = place(left, 'U_SOLAR_S')
assert cables.attached_device(a) == panel and cables.free_control(b)
panel.scale = (2, 2, 2)
ctx.view_layer.update()
assert (builder.placement_from_target('F_WALL', panel).to_scale() - Vector((2, 2, 2))).length < 1e-5
panel.scale = (1, 2, 4)
ctx.view_layer.update()
assert (builder.placement_from_target('F_WALL', panel).to_scale() - Vector((1, 1, 1))).length < 1e-5
print('CABLE ASSET PLACEMENT PASS', bpy.app.version_string)


# The explicit endpoint action also works with browser Auto-Snap disabled.
base_snap = module('base_snapping')
edit = module('cable_edit')
for pid, _, _ in edit.POWER_SOURCES:
    ctx.scene.nms_main.new_file()
    wire = cables.connect(None, None, None, None, cables.POWER, addon.BUILDER,
                          free_start=(0, 0, 0), free_end=(12, 5, 7))
    ctx.view_layer.update()
    first, end = cables.endpoints(wire)
    old = end.matrix_world.translation.copy()
    select(end)
    with patch.object(browser, 'auto_snap_enabled', return_value=False):
        assert bpy.ops.bbe.add_power_source(owner=end.name, source_type=pid) == {'FINISHED'}
    device = cables.attached_device(end)
    assert device is not None and device == ctx.active_object and cables.free_control(first)
    assert device['ObjectID'] == ('U_BATTERY_S' if pid == 'CUBOID_BATTERY' else pid)
    assert (device.matrix_world.to_scale() - Vector((1, 1, 1))).length < 1e-5
    assert (cables.sockets(device, cables.POWER)[end['bbe_socket_key']] - old).length < 1e-4
    if pid == 'CUBOID_BATTERY':
        room = ctx.scene.objects[device['snapped_to']]
        assert room['ObjectID'] == 'CUBEGLASS'
        assert any(max(abs(v - w) for row1, row2 in zip(option[3], device.matrix_world)
                       for v, w in zip(row1, row2)) < 1e-4 for option in base_snap.options(device, room))
        ids = [row['ObjectID'] for row in addon.BUILDER.serialise()['Objects']]
        assert sorted(ids) == sorted(['^U_POWERLINE', '^U_BATTERY_S', '^CUBEGLASS']), ids
    select(end)
    assert bpy.ops.bbe.add_power_source(owner=end.name, source_type=pid) == {'CANCELLED'}
print('POWER SOURCE CHOICES AND NATIVE ROOM SNAP PASS', bpy.app.version_string)
