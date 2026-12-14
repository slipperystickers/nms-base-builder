"""Non-destructive Match Curve hover preview. Uses the same placement as Apply."""

from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np

from . import shape_deform, shape_match, shapes, viewport_cutaway


def shell_hit(context, xy):
    """Ignore flat artwork in front of the intended shell, without hiding it."""
    region, rv = context.region, context.region_data
    start = view3d_utils.region_2d_to_origin_3d(region, rv, xy)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv, xy)
    graph = context.evaluated_depsgraph_get()
    # Overlapping two-sided native panels may produce multiple hits per layer.
    for _ in range(32):
        hit, point, _, _, obj, _ = viewport_cutaway.scene_pick(context.scene, graph, start, direction)
        if not hit:
            break
        target = shape_match.controller(obj.original)
        if target is None or target.bbe_shape.dimension != 'D2':
            return target, (point, direction)
        start = point + direction*max(1.e-5, point.length*3.e-7, rv.view_distance*1.e-6)
    return None, None


def samples(boundaries):
    """Split long straight edges before wrapping. Keep every original corner."""
    loops = []
    edges = []
    offset = 0
    for loop in boundaries:
        points = np.asarray(loop, dtype=float)
        if len(points) < 3:
            continue
        steps = np.roll(points, -1, axis=0) - points
        length = np.linalg.norm(steps, axis=1)
        counts = np.maximum(1, np.ceil(length*128/max(1.e-9, length.sum())).astype(int))
        starts = np.cumsum(counts)-counts
        ids = np.repeat(np.arange(len(points)), counts)
        index = np.arange(len(ids))
        t = (index-starts[ids])/counts[ids]
        loops.append(points[ids] + t[:, None]*steps[ids])
        edges.append(offset + np.column_stack((index, np.roll(index, -1))))
        offset += len(ids)
    if not loops:
        raise ValueError('There is no outline to wrap on this shape.')
    return np.concatenate(loops), np.concatenate(edges)


class Preview:
    def __init__(self, root):
        from .shape_layers import boundaries
        self.owner = root
        self.view = None
        self.samples, self.edges = samples(boundaries(root))
        self.surfaces = {}
        self.clear()

    def clear(self):
        self.target = self.plan = self.batch = self.key = self.bounds = None
        self.label = 'Pick a round 3D shape'
        self.hint = 'Hover over a sphere or ellipsoid'

    def update(self, context, xy, follow):
        self.view = context.region_data.perspective_matrix.copy()
        from .shape_studio import rect
        x, y, w, h, _ = rect(context, self.owner)
        if xy is None or (x <= xy[0] <= x+w and y <= xy[1] <= y+h) or any(
                r.type != 'WINDOW' and r.x <= context.region.x+xy[0] < r.x+r.width and
                r.y <= context.region.y+xy[1] < r.y+r.height for r in context.area.regions):
            self.clear()
            return
        target, ray = shell_hit(context, xy)
        if target is None:
            self.clear()
            return
        uid = target.session_uid
        stamp = (uid, tuple(shapes.encode(target.matrix_world)),
                 shape_deform.dimensions(target.bbe_shape))
        key = (stamp, xy if follow else None, tuple(shapes.encode(self.view)))
        if self.key == key:
            return
        self.clear()
        self.key = key
        try:
            if stamp not in self.surfaces:
                try:
                    self.surfaces[stamp] = shape_match.measure(context, self.owner, target)
                except ValueError as exc:
                    self.surfaces[stamp] = str(exc)
            surface = self.surfaces[stamp]
            if isinstance(surface, str):
                raise ValueError(surface)
            world, match = shape_match.placement(context, self.owner, target,
                                                 surface=surface, ray=ray if follow else None)
            pos, _ = shape_match.transport(self.samples, match['curvature'], validate=True)
        except ValueError as exc:
            self.label = 'Cannot wrap here'
            self.hint = str(exc)
            return
        m = np.asarray(world)
        self.points = pos @ m[:3, :3].T + m[:3, 3]
        # Perspective clipping is handled by the GPU. Avoid accepting a
        # match entirely outside the visible view, e.g. when zoomed in.
        view = np.asarray(self.view)
        clip = self.points @ view[:, :3].T + view[:, 3]
        if not np.isfinite(clip).all() or any(
                np.all(sign*clip[:, i] > clip[:, 3]) for i in range(3) for sign in (-1, 1)):
            self.label = 'Outline outside the view'
            self.hint = 'Zoom out or hold Ctrl to aim'
            return
        visible = clip[:, 3] > 1.e-7
        if visible.any():
            xy = clip[visible, :2]/clip[visible, 3:4]
            pixels = (1+xy)*(.5*np.array([context.region.width, context.region.height]))
            self.bounds = (*pixels.min(axis=0), *pixels.max(axis=0))
        self.target, self.plan = target, (world, match)
        name = target.name.removeprefix('Shapes | ')[:20]
        self.label = name + ('  ·  At pointer' if follow else '  ·  Aligned')
        self.hint = 'Click to wrap  ·  ' + ('Release Ctrl to align' if follow else 'Hold Ctrl to aim')
        if not follow:
            rv = context.region_data
            eye = rv.view_matrix.inverted().translation
            toward_eye = eye-world.translation if rv.is_perspective else rv.view_matrix[2].xyz
            if toward_eye.dot(world.col[2].xyz)*match['curvature'][8] < 0:
                self.label = name+'  ·  Far side'
                self.hint = 'Orbit to see or hold Ctrl to aim'

    def caption(self, context, mouse, w, h):
        """Avoid covering the outline when the pointer is close to it."""
        scale = context.preferences.system.ui_scale
        width, height = context.region.width, context.region.height
        x, y = mouse
        x = max(2, min(x+26*scale, width-w-3))
        y = y-h-18*scale if y>h+20*scale else y+36*scale
        if self.bounds is not None:
            left, bottom, right, top = self.bounds
            gap = scale*12
            if x<right+gap and x+w>left-gap and y<top+gap and y+h>bottom-gap:
                if right+gap+w < width:
                    x = right+gap
                elif left-gap-w > 0:
                    x = left-gap-w
                elif bottom-gap-h > 0:
                    y = bottom-gap-h
                elif top+gap+h < height:
                    y = top+gap
        return x, y

    def draw(self, context):
        if self.plan is None:
            return
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        if self.batch is None:
            self.batch = batch_for_shader(shader, 'LINES', {'pos': self.points.tolist()},
                                          indices=self.edges.tolist())
        blend = gpu.state.blend_get()
        depth = gpu.state.depth_test_get()
        mask = gpu.state.depth_mask_get()
        try:
            gpu.state.blend_set('ALPHA')
            gpu.state.depth_mask_set(False)
            shader.bind()
            shader.uniform_float('viewportSize', (context.region.width, context.region.height))
            # Keep a fine trace behind the original artwork. The exposed
            # silhouette gets a high contrast stroke over light or dark tiles.
            for test, width, color in (('NONE', 1.6, (.08, .82, 1., .52)),
                                       ('LESS_EQUAL', 5., (.015, .025, .04, .92)),
                                       ('LESS_EQUAL', 2.7, (.1, .92, 1., 1.))):
                gpu.state.depth_test_set(test)
                shader.uniform_float('lineWidth', width*context.preferences.system.ui_scale)
                shader.uniform_float('color', color)
                self.batch.draw(shader)
        finally:
            gpu.state.depth_mask_set(mask)
            gpu.state.depth_test_set(depth)
            gpu.state.blend_set(blend)
