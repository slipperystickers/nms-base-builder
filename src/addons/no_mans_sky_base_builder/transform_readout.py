"""Move the native tool-header measurement below BBE's viewport controls."""
from time import perf_counter
import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.presets import draw_texture_2d

_readouts = {}
_slow_reads = 0


def _record_read(seconds):
    # Relocating the header can synchronize the CPU with pending GPU work.
    # Allow a cold first frame. Repeated stalls leave Blender's header intact.
    global _slow_reads
    _slow_reads = min(3, _slow_reads + 1) if seconds > .025 else max(0, _slow_reads - 1)
    return _slow_reads >= 3


def _native_header(context):
    if _slow_reads >= 3:
        return True
    addon = context.preferences.addons.get(__package__)
    return addon is not None and getattr(addon.preferences, 'bbe_native_transform_readout', False)


_transform_ops = {'TRANSFORM_OT_rotate', 'TRANSFORM_OT_translate', 'TRANSFORM_OT_resize',
                  'TRANSFORM_OT_transform', 'TRANSFORM_OT_trackball'}


# Only the native overlay pass can suppress Blender's per-object constraint
# lines. Scope its lifetime to an interactive transform in the originating view.
_pending_views = {}
_hidden_views = {}
_native_only = False


def transform_running(window):
    return any(op and op.bl_idname in _transform_ops for op in window.modal_operators)


@persistent
def transform_update(scene, _depsgraph):
    ctx = bpy.context
    if (ctx.window and ctx.area and ctx.area.type == 'VIEW_3D'
            and ctx.scene == scene and transform_running(ctx.window)):
        _pending_views[ctx.window.as_pointer()] = ctx.space_data.as_pointer()


def update_overlays():
    # Store only identities across UI ticks. RNA objects can be replaced by undo.
    windows = bpy.context.window_manager.windows
    closed = set(_hidden_views.values()) - {win.as_pointer() for win in windows}
    for key in closed:
        restore_overlays(key)
        _pending_views.pop(key, None)
    for win in windows:
        key = win.as_pointer()
        spaces = [area.spaces.active for area in win.screen.areas if area.type == 'VIEW_3D']
        active = win.view_layer.objects.active
        if (not _native_only and active and active.mode == 'OBJECT' and active.type == 'MESH'
                and win.scene.transform_orientation_slots[0].type == 'LOCAL'
                and win.scene.tool_settings.transform_pivot_point == 'INDIVIDUAL_ORIGINS' and
                any(tag in active for tag in ('ObjectID', 'GroupID', 'curve_parent', 'bbe_curve_parent',
                                              'CurveID', 'bbe_curve_id')) and transform_running(win)):
            # A gizmo can start its transform before the first depsgraph update.
            studio = win.scene.get('bbe_curve_transform_session')
            if len(spaces) > 1 and key not in _pending_views and studio:
                area = next((a for a in win.screen.areas if str(a.as_pointer()) == studio['area']), None)
                if area and area.type == 'VIEW_3D':
                    _pending_views[key] = area.spaces.active.as_pointer()
            target = spaces[0] if len(spaces) == 1 else next(
                (space for space in spaces if space.as_pointer() == _pending_views.get(key)), None)
            if target and target.overlay.show_overlays:
                # Only multiple local axes need guide suppression. Keep Blender's
                # native outlines and grid for individual parts and prefabs.
                if target.region_3d.use_clip_planes or target.shading.type == 'WIREFRAME':
                    continue
                selected = win.view_layer.objects.selected
                if len(selected) < 2 or any(obj.type != 'MESH' or obj.display_type in {'WIRE', 'BOUNDS'}
                                            for obj in selected):
                    continue
                target.overlay.show_overlays = False
                _hidden_views[target.as_pointer()] = key
        else:
            restore_overlays(key)
            _pending_views.pop(key, None)
    if _hidden_views:
        return .025
    return None


def restore_overlays(window_key=None):
    pending = {ptr for ptr, key in _hidden_views.items() if window_key is None or key == window_key}
    if not pending:
        return
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == 'VIEW_3D' and space.as_pointer() in pending:
                    space.overlay.show_overlays = True
    from . import transform_outline
    for ptr in pending:
        transform_outline.release(ptr)
        del _hidden_views[ptr]


@persistent
def restore_before_save(*_):
    restore_overlays()


@persistent
def clear(*_):
    global _slow_reads
    _slow_reads = 0
    if bpy.app.timers.is_registered(update_overlays):
        bpy.app.timers.unregister(update_overlays)
    restore_overlays()
    _pending_views.clear()
    _readouts.clear()
    from . import transform_grid, transform_outline
    transform_grid.clear()
    transform_outline.clear()


