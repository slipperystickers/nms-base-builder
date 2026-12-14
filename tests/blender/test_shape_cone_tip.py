"""Blender regression for a five-bend cone, live 3D tip and reopened courses."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes = module('shapes')
studio = module('shape_studio')
deform = module('shape_deform')
surface = module('shape_surface')
cone = module('shape_cone')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def frames():
    ctx.view_layer.update()
    return np.array([np.asarray(p.matrix_basis) for p in shapes.shape_parts(root)])


def edit(field, value):
    gesture = studio.Gesture(root, field)
    gesture.preview(value)
    gesture.commit()


def misses():
    # Probe the actual native part meshes along rays in the deformed cross sections.
    vertices, faces = [], []
    for part in shapes.shape_parts(root):
        mesh = part.data
        mesh.calc_loop_triangles()
        base = len(vertices)
        faces.extend(tuple(base+i for i in tri.vertices) for tri in mesh.loop_triangles)
        vertices.extend(part.matrix_basis @ vertex.co for vertex in mesh.vertices)
    tree = BVHTree.FromPolygons(vertices, faces, all_triangles=True)
    angle, t = np.meshgrid(np.arange(96)*math.tau/96, np.linspace(.03,.96,48))
    t = t.ravel()
    spine = np.column_stack((np.zeros((len(t),2)), (t-.5)*s.height))
    outer = spine.copy()
    outer[:,0] = np.cos(angle.ravel()) * s.width/2 * (1-t)
    outer[:,1] = np.sin(angle.ravel()) * s.depth/2 * (1-t)
    center = deform.map_points(spine,s)
    delta = deform.map_points(outer,s)-center
    return sum(tree.ray_cast(Vector(p),Vector(d),Vector(d).length*.8)[0] is None
               for p,d in zip(center+.6*delta,delta))


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, 'CONE')
    shapes.use_id(s, 'CUBEFLOOR')
    s.fit = s.fill_gaps = s.preserve_edges = True
    s.width, s.depth, s.height, s.detail, s.size = 10., 10., 14.40239, 2, 1.630515
    root = shapes.build(ctx, new=True)
    s = root.bbe_shape
    straight = frames()
    samples = np.array([[0.,0.,s.height/2], [0.,5.,-s.height/2], [-5.,0.,-s.height/2]])
    move = Vector((8.,-4.,-11.))
    gesture = studio.Gesture(root,'tip_offset')
    gesture.preview(move)
    moved = deform.map_points(samples,s)
    np.testing.assert_allclose(moved[0],samples[0]+move,atol=1e-5)
    np.testing.assert_allclose(moved[1:],samples[1:],atol=1e-5)
    assert len(frames()) == len(straight) and not np.allclose(frames(),straight)
    gesture.cancel()
    np.testing.assert_allclose(frames(),straight,atol=2e-5)
    edit('tip_offset',move)
    dragged = frames()
    assert len(dragged)>len(straight)
    assert misses() < 5
    # The protected panels must not extend below the original base plane.
    floor = min((p.matrix_basis @ Vector(corner)).z for p in shapes.shape_parts(root)
                for corner in p.bound_box)
    assert floor >= -s.height/2 - .001
    assert bpy.ops.bbe.shape_option(field='fill_gaps',step=1) == {'FINISHED'}
    assert not s.fill_gaps
    np.testing.assert_allclose(frames(),dragged,atol=3e-5)
    assert bpy.ops.bbe.shape_option(field='fill_gaps',step=1) == {'FINISHED'}
    assert s.fill_gaps
    assert bpy.ops.bbe.shape_action(action='RESET_TIP') == {'FINISHED'}
    np.testing.assert_allclose(frames(),straight,atol=2e-5)
    assert cone.KEY not in root

    # Old project: saved angles, original count, no adaptive layout.
    s.fill_gaps = False
    s.bend_center = 30.54
    edit('bend',43.75)
    for center,degrees in ((40.27,36.25),(53.60,66.25),(72.34,38.75),(94.32,-46.25)):
        point = s.deform_points.add()
        point.effect, point.center = 'bend',center
        edit('point_'+str(len(s.deform_points)-1),degrees)
    assert len(frames()) == len(straight)
    s.fill_gaps = True
    assert studio.needs_first_fill(root)
    old = misses()
    assert bpy.ops.bbe.shape_option(field='fill_gaps',step=1) == {'FINISHED'}
    after = misses()
    assert old > 200 and after < 5 and not studio.needs_first_fill(root)
    assert len(frames()) > len(straight)
    assert bpy.ops.bbe.shape_exact(field='point_1_plane',value=65.) == {'FINISHED'}
    edit('bend_plane',-25.)
    assert abs(deform.map_points(samples,s)[0,1]) > .1
    before = deform.map_points(samples,s)
    edit('tip_offset',Vector((.2,4.5,.5)))
    moved = deform.map_points(samples,s)
    np.testing.assert_allclose(moved[0],before[0]+np.asarray(s.tip_offset),atol=1e-5)
    np.testing.assert_allclose(moved[1:],before[1:],atol=1e-5)
    saved = frames()
    assert np.linalg.det(saved[:,:3,:3]).min()>0
    np.testing.assert_allclose(deform.map_points(samples,SimpleNamespace(**surface.snapshot(s))),moved,atol=1e-5)
    name = root.name
    path = str(QA/'cone-tip.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)

bpy.ops.wm.open_mainfile(filepath=path)
root = ctx.scene.objects[name]
s = root.bbe_shape
np.testing.assert_allclose(frames(),saved,atol=2e-5)
np.testing.assert_allclose(deform.map_points(samples,s),moved,atol=1e-5)
assert len(ctx.scene.nms_main.serialise(objects_only=True,for_save=True)) == len(saved)
shapes.build(ctx,owner=root,reflow=True)
np.testing.assert_allclose(frames(),saved,atol=3e-5)
try:
    edit('tip_offset',Vector((5000.,0.,0.)))
except ValueError as exc:
    assert '4,096' in str(exc)
else:
    raise AssertionError('Over-budget tip edit should roll back')
np.testing.assert_allclose(frames(),saved,atol=3e-5)
np.testing.assert_allclose(deform.map_points(samples,s),moved,atol=1e-5)
report('shape_cone_tip',dict(straight=len(straight), dragged=len(dragged), misses_before=old,
                             misses_after=after, reopened=len(saved)))
