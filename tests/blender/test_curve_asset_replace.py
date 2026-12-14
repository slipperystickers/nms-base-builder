"""Replacing the art on a curve must leave each Follow Path station editable."""
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

builder = module('builder_v2')
curve = module('utils.curve')
studio = module('curve_studio')
tools = module('curve_tools')
pivot = module('utils.curve_pivot')
select = module('utils.blend_utils').select
group = module('group').Group
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def pose(objects):
    ctx.view_layer.update()
    return np.array([np.asarray(obj.matrix_world) for obj in objects])


def replace(asset):
    assert bpy.ops.object.nms_asset_browser_batch_replace(object_id=asset) == {'FINISHED'}


def circle(*objects):
    select(list(objects))
    guide = tools.new_curve(ctx,'CIRCLE')
    assert bpy.ops.object.nms_duplicate_along_curve(number_of_objects=10) == {'FINISHED'}
    select(guide)
    assert bpy.ops.bbe.studio_action(action='CHILDREN') == {'FINISHED'}
    return guide, curve.get_all_curve_children(guide)


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    seed = builder.add_part('BASE_SUBZPLANT9').object
    guide, row = circle(seed)
    assert len(row) == 10 and set(row) == set(ctx.selected_objects)
    guide.bbe_curve.taper = 30
    guide.bbe_curve.twist = .25
    curve.update_curve_children(guide)
    row[2].rotation_euler.z += .4
    before = pose(row)
    paths = [next(c for c in o.constraints if c.type=='FOLLOW_PATH') for o in row]
    stations = [(p.target, p.offset_factor) for p in paths]
    frames = [o.parent for o in row]
    replace('BASE_SUBZPLANT5')
    assert row == curve.get_all_curve_children(guide)
    assert set(ctx.selected_objects) == set(row) and studio.child_mode(ctx,guide)
    assert stations == [(p.target,p.offset_factor) for p in paths]
    assert frames == [o.parent for o in row]
    assert guide['dup_ObjectID'] == 'BASE_SUBZPLANT5'
    assert all(o['SnapID'] == o['ObjectID'] == 'BASE_SUBZPLANT5' for o in row)
    assert all(pivot.mesh_center(o.data,None).length<1e-5 for o in row)
    assert seed['ObjectID'] == 'BASE_SUBZPLANT9'
    np.testing.assert_allclose(pose(row),before,atol=2e-5)
    assert bpy.ops.bbe.studio_action(action='PARENT') == {'FINISHED'}
    guide.location.x += 2
    before[:,0,3] += 2
    np.testing.assert_allclose(pose(row),before,atol=2e-5)
    studio.set_spacing(guide,studio.length(guide)/14)
    tools.value_set(guide,'objects_count',13)
    row = curve.get_all_curve_children(guide)
    assert len(row)==13 and all(o['ObjectID']=='BASE_SUBZPLANT5' for o in row), [o['ObjectID'] for o in row]
    select(row[1::3])
    replace('SPHERESHAPE')
    assert row == curve.get_all_curve_children(guide)
    assert guide['dup_ObjectID']=='BASE_SUBZPLANT5'
    assert all(o['ObjectID']==('SPHERESHAPE' if i%3==1 else 'BASE_SUBZPLANT5')
               for i,o in enumerate(row))
    saved = pose(row)
    name = guide.name
    path = str(QA/'replaced-curve.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
guide = ctx.scene.objects[name]
row = curve.get_all_curve_children(guide)
assert len(row)==13 and all(curve.follows_guide(o,guide) for o in row)
np.testing.assert_allclose(pose(row),saved,atol=2e-5)
assert sum(r['ObjectID']=='^SPHERESHAPE' for r in ctx.scene.nms_main.serialise(
    objects_only=True,for_save=True)) == 4
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
with ctx.temp_override(area=area, region=region):
    # A selection containing a guide and its children is one row, not two.
    select([guide,*row])
    replace('W_WALL')
    assert row == curve.get_all_curve_children(guide)
    assert all(curve.follows_guide(o,guide) and o['ObjectID']=='W_WALL' for o in row)
    np.testing.assert_allclose(pose(row),saved,atol=2e-5)

    left = builder.add_part('W_FLOOR',high_res=False).object
    right = builder.add_part('W_WALL',high_res=False).object
    right.location.x += 3
    grouped, copies = circle(left,right)
    assert grouped['is_group'] and len(group.serialise(copies[0])) == 2
    template = next(o for o in ctx.scene.objects if 'GroupID' in o and o not in copies)
    replace('CUBEFLOOR')
    assert not grouped['is_group'] and 'dup_GroupID' not in grouped
    assert all('GroupID' not in o and 'child_cache' not in o and o['ObjectID']=='CUBEFLOOR'
               for o in copies)
    assert len(ctx.scene.nms_main.serialise(objects_only=True,for_save=True)) > len(copies)
    replaced = ctx.scene.nms_batch_tool.batch_replace(template,copies)
    assert replaced==copies and grouped['is_group'] and 'dup_ObjectID' not in grouped
    assert all('ObjectID' not in o and len(group.serialise(o))==2 for o in copies)

    # Bound parts also use native path constraints, without a distribution seed.
    bound = module('curve_bind')
    pieces = [builder.add_part('W_FLOOR').object for _ in range(3)]
    for i,p in enumerate(pieces):
        p.location.x = i*4
    line = bound.bind(ctx,pieces)
    before = pose(pieces)
    select(pieces)
    replace('STORAGEPANEL')
    assert all(curve.follows_guide(p,line) and p['ObjectID']=='STORAGEPANEL' for p in pieces)
    assert 'dup_ObjectID' not in line
    np.testing.assert_allclose(pose(pieces),before,atol=2e-5)

report('curve_asset_replace',dict(count=len(row),partial=True,groups=True,bound=True,reopen=True))
