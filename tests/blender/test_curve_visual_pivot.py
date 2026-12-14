"""Rotate and export a curved array of spheres with off-center game pivots."""
from pathlib import Path
import math
import sys
from unittest.mock import patch

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, addon, module, report

curve = module('utils.curve')
tools = module('curve_tools')
studio = module('curve_studio')
builder = module('builder_v2')
pivot = module('utils.mirror_pivot')
curve_pivot = module('utils.curve_pivot')
ctx = bpy.context


def visual_center(obj):
    local_center = sum((Vector(corner) for corner in obj.bound_box), Vector()) / 8
    return obj.matrix_world @ local_center


def max_drift(before, objects):
    ctx.view_layer.update()
    return max((visual_center(obj) - center).length for center, obj in zip(before, objects))


def spin(objects):
    area = next(area for area in ctx.screen.areas if area.type == 'VIEW_3D')
    region = next(region for region in area.regions if region.type == 'WINDOW')
    before = [visual_center(obj) for obj in objects]
    rotations = [obj.matrix_world.to_quaternion() for obj in objects]
    with ctx.temp_override(area=area, region=region):
        assert bpy.ops.transform.rotate(value=math.pi/2, orient_type='LOCAL', orient_axis='X',
                                        constraint_axis=(True, False, False)) == {'FINISHED'}
    native_drift = max_drift(before, objects)
    assert all(r.rotation_difference(o.matrix_world.to_quaternion()).angle > 1 for r, o in zip(rotations, objects))
    before = [visual_center(obj) for obj in objects]
    assert studio.apply_transform(ctx, 'ROTATE', math.pi/2, 'X') == {'FINISHED'}
    studio_drift = max_drift(before, objects)
    print("Sphere center drift after native / Studio rotation:", native_drift, studio_drift, flush=True)
    assert native_drift < 1e-4 and studio_drift < 1e-4, (native_drift, studio_drift)
    return native_drift, studio_drift


def compare_records(a, b):
    assert len(a) == len(b)
    for rec, expected in zip(a, b):
        assert rec.keys() == expected.keys()
        for key in rec:
            if key in {'Position', 'Up', 'At'}:
                assert (Vector(rec[key]) - Vector(expected[key])).length < 1e-4
            else:
                assert rec[key] == expected[key]


