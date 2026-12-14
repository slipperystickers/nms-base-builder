"""Regression for controller selection, mirror handedness, slider edits and independent copies."""
import sys
from pathlib import Path

import bpy
from mathutils import Matrix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes = module('shapes')
studio = module('shape_studio')
ctx = bpy.context
ctx.scene.nms_main.new_file()
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
# Round trips through Blender location/rotation/scale properties use float32.
TOL = 3e-5


def pose(root):
    return np.array([np.asarray(p.matrix_world) for p in shapes.shape_parts(root)])


def whole(root):
    parts = shapes.shape_parts(root)
    shapes.choose(ctx, [parts[0]])
    assert shapes.selected_root(ctx) == root
    assert bpy.ops.bbe.shape_action(action='WHOLE') == {'FINISHED'}
    assert set(ctx.selected_objects) == {root, *parts}


def edit(root, key, value):
    g = studio.Gesture(root, key)
    g.preview(value)
    g.commit()
    ctx.view_layer.update()


def make(kind):
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, kind)
    shapes.use_id(s, 'BUILDFLATPANEL' if kind == 'ELLIPSE' else 'CUBEFLOOR')
    s.width, s.depth, s.height, s.detail = 6., 4., 9., 1
    s.fit = s.fill_gaps = s.filled_2d = True
    if kind == 'ELLIPSE':
        s.profile = (.7, .6, .5, .4)
    root = shapes.build(ctx, new=True)
    root.matrix_world = Matrix.Translation((5, 6, 7)) @ Matrix.Rotation(.53, 4, 'Z') @ Matrix.Scale(.65, 4)
    ctx.view_layer.update()
    return root


def check(source, axis):
    before = pose(source)
    original = shapes.shape_parts(source)
    whole(source)
    if axis:
        tool = ctx.scene.nms_build_tool
        tool.mirror_direction = axis
        tool.center_of_reflection = '3D cursor'
        tool.check_auto_duplicate = True
        assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
    else:
        assert bpy.ops.object.nms_duplicate() == {'FINISHED'}
    ctx.view_layer.update()
    copy = ctx.active_object
    assert copy != source and copy.get(shapes.ROOT)
    assert shapes.shape_parts(source) == original
    assert [p[shapes.INDEX] for p in shapes.shape_parts(copy)] == [p[shapes.INDEX] for p in original]
    assert all(p.matrix_world.determinant() > 0 for p in shapes.shape_parts(copy))
    whole(source)
    whole(copy)
    reflection = np.eye(4)
    if axis:
        i = 'XYZ'.index(axis)
        reflection[i,i] = -1.
        reflection[i,3] = 2*ctx.scene.cursor.location[i]
    np.testing.assert_allclose(pose(copy)[:,:,3], (reflection @ before)[:,:,3], atol=TOL)
    for key, value in [('width', 6.7), ('pinch', 17.), ('parent_size', .8)]:
        edit(copy, key, value)
        np.testing.assert_allclose(pose(source), before, atol=TOL)
        assert len(pose(copy)) != len(before) or not np.allclose(pose(copy)[:,:,3], (reflection @ before)[:,:,3], atol=TOL)
        edit(source, key, value)
        before = pose(source)
        np.testing.assert_allclose(pose(copy)[:,:,3], (reflection @ before)[:,:,3], atol=TOL)
        assert all(p.matrix_world.determinant() > 0 for p in shapes.shape_parts(copy))
    if axis:
        whole(copy)
        ctx.scene.nms_build_tool.check_auto_duplicate = False
        assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
        ctx.view_layer.update()
        np.testing.assert_allclose(pose(copy), pose(source), atol=TOL)
        whole(copy)
        assert bpy.ops.object.nms_universal_mirror_x() == {'FINISHED'}
        ctx.view_layer.update()
    return copy


with ctx.temp_override(area=area, region=region):
    ctx.scene.cursor.location = (1., 2., -1.)
    pairs = []
    for kind, axis in [('SPHERE','X'), ('PROLATE','Y'), ('ELLIPSE','Z'), ('PROLATE',None), ('ELLIPSE',None)]:
        source = make(kind)
        copy = check(source, axis)
        pairs.append((source.name, copy.name, pose(source), pose(copy)))
    source = make('PROLATE')
    parts = shapes.shape_parts(source)
    shapes.choose(ctx, [parts[0]])
    ctx.scene.nms_build_tool.check_auto_duplicate = True
    assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
    assert ctx.active_object.parent is None and shapes.INDEX not in ctx.active_object
    assert shapes.shape_parts(source) == parts
    # An asymmetric two-part tile must reflect its cached native offsets too.
    builder, group = module('builder_v2'), module('group').Group
    members = [builder.add_part('CUBEFLOOR', build_rigs=False).object for _ in range(2)]
    members[1].location = (2, .2, .7)
    ctx.view_layer.update()
    tile = module('shape_tiles').snapshot(ctx, obj=group.group_objects(members))
    shapes.replace_part(ctx, source, '', tile=tile)
    whole(source)
    assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
    ctx.view_layer.update()
    duplicate = ctx.active_object
    def child_positions(root):
        return np.array([group.restore_matrix_world(p, data).translation for p in shapes.shape_parts(root)
                         for data in group.extract_cached_data(p)[0].values()])
    expected = child_positions(source)
    expected[:,2] = 2 * ctx.scene.cursor.location.z - expected[:,2]
    np.testing.assert_allclose(child_positions(duplicate), expected, atol=TOL)
    shapes.build(ctx, owner=duplicate)
    np.testing.assert_allclose(child_positions(duplicate), expected, atol=TOL)
    path = str(QA/'copies.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
ctx.view_layer.update()
for a, b, original, mirrored in pairs:
    source, copy = ctx.scene.objects[a], ctx.scene.objects[b]
    np.testing.assert_allclose(pose(copy), mirrored, atol=TOL)
    edit(copy, 'size', .85)
    np.testing.assert_allclose(pose(source), original, atol=TOL)
    assert all(p.matrix_world.determinant() > 0 for p in shapes.shape_parts(copy))
export = ctx.scene.nms_main.serialise(objects_only=True, for_save=True)
assert len(export) == sum(p.get('part_count', int('ObjectID' in p)) for p in ctx.scene.objects)
report('shape_copies', dict(pairs=len(pairs), axes='XYZ', reopen=True, exported=len(export)))
