"""Old Axis/Edge Repeat arrangements can be bent or grouped from their visible parts."""
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module

ctx = bpy.context
bend = module('shape_bend')
builder = module('builder_v2')
repeat = module('duplication_tools')


def choose(objects, active):
    for obj in ctx.selected_objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    ctx.view_layer.objects.active = active


def check_matrix(expected, observed):
    error = max(abs(a - b) for r, s in zip(expected, observed) for a, b in zip(r, s))
    assert error < 1e-4, error


def run(group_first):
    ctx.scene.nms_main.new_file()
    seed = builder.add_part('STORAGEPANEL', high_res=False).object
    seed.location = (11, -3, 17)
    seed.rotation_euler = (0, 0, 0)
    seed.scale = (.7,) * 3
    ctx.view_layer.update()
    guide = repeat.create_axis(ctx, [seed], count=4, spacing=seed.dimensions.x * .96)
    guide_name = guide.name
    ctx.view_layer.update()
    objects = repeat.repeat_targets([seed, guide])
    assert len(objects) == 5 and guide not in objects
    saved = [obj.matrix_world.copy() for obj in objects]
    front = min((seed.matrix_world @ Vector(corner)).y for corner in seed.bound_box)
    hit = Vector((seed.location.x, front, seed.location.z))
    normal = Vector((0, -1, 0))
    along = Vector((1, 0, 0))
    choose([seed, guide], guide)
    expected = set(ctx.selected_objects)
    preview = bend.prepare(ctx, [seed, guide], hit, normal, along)
    assert set(ctx.selected_objects) == expected and ctx.active_object == guide
    assert all(repeat.repeat_guide(obj) == guide for obj in objects[1:])
    if group_first:
        ordinary = bpy.data.objects.new('Unrelated curve', bpy.data.curves.new('Guide', 'CURVE'))
        ctx.collection.objects.link(ordinary)
        ordinary.select_set(True)
        assert bpy.ops.object.nms_group_objects('EXEC_DEFAULT', origin_type='active') == {'FINISHED'}
        assert ctx.scene.objects.get('Unrelated curve') == ordinary
        group = ctx.view_layer.objects.active
        assert group.get('GroupID') and ctx.scene.objects.get(guide_name) is None
        moved = (Matrix.Translation((23, 6, -10)) @ Matrix.Rotation(.77, 4, 'Z')
                 @ Matrix.Rotation(.41, 4, 'X') @ Matrix.Scale(1.2, 4))
        group.matrix_world = moved @ group.matrix_world
        ctx.view_layer.update()
        hit = moved @ hit
        normal = moved.to_quaternion() @ normal
        along = moved.to_quaternion() @ along
        preview = bend.prepare(ctx, [group], hit, normal, along)
        saved = [moved @ world for world in saved]
    rig = bend.commit(ctx, preview)
    ctx.view_layer.update()
    assert ctx.scene.objects.get(guide_name) is None
    parts = bend.members(rig)
    assert len(parts) == 5 and all(not obj.constraints for obj in parts)
    actual = sorted((obj.matrix_world for obj in parts), key=lambda m: m.translation.x)
    for before, after in zip(sorted(saved, key=lambda m: m.translation.x), actual):
        check_matrix(before, after)
    print('PASS', 'grouped/rotated/scaled repeat' if group_first else 'guide plus seed',
          'preview preserved selection; binding preserved five native world transforms', flush=True)


run(False)
run(True)
