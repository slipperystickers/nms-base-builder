"""Restore, edit, and repopulate sculpted shells with real native parts."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, addon, module

bl = module('shape_blanks')
surface = module('shape_surface')
shapes = module('shapes')
copies = module('shape_copies')
ctx = bpy.context
ctx.scene.nms_main.new_file()


def world(obj, points=None):
    if points is None:
        points = surface.positions(obj.data)
    m = obj.matrix_world
    return points @ np.asarray(m.to_3x3()).T + np.asarray(m.translation)


def exported():
    ctx.view_layer.update()
    return addon.BUILDER.serialise(for_save=True)['Objects']


def save_load(obj):
    name = obj.name
    path = str(QA/'tmp'/'restore-blank.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    return ctx.scene.objects[name]


def restore(root):
    parts = shapes.shape_parts(root)
    shapes.choose(ctx, [parts[-1]])
    assert bpy.ops.bbe.depopulate_shape() == {'FINISHED'}
    obj = bl.active(ctx)
    assert obj and ctx.selected_objects == [obj] and obj.bbe_shape.studio_tab == 'HOME'
    assert not obj.get(shapes.ROOT)
    return obj


sphere = bl.create(ctx, 'OBLATE')
sphere.location = (2, 5, -7)
sphere.scale = (.8, 1.2, 1)
sphere.rotation_euler = (.3, .7, 0)
sphere.bbe_shape.sculpt_count = 120
ctx.view_layer.update()
before = world(sphere)
root = bl.populate(ctx)
assert len(exported()) > 10
# Older files retained the starter count after a size-based refill.
root.bbe_shape.sculpt_count = 320
root.bbe_shape.size = .5
shapes.build(ctx, owner=root, reflow=True)
stored = json.loads(root[surface.KEY])
expected_count = stored['density_count'] * 4
root = save_load(root)
restored = restore(root)
assert not exported()
np.testing.assert_allclose(world(restored), before, atol=1e-5)
assert restored[bl.BLANK] == 'OBLATE' and restored.bbe_shape.sculpt_count == expected_count
print('PASS saved blank restoration, pose and export', flush=True)

restored.location = (0, 0, 0)
other = bl.create(ctx, 'SPHERE')
other.location = (1, 0, 0)
bl._focus(ctx, [restored, other])
merged = bl.merge(ctx)
merged.rotation_euler.y = .22
merged.location.z = 3
root = bl.populate(ctx)
surface.begin(ctx, root)
sculpt = surface.control(root)
points = surface.positions(sculpt.data)
points[:, 0] += .2 * np.exp(-points[:, 2]**2)
surface.put(sculpt.data, points)
root.bbe_shape.sculpt_count = 144
surface.preview(ctx, root)
surface.apply(ctx, root)
root.bbe_shape.turn.z = .1
root.bbe_shape.width *= 1.1
root.rotation_euler.x += .42
shapes.build(ctx, owner=root)
root = save_load(root)
sculpt = surface.control(root)
expected = world(sculpt, surface.transport(surface.positions(sculpt.data),
                 json.loads(sculpt['settings']), root.bbe_shape))
parts = shapes.shape_parts(root)
clone, cloned = copies.clone(root, parts)
copies.mirror(clone, cloned, "X", Vector(), addon.BUILDER, set())
ctx.view_layer.update()
marker = bpy.data.objects.new('Decoration', None)
ctx.collection.objects.link(marker)
marker.parent = parts[-1]
marker.location = (1, 2, 3)
ctx.view_layer.update()
pose = marker.matrix_world.copy()
restored = restore(root)
np.testing.assert_allclose(world(restored), expected, atol=2e-5)
assert abs(restored.bbe_shape.turn.z - .1) < 1.e-5
assert restored.bbe_shape.sculpt_count == 144
np.testing.assert_allclose(marker.matrix_world, pose, atol=1e-5)
assert len(exported()) == len(cloned)
assert surface.control(clone) and clone[bl.SOURCES]['0']['source']
assert len(restored[bl.SOURCES]) == 2
restored.data.vertices[0].co.x += .01
latest = world(restored)
root = bl.populate(ctx)
assert abs(root.bbe_shape.turn.z - .1) < 1.e-5
assert len(exported()) == len(cloned) + len(shapes.shape_parts(root))
restored = restore(root)
np.testing.assert_allclose(world(restored), latest, atol=2.e-5)
assert len(bl.unmerge(ctx)) == 2
print('PASS current sculpt, resize, duplicate independence, attachments, repopulate, unmerge', flush=True)

expected[:, 0] *= -1
mirrored = restore(clone)
np.testing.assert_allclose(world(mirrored), expected, atol=2.e-5)
clone = bl.populate(ctx)
cloned = shapes.shape_parts(clone)
control = surface.control(clone)
surface.erase([control])
before = set(bpy.data.objects), set(bpy.data.meshes)
assert bpy.ops.bbe.depopulate_shape() == {'CANCELLED'}
assert (set(bpy.data.objects), set(bpy.data.meshes)) == before
assert len(exported()) == len(cloned)
print('PASS missing control keeps all game pieces', flush=True)

ctx.scene.nms_main.new_file()
s = ctx.scene.bbe_shape
s.dimension = 'D3'
shapes.set_preset(s, 'CYLINDER')
root = shapes.build(ctx, new=True)
restored = restore(root)
assert not exported() and restored[bl.BLANK] == 'CYLINDER'
print('PASS ordinary shell can return to blank', flush=True)