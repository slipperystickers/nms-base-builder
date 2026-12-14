"""Highlight the picked mesh face, joining coplanar triangles as in Align Geometry."""
from time import perf_counter

import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon

from .alignment_tools import flat_patch
from .curve_surface import Surface
from .viewport_cutaway import scene_pick


def triangles(points):
    if len(points) == 3:
        return points
    return [points[i] for tri in tessellate_polygon([points]) for i in tri]


def visible_hit(context, mouse):
    region, rv = context.region, context.region_data
    origin = view3d_utils.region_2d_to_origin_3d(region, rv, mouse)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv, mouse)
    return scene_pick(context.scene, context.evaluated_depsgraph_get(), origin, direction)


class FaceHover:
    def __init__(self, targets):
        self.targets = frozenset(targets)
        self.key = None
        self.index = None
        self.surface = None
        self.tree = None
        self.faces = ()
        self.work = None
        self.location = None
        self.normal = None
        self.fill = self.border = ()
        self.batches = None

    def clear(self):
        self.index = self.work = self.location = self.normal = None
        self.faces = ()
        self.fill = self.border = ()
        self.batches = None

    def update(self, context, mouse):
        graph = context.evaluated_depsgraph_get()
        hit, point, normal, index, obj, matrix = visible_hit(context, mouse)
        if not hit or obj.original not in self.targets or obj.type != 'MESH' or not obj.visible_get(viewport=context.space_data):
            self.clear()
            return
        mesh = obj.evaluated_get(graph).data
        key = (obj.session_uid, mesh.as_pointer(), tuple(v for row in matrix for v in row))
        if self.key != key:
            self.clear()
            self.key = key
            self.surface = self.tree = None
        if obj.modifiers or not 0 <= index < len(mesh.polygons):
            # The scene ray can return an original face index for evaluated geometry.
            if self.tree is None:
                self.tree = BVHTree.FromPolygons([matrix @ v.co for v in mesh.vertices],
                                                [tuple(p.vertices) for p in mesh.polygons])
            _, _, index, _ = self.tree.find_nearest(point)
            if index is None:
                self.clear()
                return
        self.location = point
        self.normal = normal
        if index in self.faces:
            self.index = index
            return
        # Show the exact polygon immediately. Expand to the flat face while idle.
        vertices = [matrix @ mesh.vertices[i].co for i in mesh.polygons[index].vertices]
        self.fill = triangles(vertices)
        self.border = [p for edge in zip(vertices, vertices[1:] + vertices[:1]) for p in edge]
        self.faces = {index}
        self.index = index
        self.batches = None
        self.work = self.expand(mesh, matrix.copy(), index)
        self.due = perf_counter() + .08

    def expand(self, mesh, matrix, index):
        if self.surface is None:
            surface = Surface.__new__(Surface)
            yield from surface.build_steps(mesh, matrix)
            self.surface = surface
        surface = self.surface
        faces = yield from flat_patch(surface, index)
        if len(faces) == 1:
            return
        fill = []
        for count, face in enumerate(faces):
            fill.extend(triangles([surface.vertices[i] for i in surface.faces[face]]))
            if count % 256 == 0:
                yield
        self.fill = fill
        self.border = [surface.vertices[i] for edge in surface.boundary(faces) for i in edge]
        self.faces = faces
        self.batches = None

    def advance(self):
        if self.work is None or perf_counter() < self.due:
            return False
        deadline = perf_counter() + .004
        try:
            while perf_counter() < deadline:
                next(self.work)
        except StopIteration:
            self.work = None
            return True
        except ReferenceError:
            # Blender can invalidate evaluated geometry while navigating or animating.
            self.clear()
            self.key = self.surface = self.tree = None
            return True
        return False

    def draw(self, context):
        if not self.fill:
            return
        face = gpu.shader.from_builtin('UNIFORM_COLOR')
        line = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        if self.batches is None:
            self.batches = (batch_for_shader(face, 'TRIS', {'pos': self.fill}),
                            batch_for_shader(line, 'LINES', {'pos': self.border}))
        blend = gpu.state.blend_get()
        depth = gpu.state.depth_test_get()
        mask = gpu.state.depth_mask_get()
        try:
            gpu.state.blend_set('ALPHA')
            gpu.state.depth_test_set('LESS_EQUAL')
            gpu.state.depth_mask_set(False)
            with gpu.matrix.push_pop():
                # Lift the tint just above its source surface to avoid depth flicker.
                epsilon = max(1e-5, context.region_data.view_distance * .00002)
                gpu.matrix.translate(self.normal * epsilon)
                face.bind()
                face.uniform_float('color', (.16, .76, 1., .38))
                self.batches[0].draw(face)
                line.bind()
                line.uniform_float('color', (.35, .91, 1., 1.))
                line.uniform_float('viewportSize', (context.region.width, context.region.height))
                line.uniform_float('lineWidth', 2.5 * context.preferences.system.ui_scale)
                self.batches[1].draw(line)
        finally:
            gpu.state.depth_mask_set(mask)
            gpu.state.depth_test_set(depth)
            gpu.state.blend_set(blend)

