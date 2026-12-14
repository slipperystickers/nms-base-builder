"""A finished repeat leaves native parts at their evaluated placements."""
import sys
from pathlib import Path

from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, bpy, module
from curve_test_support import finish_curve_load

finish_curve_load()
ctx = bpy.context
repeat = module('duplication_tools')
surface = module('curve_surface')
frame = module('curve_assembly')
Group = module('group').Group
builder = module('builder_v2')


def records():
    ctx.view_layer.update()
    items = addon.BUILDER.serialise(for_save=True)['Objects']
    return sorted(items, key=lambda r: (tuple(round(x, 4) for x in r['Position']), r['ObjectID']))


def same_placements(before):
    after = records()
    assert len(after) == len(before), (len(before), len(after))
    for left, right in zip(before, after):
        for key, value in left.items():
            if key in {'Up', 'At', 'Position'}:
                a, b = Vector(value), Vector(right[key])
                if key == 'At':
                    a.normalize()
                    b.normalize()
                assert (a - b).length < .0003, (key, a, b)
            else:
                assert value == right[key], (key, value, right[key])


def part(part_id='BUILDFLATPANEL', position=(1, 2, -3)):
    obj = builder.add_part(part_id, high_res=False).object
    obj.location = position
    obj.rotation_euler = (.18, -.35, .4)
    obj.scale = (.7,) * 3
    ctx.view_layer.update()
    return obj


def verify_detached(result):
    assert all(not repeat.repeat_guide(x) and not x.get('bbe_curve_parent') for x in result)
    assert all(not x.parent or not x.parent.get(frame.FRAME) for x in result)
    assert all(not x.hide_select and not any(x.lock_location) for x in result)


for kind in ('AXIS', 'EDGE'):
    ctx.scene.nms_main.new_file()
    seed = part()
    if kind == 'AXIS':
        guide = repeat.create_axis(ctx, [seed], axis='Z', count=4, space='LOCAL')
    else:
        points = [Vector(p) for p in [(4, 5, -1), (6, 7, 0), (8, 7, 2)]]
        guide = surface.create_guides(ctx, [(points, False)])[0]
        repeat.finish_edge(ctx, guide, [seed.name])
    guide_name, curve_name = guide.name, guide.data.name
    children = repeat.repeat_targets([guide])
    assert len(children) >= 3 and set(children) == set(repeat.backend.children(guide))
    before = records()
    assert bpy.ops.bbe.finish_repeat(guide_name=guide.name) == {'FINISHED'}
    assert guide_name not in bpy.data.objects and curve_name not in bpy.data.curves
    verify_detached(children)
    assert set(ctx.selected_objects) == set(children)
    same_placements(before)
    print('PASS explicit finish', kind, flush=True)

ctx.scene.nms_main.new_file()
sources = [part(), part('STORAGEPANEL', (3, 1, -1))]
guide = repeat.create_axis(ctx, sources, count=3)
bundles = repeat.repeat_targets([guide])
assert len(bundles) == 3 and all(x.get('GroupID') for x in bundles)
before = records()
results = repeat.finish_repeat(ctx, guide)
assert len(results) == 6 and all(x.get('ObjectID') for x in results)
verify_detached(results)
same_placements(before)
print('PASS multi-part repeat restores individual native parts', flush=True)

guide = repeat.create_axis(ctx, sources, count=3)
bundles = repeat.repeat_targets([guide])
subset = [bundles[1], sources[0]]
repeat.curve_studio.choose(ctx, subset)
before = records()
assert repeat.finish_selected_repeats(ctx, subset, keep_targets=True) == subset
assert set(ctx.selected_objects) == set(subset) and ctx.active_object == subset[0]
verify_detached(subset)
assert subset[0].get('GroupID')
same_placements(before)
print('PASS synchronous handoff keeps target and selection identities', flush=True)

ctx.scene.nms_main.new_file()
group = Group.group_objects([part(), part('STORAGEPANEL', (3, 1, -1))])
guide = repeat.create_axis(ctx, [group])
copies = repeat.repeat_targets([guide])
other = repeat.curve_tools.new_curve(ctx, 'LINE')
before = records()
repeat.curve_studio.choose(ctx, [other])
assert repeat._finish_left_repeats() is None
assert ctx.active_object == other and set(ctx.selected_objects) == {other}
assert repeat.finish_selected_repeats(ctx, [other]) == [other]
verify_detached(copies)
assert len(copies) == 3 and all(obj.get('GroupID') for obj in copies)
assert not [obj for obj in ctx.scene.objects if repeat.repeat_guide(obj)]
same_placements(before)
print('PASS leaving repeat preserves grouped seed, other curve and selection', flush=True)
