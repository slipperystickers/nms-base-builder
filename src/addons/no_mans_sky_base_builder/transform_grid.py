"""World-aligned placement grid for local/individual transforms with axis guides suppressed."""
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Color, Matrix

_surface = None
_axis = None


def clear():
    global _surface, _axis
    _surface = _axis = None


def _surface_batch():
    global _surface
    if _surface is None:
        interface = gpu.types.GPUStageInterfaceInfo("bbe_transform_grid_plane")
        interface.smooth('VEC2', 'uv')
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, 'VEC2', 'corner')
        info.vertex_out(interface)
        info.fragment_out(0, 'VEC4', 'pixel')
        info.push_constant('MAT4', 'projection')
        info.push_constant('VEC4', 'plane')  # View centre, extent, world units per grid cell.
        info.push_constant('VEC2', 'levels')  # Subdivisions and minimum visible level.
        info.push_constant('VEC4', 'minorTint')
        info.push_constant('VEC4', 'majorTint')
        info.vertex_source("""
            void main() {
                vec2 world = plane.xy + corner * plane.z;
                uv = world / plane.w;
                gl_Position = projection * vec4(world, 0.0, 1.0);
            }
        """)
        info.fragment_source("""
            float lines(vec2 coord, vec2 footprint) {
                vec2 distancePx = abs(fract(coord + 0.5) - 0.5) / footprint;
                return clamp(1.0 - min(distancePx.x, distancePx.y), 0.0, 1.0);
            }
            void main() {
                vec2 footprint = max(fwidth(uv), vec2(0.000001));
                float subdivisions = levels.x;
                float level = log(max(0.000001, min(footprint.x, footprint.y) * 10.0))
                              / log(subdivisions);
                level = max(level, levels.y);
                float stepSize = pow(subdivisions, floor(level));
                vec2 coord = uv / stepSize;
                vec2 width = footprint / stepSize;
                float minor = lines(coord, width) * (1.0 - fract(level));
                float major = lines(coord / subdivisions, width / subdivisions);
                pixel = mix(minorTint, majorTint, major);
                pixel.a *= max(minor, major);
            }
        """)
        shader = gpu.shader.create_from_info(info)
        batch = batch_for_shader(shader, 'TRI_STRIP', {'corner': [(-1,-1), (1,-1), (-1,1), (1,1)]})
        _surface = shader, batch
    return _surface


def _grid_color(rgba):
    return (*Color(rgba[:3]).from_srgb_to_scene_linear(), rgba[3])


def draw(context):
    global _axis
    view = context.region_data
    space = context.space_data
    overlay = space.overlay
    theme = context.preferences.themes[0]
    # The floor is XY in free views, and parallel to the screen in aligned views.
    aligned = view.is_orthographic_side_view
    normal = max(range(3), key=lambda i: abs(view.view_matrix[2][i])) if aligned else 2
    u, v = (i for i in range(3) if i != normal)
    center = view.view_matrix.inverted().translation
    extent = 4 * (space.clip_end + view.view_distance)
    axes = Matrix.Identity(4)
    basis = Matrix([axes[i] for i in (u, v, normal, 3)]).transposed()
    show_grid = overlay.show_ortho_grid if aligned else overlay.show_floor
    blend, depth, write = gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    try:
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('LESS_EQUAL')
        gpu.state.depth_mask_set(False)
        if show_grid:
            shader, batch = _surface_batch()
            shader.bind()
            shader.uniform_float('projection', view.perspective_matrix @ basis)
            shader.uniform_float('plane', (center[u], center[v], extent, max(1e-8, overlay.grid_scale_unit)))
            shader.uniform_float('levels', (max(2, overlay.grid_subdivisions), -8 if aligned else 0))
            shader.uniform_float('minorTint', _grid_color(theme.view_3d.grid))
            shader.uniform_float('majorTint', _grid_color(theme.view_3d.grid_major))
            batch.draw(shader)
        if _axis is None:
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            _axis = shader, batch_for_shader(shader, 'LINES', {'pos': [(-1,0,0), (1,0,0)]})
        shader, batch = _axis
        for i, name in enumerate('xyz'):
            if (aligned and i == normal) or not getattr(overlay, 'show_axis_' + name):
                continue
            matrix = Matrix.Identity(4)
            matrix.col[0] = tuple(extent if j == i else 0 for j in range(4))
            matrix.translation[i] = center[i]
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(matrix)
                shader.bind()
                shader.uniform_float('color', _grid_color((*getattr(theme.user_interface, 'axis_' + name)[:3], 1)))
                batch.draw(shader)
    finally:
        gpu.state.depth_mask_set(write)
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)
