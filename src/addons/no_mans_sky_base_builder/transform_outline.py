"""Keep the selection visible when local, individual transforms hide Blender's guides."""
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Color

from .build_analysis import mesh_batch

_programs = None
_views = {}


def release(space):
    _views.pop(space, None)


def clear():
    global _programs
    _views.clear()
    _programs = None


def programs():
    global _programs
    if _programs is None:
        # A separate depth buffer keeps the silhouette visible inside other
        # objects. Per-piece IDs preserve edges between adjacent selected parts.
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, 'VEC3', 'position')
        info.push_constant('MAT4', 'mvp')
        info.push_constant('VEC4', 'identifier')
        info.fragment_out(0, 'VEC4', 'pixel')
        info.vertex_source('void main() { gl_Position = mvp * vec4(position, 1.0); }')
        info.fragment_source('void main() { pixel = identifier; }')
        mask = gpu.shader.create_from_info(info)

        interface = gpu.types.GPUStageInterfaceInfo('bbe_outline_position')
        interface.smooth('VEC2', 'uv')
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, 'VEC2', 'corner')
        info.vertex_out(interface)
        info.sampler(0, 'FLOAT_2D', 'labels')
        info.push_constant('VEC4', 'tint')
        info.push_constant('INT', 'radius')
        info.fragment_out(0, 'VEC4', 'pixel')
        info.vertex_source("""
            void main() {
                uv = corner * 0.5 + 0.5;
                gl_Position = vec4(corner, 0.0, 1.0);
            }
        """)
        info.fragment_source("""
            vec2 sampleID(ivec2 p) {
                return texelFetch(labels, clamp(p, ivec2(0), textureSize(labels, 0)-1), 0).rg;
            }
            void main() {
                ivec2 p = ivec2(uv * vec2(textureSize(labels, 0)));
                ivec2 x = ivec2(radius, 0), y = ivec2(0, radius);
                vec2 id = sampleID(p);
                if (id == sampleID(p-x) && id == sampleID(p+x) &&
                    id == sampleID(p-y) && id == sampleID(p+y)) discard;
                pixel = tint;
            }
        """)
        edge = gpu.shader.create_from_info(info)
        quad = batch_for_shader(edge, 'TRI_STRIP', {'corner': [(-1,-1), (1,-1), (-1,1), (1,1)]})
        _programs = mask, edge, quad
    return _programs


def draw(context):
    mask, edge, quad = programs()
    viewport, scissor = gpu.state.viewport_get(), gpu.state.scissor_get()
    size = viewport[2:]
    key = context.space_data.as_pointer()
    target, batches = _views.get(key, (None, {}))
    if target is None or (target.width, target.height) != size:
        target = gpu.types.GPUOffScreen(*size, format='RGBA8')
        _views[key] = target, batches
    projection = context.region_data.perspective_matrix
    depsgraph = context.evaluated_depsgraph_get()
    blend, depth, write = gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    try:
        try:
            with target.bind():
                gpu.state.viewport_set(0, 0, *size)
                gpu.state.scissor_set(0, 0, *size)
                gpu.state.blend_set('NONE')
                gpu.state.depth_mask_set(True)
                gpu.state.depth_test_set('LESS_EQUAL')
                gpu.state.active_framebuffer_get().clear(color=(0,0,0,0), depth=1.0)
                mask.bind()
                for i, obj in enumerate(context.selected_objects, 1):
                    if obj.type != 'MESH':
                        continue
                    evaluated = obj.evaluated_get(depsgraph)
                    mesh = evaluated.data
                    # Only transforms change during a drag. Share a single batch
                    # across linked copies and drop it when the drag ends.
                    uid = mesh.as_pointer()
                    if uid not in batches:
                        batches[uid] = mesh_batch(mesh, mask)
                    if batches[uid]:
                        mask.uniform_float('mvp', projection @ evaluated.matrix_world)
                        mask.uniform_float('identifier', ((i & 255)/255, (i >> 8)/255, 0, 1))
                        batches[uid].draw(mask)
        finally:
            gpu.state.viewport_set(*viewport)
            gpu.state.scissor_set(*scissor)
        gpu.state.depth_mask_set(False)
        gpu.state.depth_test_set('NONE')
        gpu.state.blend_set('ALPHA')
        theme = context.preferences.themes[0].view_3d
        edge.bind()
        edge.uniform_sampler('labels', target.texture_color)
        edge.uniform_float('tint', (*Color(theme.transform[:3]).from_srgb_to_scene_linear(), .9))
        edge.uniform_int('radius', max(1, round(context.preferences.system.ui_scale)))
        quad.draw(edge)
    finally:
        gpu.state.depth_mask_set(write)
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)