def measure_array(high_res):
    ctx.scene.nms_main.new_file()
    seed = builder.add_part('SPHERESHAPE', high_res=high_res).object
    original_vertices = [v.co.copy() for v in seed.data.vertices]
    seed.scale = (0.75,) * 3
    ctx.view_layer.update()
    guide = tools.new_curve(ctx, 'HELIX')
    props = guide.bbe_curve
    props.height, props.radius, props.turns = 23.86, 1.26, 5.55
    props.bend_enabled, props.bend_start, props.bend_radius = True, 55, 2.5
    studio.choose(ctx, [guide, seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(12)
    studio.select_children(ctx, guide)
    ctx.view_layer.update()
    objects = curve.get_all_curve_children(guide)
    assert len(objects) == 12
    assert all(v.co == original for v, original in zip(seed.data.vertices, original_vertices))
    assert ctx.scene.tool_settings.transform_pivot_point == 'INDIVIDUAL_ORIGINS'
    measurement = spin(objects)
    before_rescale = [visual_center(obj) for obj in objects]
    assert studio.apply_transform(ctx, 'SCALE', (1.25,) * 3) == {'FINISHED'}
    assert max_drift(before_rescale, objects) < 1e-4
    assert len({obj.data.as_pointer() for obj in objects}) == 1
    # Reconstruct each native record using the unchanged seed mesh. The
    # in-game transform must restore every visible vertex, including the
    # translation between the game model's origin and the new visual pivot.
    sources = []
    records = addon.BUILDER.serialise(for_save=True, sources=sources)['Objects']
    assert len(records) == len(objects) + 1
    max_error = 0
    for record, (obj, _) in zip(records, sources):
        assert record['ObjectID'] == '^SPHERESHAPE'
        restored = pivot.display_matrix(builder.deserialise_matrix_world(record), 'SPHERESHAPE')
        for v, local in zip(obj.data.vertices, original_vertices):
            error = ((restored @ local) - (obj.matrix_world @ v.co)).length
            max_error = max(max_error, error)
    assert max_error < 1e-4, max_error
    before_detach = [visual_center(obj) for obj in objects]
    curve.apply_curve_transforms_and_detach(guide)
    assert max_drift(before_detach, objects) < 1e-4
    compare_records(addon.BUILDER.serialise(for_save=True)['Objects'], records)
    fixture = str(QA / 'detached-curve-spheres.blend')
    bpy.ops.wm.save_as_mainfile(filepath=fixture)
    bpy.ops.wm.open_mainfile(filepath=fixture)
    compare_records(addon.BUILDER.serialise(for_save=True)['Objects'], records)
    return (*measurement, max_error)


def measure_group():
    ctx.scene.nms_main.new_file()
    a, b = [builder.add_part('SPHERESHAPE', high_res=False).object for _ in range(2)]
    # Offset geometry inside a seed grouped around its active part.
    local = [v.co.copy() for v in a.data.vertices]
    a.location, b.location = (6, -1, 0), (9, 2, 0)
    guide = tools.new_curve(ctx, 'HELIX')
    studio.choose(ctx, [a, b, guide])
    ctx.scene.nms_build_tool.duplicate_along_curve(4)
    studio.select_children(ctx, guide)
    ctx.view_layer.update()
    copies = curve.get_all_curve_children(guide)
    spin(copies)
    # Group display vertices and cached native placements must move together.
    group = module('group').Group
    worst = 0
    for obj in copies:
        vertices = [obj.matrix_world @ v.co for v in obj.data.vertices]
        tree = KDTree(len(vertices))
        for index, point in enumerate(vertices):
            tree.insert(point, index)
        tree.balance()
        records = group.serialise(obj, read_only=True)
        assert len(records) == 2 and len(vertices) == 2 * len(local)
        for record in records:
            restored = builder.deserialise_matrix_world(record)
            worst = max(worst, max(tree.find(restored @ v)[2] for v in local))
    assert worst < 1e-4, worst
    return worst


def legacy_centering():
    # Emulate a saved array made before centered followers existed.
    ctx.scene.nms_main.new_file()
    seed = builder.add_part('SPHERESHAPE', high_res=False).object
    guide = tools.new_curve(ctx, 'HELIX')
    studio.choose(ctx, [guide, seed])
    with patch.object(curve_pivot, 'eligible', return_value=False):
        ctx.scene.nms_build_tool.duplicate_along_curve(4)
    ctx.view_layer.update()
    copies = curve.get_all_curve_children(guide)
    before = [obj.matrix_world.translation.copy() for obj in copies]
    assert max_drift(before, copies) > .5
    assert bpy.ops.bbe.studio_action(action='CENTER_ON_PATH') == {'FINISHED'}
    assert max_drift(before, copies) < 1e-4
    # Calling the action twice must leave both geometry and export unchanged.
    records = addon.BUILDER.serialise(for_save=True)['Objects']
    bpy.ops.bbe.studio_action(action='CENTER_ON_PATH')
    compare_records(addon.BUILDER.serialise(for_save=True)['Objects'], records)



def panel_pivot_does_not_drift():
    ctx.scene.nms_main.new_file()
    obj = builder.add_part('STORAGEPANEL', high_res=False).object
    pivot.ensure_object(obj)
    obj.data = curve_pivot.shifted_mesh(obj.data, Vector((.1, .2, .03)), {})
    ctx.view_layer.update()
    before = addon.BUILDER.serialise(for_save=True)['Objects']
    offset = curve_pivot.native_local_offset(obj).copy()
    for _ in range(32):
        assert (curve_pivot.native_local_offset(obj) - offset).length < 1e-6
    compare_records(addon.BUILDER.serialise(for_save=True)['Objects'], before)


panel_pivot_does_not_drift()

legacy_centering()
report('curve_visual_pivot', {'proxy': measure_array(False), 'detailed': measure_array(True),
                               'grouped': measure_group()})

