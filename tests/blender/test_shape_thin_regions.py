"""Blank population and reviewed refills must retain both legs and both feet."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

ctx = bpy.context
ctx.scene.nms_main.new_file()
blanks = module('shape_blanks')
surface = module('shape_surface')
health = module('shape_surface_health')
shapes = module('shapes')


def fixture():
    # Reproduce a single watertight sculpt with a large body, two identical
    # narrow legs and horizontal toes. Its authored surface is finer than the
    # disposable voxel/QuadriFlow mesh used during placement.
    body = blanks.create(ctx, 'SPHERE', 6., 6., 6.)
    inputs = [body]
    for sign in (-1, 1):
        leg = blanks.create(ctx, 'CYLINDER', .22, .22, 2.5)
        leg.location = (sign*.9, 0, -3.75)
        foot = blanks.create(ctx, 'CYLINDER', .22, .22, 1.5)
        foot.location = (sign*.9, .4, -4.92)
        foot.rotation_euler.x = np.pi/2
        inputs.extend((leg, foot))
    blanks._focus(ctx, inputs)
    assert bpy.ops.object.join() == {'FINISHED'}
    body.data.remesh_voxel_size = .09
    body.data.use_remesh_preserve_volume = False
    assert bpy.ops.object.voxel_remesh() == {'FINISHED'}
    assert health.topology(body.data) == dict(boundary=0, invalid=0, components=1, euler=2)
    body.bbe_shape.sculpt_count = 2360
    return body


def sample_coverage(points, normals, tree):
    x, _, z = points.T
    result = {}
    for side in (-1, 1):
        for label, region in [('leg', (z < -3) & (z > -4.75)), ('foot', z <= -4.75)]:
            mask = (x * side > 0) & region
            hits = [tree.ray_cast(Vector(p+n*.11), Vector(-n), .22)[0] is not None
                    for p,n in zip(points[mask],normals[mask])]
            result[f'{label} {side}'] = round(float(np.mean(hits)), 3)
    return result


def native_tree(root):
    verts, faces = [], []
    for piece in shapes.shape_parts(root):
        if piece.matrix_world.translation.z > -2.5:
            continue
        for obj, relative in shapes.part_geometry(piece):
            if obj.type != 'MESH':
                continue
            transform = piece.matrix_world @ relative
            offset = len(verts)
            verts.extend(transform @ v.co for v in obj.data.vertices)
            faces.extend(tuple(offset+i for i in p.vertices) for p in obj.data.polygons)
    return BVHTree.FromPolygons(verts, faces)


blank = fixture()
points = surface.positions(blank.data)
normals = np.array([v.normal for v in blank.data.vertices])
root = blanks.populate(ctx)
ctx.view_layer.update()
pieces = shapes.shape_parts(root)
assert 1600 < len(pieces) <= 2800
coverage = sample_coverage(points, normals, native_tree(root))
print('Native coverage', coverage, len(pieces), flush=True)
assert min(coverage.values()) > .90
matrices = np.asarray([p.matrix_basis for p in pieces])
assert np.all(np.linalg.det(matrices[:,:3,:3]) > 0)
assert np.max(np.ptp(np.linalg.norm(matrices[:,:3,:3],axis=1), axis=1)) < .0001
np.testing.assert_allclose(surface.positions(surface.control(root).data)+root.location[:], points, atol=1e-5)
saved = root[surface.KEY]

# This time deliberately remove both legs and feet from the remesher output
# so this also exercises fallback on Blender builds with a different solver.
original = surface.quad_frames
def body_only(mesh, footprint):
    frames = original(mesh, footprint)
    return frames[frames[:,2,3] + root.location.z > -3.]

surface.begin(ctx, root)
root.bbe_shape.sculpt_count = 1300
with patch.object(surface, 'quad_frames', side_effect=body_only):
    count = surface.preview(ctx, root)
assert root[surface.KEY] == saved
assert len(shapes.shape_parts(root)) == len(pieces)
frames = np.array(json.loads(root['bbe_sculpt_pending'])['frames'])
centers = frames[:,:3,3]+root.location[:]
for side in (-1, 1):
    limb = centers[(centers[:,0]*side>0) & (centers[:,2]<-3)]
    assert np.histogram(limb[:,2], bins=np.linspace(-4.8,-3,6))[0].min() > 0
    assert limb[:,1].max() > .95
surface.apply(ctx, root)
ctx.view_layer.update()
assert len(shapes.shape_parts(root)) == count <= 1600
recovered = sample_coverage(points, normals, native_tree(root))
print('Recovered coverage', recovered, count, flush=True)
assert min(recovered.values()) > .90
# At the hard game-piece limit we must budget over the complete shell
# rather than truncate the final repaired regions.
limit = surface.shape_layout.MAX_PARTS
with patch.object(surface, '_layout_frames', side_effect=[np.empty((limit+30,4,4)), frames]) as plan:
    result = surface.calculate_frames(ctx,root,surface.control(root).data,limit,(1,1,.03))
    assert result is frames and plan.call_count == 2
    assert plan.call_args.args[3] < limit
report('shape_thin_regions', dict(first_fill=coverage, preview_apply=recovered, parts=count))