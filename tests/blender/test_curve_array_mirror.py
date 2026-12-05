"""Mixed guide/part translation and editable, world-space mirrored arch arrays."""
from pathlib import Path
import sys
import math
import bpy
from mathutils import Vector, Matrix
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module

studio = module('curve_studio')
tools = module('curve_tools')
curve = module('utils.curve')
builder = module('builder_v2')
ctx = bpy.context
ctx.scene.nms_main.new_file()
seed = builder.add_part('W_ARCH_H', high_res=False).object
guide = tools.new_curve(ctx, 'ARC')
guide.rotation_euler.x = math.pi / 2
guide.location = (3, -2, 1)
studio.choose(ctx, [guide, seed])
ctx.scene.nms_build_tool.duplicate_along_curve(10)
bpy.data.objects.remove(seed, do_unlink=True)
ctx.view_layer.update()

def followers(g):
    return sorted(curve.get_all_curve_children(g), key=lambda o: o['curve_factor'])

def near(actual, expected, label):
    error = max(abs(a-b) for row, want in zip(actual, expected) for a,b in zip(row,want))
    assert error < .0003, (label, error, actual, expected)

parts = followers(guide)
assert len(parts) == 10
original = [o.matrix_world.copy() for o in parts]
studio.choose(ctx, [parts[0], guide, *parts[1:]])
ctx.view_layer.update()
shift = Vector((0, 12, 0))
bpy.ops.transform.translate(value=shift, orient_type='GLOBAL')
ctx.view_layer.update()
for i, (o, before) in enumerate(zip(parts, original)):
    near(o.matrix_world, Matrix.Translation(shift) @ before, ('move', i))
# Repeat with native Select All and an unrelated part sharing the move.
loose = builder.add_part('BUILDWALL', high_res=False).object
ctx.view_layer.update()
loose_start = loose.matrix_world.copy()
bpy.ops.object.select_all(action='SELECT')
ctx.view_layer.update()
bpy.ops.transform.translate(value=shift, orient_type='GLOBAL')
ctx.view_layer.update()
for o, before in zip(parts, original):
    near(o.matrix_world, Matrix.Translation(2 * shift) @ before, 'second move')
near(loose.matrix_world, Matrix.Translation(shift) @ loose_start, 'unrelated part')
bpy.data.objects.remove(loose, do_unlink=True)
# Asymmetric offsets on individual children must also survive the mirror.
studio.select_children(ctx, guide)
parts[2].location.y += .7
parts[6].rotation_euler.y += .26
ctx.view_layer.update()
source = [o.matrix_world.copy() for o in parts]
guide_points = [guide.matrix_world @ p.co for p in guide.data.splines[0].bezier_points]
studio.choose(ctx, [guide, *parts])
btool = ctx.scene.nms_build_tool
btool.check_auto_duplicate = True
btool.mirror_direction = 'X'
btool.center_of_reflection = 'World Origin'
assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
ctx.view_layer.update()
copies = [o for o in ctx.scene.objects if o.type == 'CURVE' and o != guide]
assert len(copies)==1
twin = copies[0]
mirrored = followers(twin)
assert len(mirrored) == 10 and len([o for o in ctx.scene.objects if o.get('ObjectID')=='W_ARCH_H']) == 20
world = Matrix.Diagonal((-1,1,1,1))
reflection = module('utils.mirror_utils')
for i,(o, copied, before) in enumerate(zip(parts, mirrored, source)):
    near(o.matrix_world,before, ('source',i))
    desired = reflection.mirror_matrix_world_universal('W_ARCH_H',before,'X',Vector())
    near(copied.matrix_world, desired, ('mirror',i))
    assert curve.follows_guide(copied,twin)
for p, source_point in zip(twin.data.splines[0].bezier_points, guide_points):
    assert ((twin.matrix_world @ p.co) - (world @ source_point)).length < .0003
print('PASS Wooden Half Arch mixed selection move and editable mirror',flush=True)
# A half arch is asymmetric in its local X direction. Check physical vertices
# independently of the matrix routine used by the mirror operator.
from mathutils.kdtree import KDTree
local_points = KDTree(len(mirrored[0].data.vertices))
for vertex in mirrored[0].data.vertices:
    local_points.insert(vertex.co, vertex.index)
