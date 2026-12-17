"""A saved viewport filter and hand-organized, mirrored rows must stay editable."""
import sys
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA
from curve_test_support import finish_curve_load

ctx = bpy.context
tools, studio, curve, links, guard, builder = map(module, (
    'curve_tools', 'curve_studio', 'utils.curve', 'curve_links', 'undo_guard', 'builder_v2'))
finish_curve_load()
ctx.scene.nms_main.new_file()
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
space = area.spaces.active

with ctx.temp_override(area=area, region=region):
    space.show_object_viewport_curve = False
    space.show_object_select_camera = False
    assert bpy.ops.bbe.curve_add(kind='CIRCLE') == {'FINISHED'}
    guide = ctx.active_object
    assert space.show_object_viewport_curve and guide.visible_get(viewport=space)
    assert not space.show_object_select_camera
    space.show_object_viewport_curve = False
    # One click must restore a saved type filter without hiding the row instead.
    assert bpy.ops.bbe.curve_visibility() == {'FINISHED'}
    assert space.show_object_viewport_curve and not guide.hide_viewport
    assert not ctx.scene.get('bbe_guides_hidden')
    assert bpy.ops.bbe.curve_visibility() == {'FINISHED'}
    assert guide.hide_viewport
    space.show_object_viewport_curve = False
    assert bpy.ops.bbe.curve_visibility() == {'FINISHED'}
    assert space.show_object_viewport_curve and not guide.hide_viewport
    space.show_object_select_camera = True
print('PASS new curve and Show curves with saved viewport filters')

def create_row(guide):
    seed = builder.add_part('W_FLOOR', high_res=False).object
    studio.choose(ctx, [guide, seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(6)
    ctx.view_layer.update()
    return curve.get_all_curve_children(guide)


def poses(parts):
    ctx.view_layer.update()
    return np.array([np.asarray(o.matrix_world) for o in parts])


row = create_row(guide)
other = tools.new_curve(ctx, 'LINE')
ordinary = create_row(other)
custom = bpy.data.collections.new('Leg')
ctx.scene.collection.children.link(custom)
managed = row[0].users_collection[0]
# Reproduce a legacy mirror saved in reverse order with stale names and scale.
with patch.object(guard, 'curve_tracking_ready', return_value=False):
    for part in reversed(row):
        custom.objects.link(part)
        managed.objects.unlink(part)
        part.pop(links.SLOT, None)
        part[links.PARENT] = other.name
    guide[links.GUIDE] = other[links.GUIDE]
    guide.scale *= .75
    studio.choose(ctx, [])
    start = poses(row)
    filename = str(QA / 'organized-curves.blend')
    names = [o.name for o in row]
    guide_name, other_name = guide.name, other.name
    bpy.ops.wm.save_as_mainfile(filepath=filename)

bpy.ops.wm.open_mainfile(filepath=filename)
finish_curve_load()
guide, other = (ctx.scene.objects[n] for n in (guide_name, other_name))
row = [ctx.scene.objects[n] for n in names]
custom = bpy.data.collections['Leg']
assert guide[links.GUIDE] != other[links.GUIDE]
assert curve.get_all_curve_children(guide) == row == curve.get_curve_children_map()[guide.name]
np.testing.assert_allclose(poses(row), start, atol=2e-4, rtol=0.)
print('PASS custom collection and stale mirrored links survive load')

# Adding to a second collection must neither duplicate a copy nor reorder the row.
extra = bpy.data.collections.new('Detail')
ctx.scene.collection.children.link(extra)
extra.objects.link(row[1])
extra.objects.link(row[2])
custom.objects.unlink(row[2])
unrelated = bpy.data.objects.new('Unrelated', None)
extra.objects.link(unrelated)
unrelated[links.PARENT] = guide.name
unrelated.constraints.new('LIMIT_SCALE')
assert curve.get_all_curve_children(guide) == row == curve.get_curve_children_map()[guide.name]
grown = curve.duplicate_along_curve(None, guide, 7)
assert len(grown) == 7 and grown[:-1] == row and custom in grown[-1].users_collection
assert curve.duplicate_along_curve(None, guide, 6) == row
assert unrelated.name in ctx.scene.objects
owners = [set(o.users_collection) for o in row]
expected = poses(row)
studio.choose(ctx, [row[0]])
assert bpy.ops.bbe.studio_action(action='DETACH') == {'FINISHED'}
assert [set(o.users_collection) for o in row] == owners
np.testing.assert_allclose(poses(row), expected, atol=2e-4, rtol=0.)
studio.choose(ctx, [row[0]])
assert bpy.ops.bbe.reconnect_curve() == {'FINISHED'}
assert [set(o.users_collection) for o in row] == owners
assert curve.get_all_curve_children(ctx.active_object) == row
np.testing.assert_allclose(poses(row), expected, atol=2e-4, rtol=0.)
print('PASS mixed collections, grow/shrink, detach and reconnect')
