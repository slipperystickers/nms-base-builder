"""Exercise the Match Curve preview with real shell rays in background Blender."""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

match = module('shape_match')
preview = module('shape_match_preview')
shapes = module('shapes')
studio = module('shape_studio')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def world(root):
    return np.array([np.array(p.matrix_world) for p in shapes.shape_parts(root)])


with ctx.temp_override(area=area, region=region):
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    shapes.set_preset(s, 'SPHERE')
    shapes.use_id(s, 'STORAGEPANEL')
    s.width = s.depth = s.height = 12
    s.face = '-Y'
    s.size = .6
    shell = shapes.build(ctx, new=True)
    shell.matrix_world = Matrix.Rotation(1.25, 4, 'X')
    shapes.set_preset(s, 'ELLIPSE')
    shapes.use_id(s, 'BUILDFLATPANEL')
    s.face = 'AUTO'
    s.width, s.depth, s.size = 4, 2, 1
    s.edge_quality = 4
    s.profile_mode = 'CAPSULE'
    s.profile = (.5, .5, .15, .15)
    s.fit = s.filled_2d = s.fill_gaps = True
    art = shapes.build(ctx, new=True)
    art.matrix_world = Matrix.Translation((.5, .5, 7))
    ctx.view_layer.update()
    initial, shell_initial = world(art), world(shell)
    state = preview.Preview(art)
    # The asymmetric profile has a longer flat edge at the top than at the bottom.
    assert np.count_nonzero(np.isclose(state.samples[:, 1], 1.)) > np.count_nonzero(
        np.isclose(state.samples[:, 1], -1.))
    # The very same amounts in Ellipse mode have four unique midpoints.
    art.bbe_shape.profile_mode = 'ELLIPSE'
    curved = preview.Preview(art).samples
    for axis, extent in enumerate((2., 1.)):
        for sign in (-1, 1):
            edge = curved[np.isclose(curved[:, axis], sign*extent)]
            assert len(edge) == 1 and edge[0, 1-axis] == 0
    art.bbe_shape.profile_mode = 'CAPSULE'

    # A top orthographic view. Keep scene.ray_cast, evaluated meshes, preview
    # geometry, hover caching and the real placement and commit code intact.
    camera = Matrix.Diagonal(Vector((.1, .1, .05, 1.)))
    rv = SimpleNamespace(perspective_matrix=camera, view_matrix=Matrix.Identity(4),
                         is_perspective=False, view_distance=15.)
    view = SimpleNamespace(region_data=rv, scene=ctx.scene, area=SimpleNamespace(regions=[]),
                           region=SimpleNamespace(x=0, y=0, width=1400, height=1000),
                           evaluated_depsgraph_get=ctx.evaluated_depsgraph_get)

    def origin(_region, _rv, mouse):
        return Vector(((mouse[0]-700)/70, (mouse[1]-500)/50, 500))

    with (patch.object(studio, 'rect', return_value=(10, 10, 200, 200, 1.)),
          patch.object(preview.view3d_utils, 'region_2d_to_origin_3d', origin),
          patch.object(preview.view3d_utils, 'region_2d_to_vector_3d', return_value=Vector((0, 0, -1))),
          patch.object(match, 'outer_radius', wraps=match.outer_radius) as measured):
        # The ray through the flat source must still find the shell underneath.
        state.update(view, (735, 525), False)
        assert state.target == shell, state.hint
        aligned = state.plan
        np.testing.assert_allclose(aligned[0].translation.xy, (.5, .5), atol=1.e-5)
        radius = aligned[0].translation.length
        np.testing.assert_allclose(np.linalg.norm(state.points, axis=1), radius, atol=1.e-5)
        state.update(view, (850, 550), False)
        assert state.plan is aligned
        for x in range(720, 881, 20):
            state.update(view, (x, 550), True)
            assert state.plan is not None, (x, state.hint)
            np.testing.assert_allclose(state.plan[0].translation.xy, ((x-700)/70, 1.), atol=3.e-5)  # float32 ray from z=500
            np.testing.assert_allclose(np.linalg.norm(state.points, axis=1), radius, atol=1.e-5)
        assert measured.call_count == 1
        np.testing.assert_array_equal(world(art), initial)
        assert match.KEY not in art
        rv.perspective_matrix = Matrix.Translation((3., 0., 0.)) @ camera
        state.update(view, (735, 525), False)
        assert state.plan is None
        rv.perspective_matrix = camera
        state.update(view, (800, 530), True)
        match.apply(ctx, art, shell, plan=state.plan)
        np.testing.assert_allclose(art.matrix_world, state.plan[0], atol=2.e-5)
        assert measured.call_count == 1
        match.apply(ctx, art)
        np.testing.assert_allclose(world(art), initial, atol=2.e-5)
        np.testing.assert_array_equal(world(shell), shell_initial)
        state.update(view, (30, 30), True)
        assert state.plan is None and state.target is None

report('shape_match_preview', dict(single_measurement=True, cursor=True, source_occlusion=True, offscreen=True, profile=True))

