"""Ungroup and both Builder/native deletion keep the evaluated repeat visible."""
from pathlib import Path
import sys

from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import bpy, module
from curve_test_support import finish_curve_load

finish_curve_load()
ctx = bpy.context
repeat = module('duplication_tools')
builder = module('builder_v2')
surface = module('curve_surface')
studio = module('curve_studio')


def check(kind, command):
    ctx.scene.nms_main.new_file()
    seed = builder.add_part('STORAGEPANEL', high_res=False).object
    seed.location = (-4, 11, 5)
    seed.rotation_euler = (.2, .5, -.3)
    seed.scale = (.65,) * 3
    ctx.view_layer.update()
    if kind == 'AXIS':
        guide = repeat.create_axis(ctx, [seed], axis='Z', count=4, space='LOCAL')
    else:
        path = [Vector(xyz) for xyz in [(0, 5, 6), (2, 7, 8), (5, 9, 7)]]
        guide = surface.create_guides(ctx, [(path, False)])[0]
        repeat.finish_edge(ctx, guide, [seed.name])
    # A loaded repeat has no running editor. Test the follower and guide routes.
    repeat._forget_repeats()
    children = repeat.repeat_targets([guide])
    guide_name = guide.name
    discarded = children.pop() if command == 'MIXED' else None
    studio.choose(ctx, [children[-1], seed] if command == 'UNGROUP' else
                       [guide, discarded] if discarded else [guide])
    guide.location += Vector((1.2, -.3, .6))
    ctx.view_layer.update()
    names = {o.name: o.matrix_world.copy() for o in [seed, *children]}
    discarded_name = discarded.name if discarded else None
    if command == 'UNGROUP':
        result = bpy.ops.object.nms_ungroup_objects()
    elif command == 'BUILDER':
        result = bpy.ops.object.nms_delete()
    elif command == 'OUTLINER':
        area = next(a for a in ctx.screen.areas if a.type == 'OUTLINER')
        region = next(r for r in area.regions if r.type == 'WINDOW')
        studio.choose(ctx, [seed])
        with ctx.temp_override(area=area, region=region, selected_ids=[guide]):
            result = bpy.ops.bbe.delete_with_cables()
    elif command in ('MIXED', 'KEYMAP'):
        area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with ctx.temp_override(area=area, region=region):
            result = bpy.ops.bbe.delete_with_cables()
    else:
        result = bpy.ops.object.delete(use_global=command=='GLOBAL', confirm=False)
    assert result == {'FINISHED'}, (kind, command, result)
    ctx.view_layer.update()
    assert guide_name not in ctx.scene.objects
    if command == 'UNGROUP':
        assert set(ctx.selected_objects) == {seed, *children}
    if discarded_name:
        assert discarded_name not in ctx.scene.objects
    assert len([o for o in ctx.scene.objects if o.get('ObjectID')]) == len(names)
    for name, expected in names.items():
        obj = ctx.scene.objects[name]
        assert not any(c.type == 'FOLLOW_PATH' for c in obj.constraints)
        assert not obj.get('curve_parent') and not obj.get('bbe_curve_parent')
        error = max(abs(a-b) for row,col in zip(obj.matrix_world, expected) for a,b in zip(row,col))
        assert error < 1e-4, (kind, command, name, error)
    print('PASS', kind, command, 'visible placements and native constraints', flush=True)


for kind in ('AXIS', 'EDGE'):
    for command in ('UNGROUP', 'BUILDER', 'KEYMAP', 'OUTLINER', 'MIXED', 'LOCAL', 'GLOBAL'):
        check(kind, command)
