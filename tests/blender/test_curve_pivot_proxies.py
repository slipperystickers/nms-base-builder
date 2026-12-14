"""Curve-only display origins must survive quality switches and native socket queries."""
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from test_support import addon, module, report

builder = module('builder_v2')
pivot = module('utils.curve_pivot')
studio = module('curve_studio')
tools = module('curve_tools')
curve = module('utils.curve')
quality = module('tools_menu.base_builder_menu_operators')
cables = module('cable_connections')
ctx = bpy.context
ctx.scene.nms_main.new_file()

seed = builder.add_part('SPHERESHAPE', high_res=True).object
guide = tools.new_curve(ctx, 'HELIX')
studio.choose(ctx, [seed, guide])
ctx.scene.nms_build_tool.duplicate_along_curve(8)
ctx.view_layer.update()
copies = curve.get_all_curve_children(guide)
assert len(copies) == 8
before = addon.BUILDER.serialise(for_save=True)['Objects']
assert all(pivot.CURVE_OFFSET in c.data for c in copies)
for detailed in (False, True, False, True):
    quality._switch_scene_proxies(ctx, detailed, show_progress=False)
    ctx.view_layer.update()
    assert all(pivot.CURVE_OFFSET in c.data for c in copies)
    assert pivot.CURVE_OFFSET not in seed.data
    assert len({c.data.as_pointer() for c in copies}) == 1
    assert seed.data != copies[0].data
    now = addon.BUILDER.serialise(for_save=True)['Objects']
    assert len(now) == len(before)
    for old, record in zip(before, now):
        for key in old:
            if key in {'At','Up','Position'}:
                assert (Vector(old[key]) - Vector(record[key])).length < 1e-5
            else:
                assert old[key] == record[key]

def change_origin(obj):
    # Use an exact offset even when the artwork's native origin is already at center.
    world = obj.matrix_world.copy()
    obj.data = pivot.shifted_mesh(obj.data, Vector((.5, 1.75, -.6)), None)
    obj.matrix_world = pivot.centered_matrix(obj, world)

for name, source_id, target_id in [('base_snapping', 'W_FLOOR', 'W_FLOOR'),
                                   ('corvette_snapping', 'B_WNG_A', 'B_HAB_D')]:
    engine = module(name)
    src = builder.add_part(source_id, high_res=False).object
    dst = builder.add_part(target_id, high_res=False).object
    dst.location = (4, 7, 9)
    ctx.view_layer.update()
    before = engine.options(src, dst)
    assert before, (source_id, target_id)
    change_origin(src)
    change_origin(dst)
    ctx.view_layer.update()
    after = engine.options(src, dst)
    assert len(after) == len(before)
    for a, b in zip(before, after):
        assert a[:2] == b[:2]
        assert (a[2] - b[2]).length < 1e-5
        delta = a[3] - pivot.canonical_matrix(src, b[3])
        assert max(abs(v) for row in delta for v in row) < 1e-5

obj = builder.add_part('U_MINIPORTAL', high_res=False).object
ctx.view_layer.update()
before = {kind: cables.sockets(obj, kind) for kind in (cables.POWER, cables.TELEPORT)}
assert all(before.values())
change_origin(obj)
ctx.view_layer.update()
for kind, points in before.items():
    now = cables.sockets(obj, kind)
    for key, location in points.items():
        assert (now[key] - location).length < 1e-5
# A pre-existing cable stores the old socket offset in its location drivers.
# Changing the pivot must update only already-bound endpoints on those devices.
device = builder.add_part('U_MINIPORTAL', high_res=True).object
control = cables.make_control(builder.BUILDER, 'Bound test endpoint', cables.POWER)
free = cables.make_control(builder.BUILDER, 'Free test endpoint', cables.POWER)
cables.bind(control, device, 'POWER_A', cables.POWER)
ctx.view_layer.update()
original = control.matrix_world.translation.copy()
change_origin(device)
ctx.view_layer.update()
assert (control.matrix_world.translation - original).length > .1
assert cables.rebind_centered_devices([device]) == 1
ctx.view_layer.update()
assert (control.matrix_world.translation - original).length < 1e-5
assert cables.attached_device(control) == device and cables.free_control(free)
report('curve_pivot_proxies', {'switches': 4, 'followers': 8, 'sockets': True})
