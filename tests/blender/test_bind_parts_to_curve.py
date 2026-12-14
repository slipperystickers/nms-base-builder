"""Bind an assembled strip, edit it in depth, export the rigid parts and reopen."""
from pathlib import Path
import sys
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, QA

ctx = bpy.context
studio = module('curve_studio')
tools = module('curve_tools')
builder = module('builder_v2')
ctx.scene.nms_main.new_file()
parts = []
for i in range(6):
    panel = builder.add_part('STORAGEPANEL', high_res=False).object
    panel.scale = (.7,) * 3
    panel.rotation_euler = (.1, .4, .12 * i)
    panel.location = (9 + .25 * (i % 2), -4, 12 - 1.2 * i)
    parts.append(panel)
ctx.view_layer.update()


def placements():
    sources = []
    objects = addon.BUILDER.serialise(for_save=True, sources=sources)['Objects']
    return {obj.name: record for (obj, _), record in zip(sources, objects)}


def compare(a, b):
    assert a.keys() == b.keys()
    for name in a:
        for field in a[name]:
            if field in {'Position', 'At', 'Up'}:
                assert (Vector(a[name][field]) - Vector(b[name][field])).length < .0002, (name, field)
            else:
                assert a[name][field] == b[name][field], (name, field)


original = placements()
assert len(original) == 6
studio.choose(ctx, parts)
assert bpy.ops.bbe.bind_parts_to_curve() == {'FINISHED'}
ctx.view_layer.update()
guide = ctx.active_object
assert guide.type == 'CURVE' and guide.data.dimensions == '3D'
assert tools.control_plane_normal(guide) is None
compare(original, placements())

# Pull an interior control in depth, using the same refresh as the viewport handles.
bp = guide.data.splines[0].bezier_points[1]
shift = guide.matrix_world.to_3x3().inverted() @ Vector((.3, 1.1, 0))
for field, before in zip(('co', 'handle_left', 'handle_right'), tools.point_record(bp)[:3]):
    setattr(bp, field, Vector(before) + shift)
tools.refresh(guide)
ctx.view_layer.update()
bent = placements()
assert bent.keys() == original.keys()
assert any((Vector(row['Position']) - Vector(original[name]['Position'])).length > .15
           for name, row in bent.items())
assert any((Vector(row['At']) - Vector(original[name]['At'])).length > .05 or
           (Vector(row['Up']) - Vector(original[name]['Up'])).length > .05
           for name, row in bent.items())
# Compare every constrained pose to the ordinary export path for a loose part.
for obj in parts:
    evaluated_world = obj.matrix_world.copy()
    loose = obj.copy()
    ctx.collection.objects.link(loose)
    loose.constraints.clear()
    loose.parent = None
    loose.matrix_world = evaluated_world
    ctx.view_layer.update()
    compare({obj.name: bent[obj.name]}, {obj.name: placements()[loose.name]})
    bpy.data.objects.remove(loose, do_unlink=True)

fixture = str(QA / 'bound-ribbon-regression.blend')
bpy.ops.wm.save_as_mainfile(filepath=fixture)
bpy.ops.wm.open_mainfile(filepath=fixture)
ctx.view_layer.update()
compare(bent, placements())
guide = next(obj for obj in ctx.scene.objects if obj.get('bbe_bound_parts'))
studio.choose(ctx, [guide])
assert bpy.ops.bbe.release_bound_parts() == {'FINISHED'}
ctx.view_layer.update()
compare(bent, placements())
assert all(obj.type != 'CURVE' for obj in ctx.scene.objects)
print('PASS initial placement, 3D guide, rigid part export, reopen and release', flush=True)
