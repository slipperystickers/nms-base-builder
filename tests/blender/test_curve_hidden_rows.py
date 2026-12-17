"""Verify stale path and disabled collection recovery without touching other rows."""
import sys
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA
from curve_test_support import finish_curve_load

tools, studio, curve, builder, links, guard = map(module, (
    "curve_tools", "curve_studio", "utils.curve", "builder_v2", "curve_links", "undo_guard"))
ctx = bpy.context
finish_curve_load()
ctx.scene.nms_main.new_file()


def make_row():
    guide = tools.new_curve(ctx, "ARC")
    guide.location = (104., 25., 10.)
    guide.rotation_euler = (.12, .68, -2.5)
    seed = builder.add_part("W_FLOOR", high_res=False).object
    studio.choose(ctx, [guide, seed])
    ctx.scene.nms_build_tool.duplicate_along_curve(6)
    ctx.view_layer.update()
    row = curve.get_all_curve_children(guide)
    assert len(row) == 6 and all(o.visible_get() for o in row)
    return guide, row


def poses(row):
    ctx.view_layer.update()
    return np.array([np.asarray(obj.matrix_world) for obj in row])


def verify(row, desired):
    np.testing.assert_allclose(poses(row), desired, atol=2e-4, rtol=0.)


def reconnect(row):
    studio.choose(ctx, [row[1]])
    assert bpy.ops.bbe.reconnect_curve() == {"FINISHED"}
    ctx.view_layer.update()
    guide = ctx.active_object
    assert curve.get_all_curve_children(guide) == row
    assert all(curve.follows_guide(obj, guide) for obj in row)
    return guide


# A second scene may already own the exact global collection name.
other = bpy.data.scenes.new("Separate base")
foreign = bpy.data.collections.new("Linked Curve Objects")
other.collection.children.link(foreign)
guide, row = make_row()
original = poses(row)
assert not foreign.objects
guide.scale.x *= -1.
ctx.view_layer.update()
assert all(min(map(abs, obj.matrix_world.to_scale())) > .99 for obj in row)
guide.scale.x *= -1.
verify(row, original)
print("PASS scene-local collection and reflected row size")

# Older files could have a valid-looking Follow Path that evaluated at zero,
# a stale guide name, and a disabled copy collection.
source = row[0].users_collection[0]
unrelated = bpy.data.objects.new("Keep hidden", None)
source.objects.link(unrelated)
source.hide_viewport = True
guide_name = guide.name
row_names = [obj.name for obj in row]
filename = str(QA / "hidden-curve-row.blend")
with patch.object(guard, "curve_tracking_ready", return_value=False):
    guide.data.use_path = False
    for obj in row:
        obj[links.PARENT] = "Previously named guide"
    ctx.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=filename)
bpy.ops.wm.open_mainfile(filepath=filename)
finish_curve_load()
guide = ctx.scene.objects[guide_name]
row = [ctx.scene.objects[n] for n in row_names]
unrelated = ctx.scene.objects["Keep hidden"]
assert guide.data.use_path
assert all(links.parent_name(obj) == guide.name for obj in row)
studio.choose(ctx, [guide])
assert bpy.ops.bbe.studio_action(action="CHILDREN") == {"FINISHED"}
assert set(ctx.selected_objects) == set(row)
verify(row, original)
assert not unrelated.visible_get() and unrelated.users_collection[0].hide_viewport
print("PASS Edit children restores this row from a disabled collection after reload")

# A disabled collection prevents evaluation even though Blender still returns
# valid matrix_world values. Move while another object is active, then detach.
studio.choose(ctx, [])
source = row[0].users_collection[0]
ctx.view_layer.layer_collection.children[source.name].exclude = True
ctx.view_layer.update()
guide.location.z += 10.
expected = original.copy()
expected[:, 2, 3] += 10.
ctx.view_layer.update()
assert not row[0].visible_get()
studio.choose(ctx, [guide])
assert bpy.ops.object.nms_curve_break_apart() == {"FINISHED"}
verify(row, expected)
assert all(not obj.constraints and obj.parent is None and obj.visible_get() for obj in row)
assert ctx.view_layer.layer_collection.children[source.name].exclude
guide = reconnect(row)
verify(row, expected)
assert all(obj.visible_get() for obj in row) and not unrelated.visible_get()
print("PASS hidden copies follow the final guide position through Detach and Reconnect")

# Native Delete also needs fresh recovery poses and no duplicates, even when
# both of the earlier managed destinations have been disabled.
row[0].users_collection[0].hide_viewport = True
bpy.data.collections["Unlinked Curve Objects"].hide_viewport = True
guide["parent_selected"] = True
ctx.view_layer.update()
assert all(not obj.visible_get() for obj in row)
guide.location.y += 60.
expected[:, 1, 3] += 60.
ctx.view_layer.update()
assert bpy.ops.object.delete() == {"FINISHED"}
verify(row, expected)
assert all(obj.visible_get() and not obj.constraints for obj in row)
guide = reconnect(row)
verify(row, expected)
assert not unrelated.visible_get()
print("PASS moving a disabled row, native Delete and Reconnect")

# Intentional per-object visibility is independent of the collection. Hide
# Curves must leave all visible copies in place, including when detached via one.
row[-1].hide_viewport = True
studio.choose(ctx, [row[1]])
ctx.view_layer.update()
assert bpy.ops.bbe.curve_visibility() == {"FINISHED"}
ctx.view_layer.update()
assert guide.hide_viewport and all(obj.visible_get() for obj in row[:-1])
guide.location += Vector((1., 2., 3.))
expected[:, :3, 3] += (1., 2., 3.)
ctx.view_layer.update()
assert bpy.ops.bbe.studio_action(action='DETACH') == {"FINISHED"}
assert row[-1].hide_viewport and not unrelated.visible_get()
row[-1].hide_viewport = False
verify(row, expected)
assert not any(obj.constraints or obj.parent for obj in row)
print("PASS Detach from a single part while guides hidden, retaining individual visibility")
