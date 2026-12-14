"""Shape Studio assembly tiles, native export and movable deformation centers."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module

shapes = module('shapes')
tiles = module('shape_tiles')
studio = module('shape_studio')
deform = module('shape_deform')
Group = module('group').Group
Preset = module('preset').Preset
builder = module('builder_v2')
context = bpy.context
area = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')

for dimension, axis in [('D2', 1), ('D3', 2)]:
    points = np.ones((5, 3))
    points[:, axis] = [-5, -2.5, 0, 2.5, 5]
    for field in ('pinch', 'bend', 'twist'):
        settings = SimpleNamespace(dimension=dimension, depth=10, height=10, pinch=0, bend=0, twist=0)
        setattr(settings, field, .5)
        legacy = deform.map_points(points, settings)
        setattr(settings, field + '_center', 50)
        np.testing.assert_allclose(deform.map_points(points, settings), legacy)
        setattr(settings, field + '_center', 75)
        shifted = deform.map_points(points, settings)
        assert not np.allclose(legacy, shifted)
        if field == 'pinch':
            np.testing.assert_allclose(shifted[[0, 3, 4], 0], [1, .5, 1])
        else:
            np.testing.assert_allclose(shifted[3], points[3])

with context.temp_override(area=area, region=region):
    s = context.scene.bbe_shape
    s.shell = 'PROLATE'
    s.detail = 1
    root = shapes.build(context, new=True)
    parts = [builder.add_part('CUBEFLOOR', build_rigs=False).object for _ in range(2)]
    parts[1].location.x = 2
    context.view_layer.update()
    group = Group.group_objects(parts)
    context.view_layer.update()
    original = Group.serialise(group)
    assert tiles.owner(group) == group
    tile = tiles.snapshot(context, obj=group)
    shapes.replace_part(context, root, '', tile=tile)
    assert Group.serialise(group) == original
    used = shapes.shape_parts(root)
    assert len(used) > 1 and len({p['GroupID'] for p in used}) == len(used)
    assert all(len(Group.serialise(p)) == 2 for p in used)
    root.bbe_shape.pinch = .35
    gesture = studio.Gesture(root, 'pinch_center')
    gesture.preview(72)
    gesture.commit()
    shapes.build(context, owner=root)
    count = len(shapes.shape_parts(root))
    assert len(context.scene.nms_main.serialise(objects_only=True)) == 2 * count + 2
    prefab = QA / 'tmp' / 'shape-tile-fixture.json'
    prefab.write_text(json.dumps({'BaseVersion': 5, 'Objects': original}), encoding='utf8')
    with patch.object(Preset, 'get_presets', return_value={'Test assembly': str(prefab)}):
        placed = builder.BUILDER.add_preset('Test assembly').control
        context.view_layer.update()
        child = next(obj for obj in placed.children_recursive if obj.get('ObjectID'))
        assert tiles.owner(child) == placed
        viewport_tile = tiles.snapshot(context, obj=tiles.owner(child))
        assert viewport_tile['part_count'] == 2 and child.parent == placed
        shapes.replace_part(context, root, '', tile=viewport_tile)
        bpy.data.batch_remove([*placed.children_recursive, placed])
        assert bpy.ops.bbe.apply_shape_pick(owner=root.name, part='Test assembly', prefab=True) == {'FINISHED'}
    assert root.bbe_shape.tile_source['bbe_tile_label'] == 'Test assembly'
    reference = root.bbe_shape.tile_source
    physical = Group.serialise(reference)
    np.testing.assert_allclose(np.subtract(physical[0]['Position'], physical[1]['Position']),
                               np.subtract(original[0]['Position'], original[1]['Position']), atol=1e-5)
    for first, second in zip(physical, original):
        for key in ['Up', 'At']:
            np.testing.assert_allclose(first[key], second[key], atol=1e-5)
    name = root.name
    saved = str(QA / 'tmp' / 'shape-tile-roundtrip.blend')
    bpy.ops.wm.save_as_mainfile(filepath=saved)

bpy.ops.wm.open_mainfile(filepath=saved)
root = bpy.data.objects[name]
assert root.bbe_shape.pinch_center == 72
assert root.bbe_shape.tile_source['part_count'] == 2
shapes.build(context, owner=root)
assert len(context.scene.nms_main.serialise(objects_only=True)) == len(shapes.shape_parts(root)) * 2 + 2
shapes.replace_part(context, root, 'CUBEFLOOR')
assert root.bbe_shape.tile_source is None
assert len(context.scene.nms_main.serialise(objects_only=True)) == len(shapes.shape_parts(root)) + 2
print('PASS: assembly tiles, prefab orientation, native export, center controls and .blend round trip', flush=True)
