"""Restore a trimmed 3D shell with its current tile, even after native Delete."""
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

shapes = module('shapes')
pieces = module('shape_pieces')
faces = module('shape_faces')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def pose(root):
    ctx.view_layer.update()
    return {p[shapes.INDEX]: np.array(p.matrix_world) for p in shapes.shape_parts(root)}


def check(expected, actual):
    for slot, matrix in expected.items():
        np.testing.assert_allclose(actual[slot], matrix, atol=2e-5)


def repopulate():
    return bpy.ops.bbe.shape_action(action='RESTORE_PIECES')


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, 'PROLATE')
    shapes.use_id(s, 'CUBEFLOOR')
    s.size, s.detail, s.fit, s.fill_gaps = .9, 2, True, True
    root = shapes.build(ctx, new=True)
    other = shapes.build(ctx, new=True)
    other_pose = pose(other)
    root.location.x += 5
    root.rotation_euler.y += .6
    shapes.choose(ctx, shapes.shape_parts(root)[::8])
    assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT') == {'FINISHED'}
    saved = root[pieces.KEY]
    shapes.replace_part(ctx, root, 'STORAGEPANEL', 139)
    assert root[pieces.KEY] == saved
    kept = shapes.shape_parts(root)
    kept[0].location.z += .03
    kept[1].rotation_euler.x += .2
    before = pose(root)
    # A failed build must leave the cutouts available for another try.
    slot = kept[0][shapes.INDEX]
    kept[0][shapes.INDEX] = kept[1][shapes.INDEX]
    shapes.choose(ctx, [kept[2]])
    assert repopulate() == {'CANCELLED'}
    assert root[pieces.KEY] == saved
    kept[0][shapes.INDEX] = slot

    assert repopulate() == {'FINISHED'}
    full = pose(root)
    assert pieces.KEY not in root and len(full) > len(before)
    assert len(full) == len(shapes.shape_parts(root)) == root['bbe_shape_count']
    assert all(p.get('ObjectID') == 'STORAGEPANEL' and int(p['UserData']) == 139
               for p in shapes.shape_parts(root))
    check(before, full)
    check(other_pose, pose(other))

    # Blender's own delete bypasses the BBE opening records.
    shapes.choose(ctx, shapes.shape_parts(root)[3::5])
    assert bpy.ops.object.delete(use_global=False) == {'FINISHED'}
    assert pieces.KEY not in root and len(pose(root)) < len(full)
    shapes.choose(ctx, [kept[0]])
    assert repopulate() == {'FINISHED'}
    check(full, pose(root))
    assert repopulate() == {'FINISHED'}
    assert len(shapes.shape_parts(root)) == len(full)

    # A disabled shell face has a separate control and must stay disabled.
    shapes.set_preset(s, 'BOX')
    box = shapes.build(ctx, new=True)
    faces.apply_faces(ctx, box, {'Bottom'})
    expected = pose(box)
    shapes.choose(ctx, [shapes.shape_parts(box)[0]])
    assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT') == {'FINISHED'}
    assert repopulate() == {'FINISHED'}
    assert box.get('bbe_shape_excluded') == 'Bottom'
    assert set(pose(box)) == set(expected)
    check(expected, pose(box))

report('shape_repopulate', dict(trimmed=len(before), full=len(full), native=True, excluded=True, rollback=True))