local_points.balance()
for original, copy in zip(parts, mirrored):
    to_copy = copy.matrix_world.inverted() @ world @ original.matrix_world
    for vertex in original.data.vertices:
        assert local_points.find(to_copy @ vertex.co)[2] < .0003

# Native guide edits on either side must keep the two paths independent.
old_radius = guide.bbe_curve.radius
twin.bbe_curve.radius = old_radius + 1
ctx.view_layer.update()
assert guide.bbe_curve.radius == old_radius
twin.bbe_curve.radius = old_radius
ctx.view_layer.update()
for o, before in zip(mirrored, source):
    near(o.matrix_world, reflection.mirror_matrix_world_universal('W_ARCH_H',before,'X',Vector()), 'rebuild')

# Reflect in place around an offset cursor; a second reflection returns every pose.
studio.choose(ctx, [twin, *mirrored])
snapshot = [o.matrix_world.copy() for o in mirrored]
btool.check_auto_duplicate = False
btool.center_of_reflection = '3D cursor'
ctx.scene.cursor.location = (-2,3,-5)
btool.mirror_direction = 'Y'
for n in range(2):
    assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
    ctx.view_layer.update()
    for o, before in zip(mirrored, snapshot):
        expected = reflection.mirror_matrix_world_universal('W_ARCH_H', before,'Y',ctx.scene.cursor.location) if n == 0 else before
        near(o.matrix_world, expected, ('in place',n))
print('PASS reflected arch vertices, editable guide and double reflection',flush=True)
# A non-planar preset retains its handedness when rebuilt from its parameters.
spiral = tools.new_curve(ctx, 'HELIX')
spiral.rotation_euler = (.4, -.6, .2)
spiral.location = (2, 5, -3)
seed = builder.add_part('W_ARCH_H', high_res=False).object
studio.choose(ctx, [spiral, seed])
btool.duplicate_along_curve(7)
bpy.data.objects.remove(seed, do_unlink=True)
spiral.bbe_curve.twist = .6
ctx.view_layer.update()
studio.choose(ctx, [spiral])
btool.mirror_direction = 'Z'
btool.check_auto_duplicate = True
assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
ctx.view_layer.update()
helix_copy = ctx.active_object
assert helix_copy != spiral and helix_copy.type == 'CURVE'
for new_radius in (spiral.bbe_curve.radius, spiral.bbe_curve.radius + .5):
    spiral.bbe_curve.radius = helix_copy.bbe_curve.radius = new_radius
    ctx.view_layer.update()
    for sa,sb in zip(spiral.data.splines[0].bezier_points,helix_copy.data.splines[0].bezier_points):
        for coord in ('co','handle_left','handle_right'):
            a=spiral.matrix_world @ getattr(sa,coord)
            a.z=2*ctx.scene.cursor.location.z-a.z
            assert (a-helix_copy.matrix_world @ getattr(sb,coord)).length < .0003
    for a,b in zip(followers(spiral),followers(helix_copy)):
        near(b.matrix_world, reflection.mirror_matrix_world_universal('W_ARCH_H',a.matrix_world,'Z',ctx.scene.cursor.location), 'helix')
print('PASS non-planar mirror after changing radius',flush=True)
# A grouped seed must retain the matching component placements in its export cache.
group = module('group').Group
a = builder.add_part('W_ARCH_H', high_res=False).object
b = builder.add_part('BUILDWALL', high_res=False).object
b.location = (3,-1,2)
ctx.view_layer.update()
g = tools.new_curve(ctx, 'ARC')
studio.choose(ctx, [g,a,b])
btool.duplicate_along_curve(3)
ctx.view_layer.update()
def group_parts(obj):
    cache, _ = group.extract_cached_data(obj, read_only=True)
    return {part['ObjectID']: obj.matrix_world @ Matrix(part['matrix_local']) for part in cache.values()}
group_source = [group_parts(f) for f in followers(g)]
studio.choose(ctx,[g])
btool.mirror_direction='X'
btool.center_of_reflection='World Origin'
assert bpy.ops.object.nms_advanced_mirror() == {'FINISHED'}
ctx.view_layer.update()
mirrored_group = ctx.active_object
for obj,source_cache in zip(followers(mirrored_group),group_source):
    reflected = group_parts(obj)
    for part_id,before in source_cache.items():
        near(reflected[part_id],reflection.mirror_matrix_world_universal(part_id,before,'X',Vector()),'group cache')
print('PASS grouped curve mirror',flush=True)