def _texture(pixels):
    values = pixels.astype('float32') / 255
    data = gpu.types.Buffer('FLOAT', values.size, values.ravel())
    return gpu.types.GPUTexture((pixels.shape[1], pixels.shape[0]), format='RGBA8', data=data)


def header(context, key, relocate):
    """Return True only after capturing and erasing the native measurement."""
    area_key = key[:2]
    cached = _readouts.get(area_key)
    moved = False
    if not relocate or not transform_running(context.window) or _native_header(context):
        if _readouts.pop(area_key, None) is None:
            return False
    else:
        import numpy as np
        region = context.region
        vx, vy, vw, vh = gpu.state.viewport_get()
        width, height = min(region.width, vw), min(region.height, vh)
        if width < 3 or height < 3:
            return
        # Read only the short header row, while a transform owns it. Reuse the
        # exact snapped/typed text, signs, units and language from Blender.
        started = perf_counter()
        buffer = gpu.state.active_framebuffer_get().read_color(vx, vy, width, height, 4, 0, 'UBYTE')
        if _record_read(perf_counter() - started):
            _readouts.clear()
            context.area.tag_redraw()
            return False
        buffer.dimensions = width * height * 4
        pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
        columns = np.flatnonzero(np.any(pixels != pixels[:, :1], axis=(0, 2)))
        if not columns.size:
            return
        pad = round(5 * context.preferences.system.ui_scale)
        start, end = max(0, columns[0] - pad), min(width, columns[-1] + pad + 1)
        crop = pixels[:, start:end].copy()
        signature = crop.tobytes()
        changed = cached is None or cached[1] != signature or cached[2].width != end-start or cached[2].height != height
        if changed:
            cached = _readouts[area_key] = key[2], signature, _texture(crop), _texture(pixels[:, :1])
        # Replace the original badge with the untouched margin of its own
        # framebuffer. Copy alpha as well for Blender's transparent headers.
        previous = gpu.state.blend_get()
        try:
            gpu.state.blend_set('NONE')
            draw_texture_2d(cached[3], (int(start), 0), int(end-start), height)
        finally:
            gpu.state.blend_set(previous)
        if not changed:
            return True
        moved = True

    for region in context.area.regions:
        if region.type == 'WINDOW':
            region.tag_redraw()
    return moved


def position(context, texture):
    from . import asset_strip
    region = context.region
    left, right, top = 0, region.width, region.height
    for other in context.area.regions:
        if other.width <= 1 or other.height <= 1:
            continue
        if other.type in {'TOOL_HEADER', 'HEADER'} and other.y > region.y + region.height / 2:
            top = min(top, other.y - region.y)
        elif other.type == 'UI' and context.space_data.show_region_ui:
            right = min(right, other.x - region.x)
        elif other.type == 'TOOLS' and context.space_data.show_region_toolbar:
            left = max(left, other.x + other.width - region.x)
    strip = asset_strip._states.get(asset_strip.key(context), {})
    if strip.get('enabled') and strip.get('bounds') and asset_strip.visible(context):
        x, y, w, _ = strip['bounds']
        left, right, top = max(left, x), min(right, x+w), min(top, y)
    pad = 4 * context.preferences.system.ui_scale
    width = min(texture.width, max(1, right-left-2*pad))
    height = texture.height * width / texture.width
    return (round(left+(right-left-width)/2), max(0, round(top-height-pad))), width, height


def draw_alignment_grid():
    # Blender gates its per-object guides and floor grid with one overlay flag.
    # Only replace the grid in a view where BBE suppressed those guides.
    global _native_only
    if _native_only or bpy.context.space_data.as_pointer() not in _hidden_views:
        return
    from . import transform_grid, transform_outline
    try:
        transform_grid.draw(bpy.context)
        if bpy.context.space_data.overlay.show_outline_selected:
            transform_outline.draw(bpy.context)
    except (RuntimeError, MemoryError, SystemError) as exc:
        # The overlay timer restores Blender's drawing outside the draw callback.
        _native_only = True
        print('BBE falling back to native transform overlays:', exc)


def draw():
    context = bpy.context
    if not bpy.app.timers.is_registered(update_overlays) and transform_running(context.window):
        bpy.app.timers.register(update_overlays, first_interval=0)
    cached = _readouts.get((context.window.as_pointer(), context.area.as_pointer()))
    if cached and context.space_data.show_region_tool_header and context.space_data.show_region_header:
        texture = cached[2]
        xy, width, height = position(context, texture)
        previous = gpu.state.blend_get()
        try:
            gpu.state.blend_set('ALPHA_PREMULT')
            draw_texture_2d(texture, xy, width, height)
        finally:
            gpu.state.blend_set(previous)
