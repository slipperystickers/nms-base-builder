"""Regress reflected guide calibration, paired taper, and native export of baked parts."""
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).parent))
from test_support import addon, module

builder = module('builder_v2')
curve = module('utils.curve')
studio = module('curve_studio')
tools = module('curve_tools')
group = module('group').Group
pivot = module('utils.mirror_pivot')
review = module('export_scale')
ctx = bpy.context
ids = ('B_STR_J_NE', 'B_STR_J_NW')


def new_pair():
    ctx.scene.nms_main.new_file()
    parts = [builder.add_part(pid, high_res=True).object for pid in ids]
    for part, x in zip(parts, (-0.24, 0.24)):
        part.matrix_world = Matrix.Translation((x, 0, 0)) @ Matrix.Scale(0.08, 4)
    ctx.view_layer.update()
    return parts


parts = new_pair()
guide = tools.new_curve(ctx, 'ARC')
guide.scale.x = -1
studio.choose(ctx, [*parts, guide])
ctx.scene.nms_build_tool.duplicate_along_curve(10, 1.0)
guide.bbe_curve.taper = 50
curve.update_curve_children(guide)
ctx.view_layer.update()


def check_array():
    followers = sorted(curve.get_all_curve_children(guide), key=lambda obj: obj['curve_factor'])
    assert len(followers) == 10 and guide.bbe_curve.taper == 50
    for index, obj in enumerate(followers):
        cache, _ = group.extract_cached_data(obj)
        pair = {v['ObjectID']: group.restore_matrix_world(obj, v) for v in cache.values()}
        expected_scale = 0.08 * (1 - index / 18)
        for m in pair.values():
            assert m.to_3x3().determinant() > 0
            assert abs(m.col[0].xyz.length - expected_scale) < 1e-5
        offset = pair[ids[1]].translation - pair[ids[0]].translation
        assert (offset - pair[ids[0]].to_3x3() @ Vector((6, 0, 0))).length < 1e-5
        if index == 0:
            assert (pair[ids[0]].col[0].xyz - Vector((0.08, 0, 0))).length < 1e-5


check_array()
curve.select_children_of_curve(guide)
ctx.view_layer.update()
check_array()

# The scene may already contain reflected, baked copies from an older version.
parts = new_pair()
local = {o['ObjectID']: [v.co.copy() for v in o.data.vertices] for o in parts}
parts[0].scale.x *= -1
parts[1].scale.y *= -1
ctx.view_layer.update()
assert not list(review.iter_issues(ctx.scene))
parts[0].scale.z *= 2
ctx.view_layer.update()
assert [issue.obj for issue in review.iter_issues(ctx.scene)] == [parts[0]]
parts[0].scale.z /= 2
ctx.view_layer.update()
visible = {o['ObjectID']: [o.matrix_world @ v for v in local[o['ObjectID']]] for o in parts}


def distance(vertices, target):
    tree = KDTree(len(target))
    for index, vertex in enumerate(target):
        tree.insert(vertex, index)
    tree.balance()
    return max(tree.find(vertex)[2] for vertex in vertices)


for grouped in (False, True):
    if grouped:
        assert group.group_objects(parts) is not None
        ctx.view_layer.update()
    for for_save in (False, True):
        records = addon.BUILDER.serialise(for_save=for_save)['Objects']
        assert len(records) == 2
        for record in records:
            target = record['ObjectID'].lstrip('^')
            source = ids[1] if target == ids[0] else ids[0]
            restored = pivot.display_matrix(builder.deserialise_matrix_world(record), target)
            assert restored.to_3x3().determinant() > 0
            vertices = [restored @ v for v in local[target]]
            assert max(distance(vertices, visible[source]), distance(visible[source], vertices)) < 1e-5

print('PASS reflected guide, child edit mode, paired taper, scale review, loose and grouped native exports')
