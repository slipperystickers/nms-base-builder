"""Per-build cable distance rules. Distances are between native sockets."""
import json
import math
import uuid

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

from . import cable_connections as cables, undo_guard
from .utils import mirror_pivot

LIMIT = 9.9
# Leave a tenth of a millimetre for Blender's float transforms and export.
STEP = LIMIT - .0001
RELAY = 'U_MINIPORTAL'  # Each half of the relay needs its own electrical socket.
PENDING = {}
# IDs and lookup names only. Blender invalidates object references on restore.
_history_cables = {}
_busy = False

# Undo can restore a scene snapshot from before the first placement. An
# answered prompt belongs to the build, even when its last cable is gone.
_session_modes = {}


def build_key(scene):
    return scene.session_uid, scene.get('bbe_cable_build_session', '')


def start_build(scene):
    scene['bbe_cable_build_session'] = uuid.uuid4().hex
    scene.bbe_cable_distance_mode = 'UNKNOWN'


def remember_mode(scene, value):
    scene.bbe_cable_distance_mode = value
    if value == 'UNKNOWN':
        _session_modes.pop(build_key(scene), None)
    else:
        _session_modes[build_key(scene)] = value


def mode(scene):
    value = scene.bbe_cable_distance_mode
    if value == 'UNKNOWN':
        return _session_modes.get(build_key(scene), value)
    return value


CHOICES = [('NORMAL', 'Normal', 'Unrestricted cable length'),
           ('COLLISION_SAFE', 'Collision Safe Distances', 'Split existing and new runs at 9.9 m')]

RECOMMENDATION = '*Recommended for Corvettes'


def draw_mode(layout, context):
    layout.label(text='Cable distances')
    row = layout.row(align=True)
    for key, label, _ in CHOICES:
        row.operator('bbe.set_cable_build_mode', text=label, depress=mode(context.scene) == key).mode = key


# Only these placement operators may be resumed from the first-cable menu.
RESUME = {'bbe.start_cable_connection': 'INVOKE_DEFAULT', 'object.nms_connect': 'EXEC_DEFAULT',
          'object.nms_divide': 'EXEC_DEFAULT', 'bbe.circuit_library': 'EXEC_DEFAULT', 'bbe.add_door_proximity': 'EXEC_DEFAULT'}

def prompt(context, identifier, **values):
    if bpy.app.background or mode(context.scene) != 'UNKNOWN':
        return False
    from contextlib import nullcontext
    from .tools.asset_browser_operators import placement_view
    with (nullcontext() if context.area and context.area.type == 'VIEW_3D' else placement_view(context)):
        bpy.ops.bbe.choose_cable_build_mode('INVOKE_DEFAULT', resume=identifier, values=json.dumps(values))
    return True


class ChooseCableMode(bpy.types.Operator):
    bl_idname = 'bbe.choose_cable_build_mode'
    bl_label = 'Choose cable distances'
    bl_options = {'INTERNAL'}
    resume: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    values: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        if context.area is None or context.area.type != 'VIEW_3D':
            return {'CANCELLED'}
        close_chooser()
        self.area, self.window, self.scene = context.area, context.window, context.scene
        self.workspace = context.workspace
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        self.anchor = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
        self.scale = max(.65, context.preferences.system.ui_scale * .88)
        self.active_row = self.pressed_row = None
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_canvas, (), 'WINDOW', 'POST_PIXEL')
        global _chooser
        _chooser = self
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def bounds(self):
        s = min(self.scale, self.region.width / 322, self.region.height / 188)
        w, h = 302 * s, 168 * s
        x = max(8*s, min(self.anchor[0] - 28*s, self.region.width - w - 8*s))
        y = max(8*s, min(self.anchor[1] - h - 6*s, self.region.height - h - 8*s))
        return x, y, w, h, s

    def row_bounds(self, index):
        x, y, w, _, s = self.bounds()
        return x+10*s, y+(77 if index == 0 else 9)*s, w-20*s, (46 if index == 0 else 64)*s

    def draw_canvas(self):
        import gpu
        from . import curve_widgets as ui, styled_ui as art, i18n
        ctx = bpy.context
        if ctx.window != self.window or ctx.area != self.area or ctx.region != self.region:
            return
        art.theme(ctx)
        x, y, w, h, s = self.bounds()
        with ui.canvas(ctx):
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            art.panel(shader, x, y, w, h, s)
            art.image(art.icon('cable'), x+15*s, y+h-30*s, 18*s, 18*s)
            ui.text(i18n.interface(self.bl_label), x+41*s, y+h-27*s, 15*s, art.TEXT)
            for index, (_, label, detail) in enumerate(CHOICES):
                bx, by, bw, bh = self.row_bounds(index)
                focus = self.active_row == index
                ui.rounded(shader, bx, by, bw, bh, 7*s, art.ACCENT if focus else art.EDGE)
                ui.rounded(shader, bx+s, by+s, bw-2*s, bh-2*s, 6*s, art.HOVER if focus else art.SURFACE)
                art.image(art.icon(('cable', 'git-branch-plus')[index]), bx+12*s, by+13*s, 20*s, 20*s)
                ui.text(i18n.interface(label), bx+44*s, by+bh-21*s, 13*s, art.TEXT)
                ui.text(i18n.interface(detail), bx+44*s, by+bh-38*s, 11*s, art.MUTED)
                if index == 1:
                    ui.text(i18n.interface(RECOMMENDATION), bx+44*s, by+8*s, 11*s, art.TEXT)

    def hit_row(self, event):
        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        for index in range(len(CHOICES)):
            left, bottom, width, height = self.row_bounds(index)
            if left <= x <= left + width and bottom <= y <= bottom + height:
                return index
        return None

    def modal(self, context, event):
        if (not self.handle or context.scene != self.scene or context.workspace != self.workspace
                or event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}):
            self.cancel(context)
            return {'CANCELLED'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFTMOUSE'}:
            self.active_row = self.hit_row(event)
            self.area.tag_redraw()
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                if self.active_row is None:
                    self.cancel(context)
                    return {'CANCELLED'}
                self.pressed_row = self.active_row
            elif event.value == 'RELEASE':
                # Both launchers open on press. Only a fresh click in this menu counts.
                if self.active_row is not None and self.pressed_row == self.active_row:
                    return self.choose(context)
                self.pressed_row = None
        elif event.value == 'PRESS':
            if event.type in {'UP_ARROW', 'HOME'}:
                self.active_row = 0
            elif event.type in {'DOWN_ARROW', 'END'}:
                self.active_row = 1
            elif event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and self.active_row is not None:
                return self.choose(context)
            self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def choose(self, context):
        key = CHOICES[self.active_row][0]
        self.cancel(context)
        with context.temp_override(window=self.window, area=self.area, region=self.region):
            return bpy.ops.bbe.set_cable_build_mode('EXEC_DEFAULT', True, mode=key, resume=self.resume,
                                                   values=self.values, scene_name=self.scene.name)

    def cancel(self, context):
        global _chooser
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW')
            self.handle = None
            if self.area in self.window.screen.areas[:]:
                self.area.tag_redraw()
        if _chooser is self:
            _chooser = None


_chooser = None


def close_chooser():
    if _chooser is not None:
        _chooser.cancel(bpy.context)


class SetCableMode(bpy.types.Operator):
    bl_idname = 'bbe.set_cable_build_mode'
    bl_label = 'Set Cable Mode'
    bl_description = 'Remember how cables should be placed and stretched in this build'
    bl_options = {'UNDO', 'INTERNAL'}
    mode: bpy.props.EnumProperty(items=CHOICES)
    resume: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    values: bpy.props.StringProperty(default='{}', options={'HIDDEN', 'SKIP_SAVE'})
    scene_name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        if properties.mode == 'COLLISION_SAFE':
            return f"{CHOICES[1][2]}. {RECOMMENDATION}"
        return CHOICES[0][2]

    def execute(self, context):
        if self.scene_name and context.scene.name != self.scene_name:
            return {'CANCELLED'}
        previous = mode(context.scene)
        remember_mode(context.scene, self.mode)
        if self.mode == 'COLLISION_SAFE' and previous != 'COLLISION_SAFE':
            for obj in context.scene.objects:
                if obj.get('ObjectID') in cables.KINDS:
                    PENDING[obj.session_uid] = obj.name
            flush(context.scene)
        if self.resume in RESUME:
            section, name = self.resume.split('.')
            op = getattr(getattr(bpy.ops, section), name)
            values = json.loads(self.values)
            if self.resume == 'bbe.start_cable_connection':
                values['launch_ready'] = False  # resume after the popup closes
            op(RESUME[self.resume], **values)
        return {'FINISHED'}


def direction_frame(source):
    from . import builder_v2
    if source is not None and source.get('ObjectID') in cables.SRT_IDS:
        return source.matrix_world.to_quaternion().to_matrix().to_4x4()
    return builder_v2.X_ROT_90.copy()


def over_limit(distance):
    # Blender stores vectors as float32. An authored 9.9 m can read back a few
    # micrometres larger, including after a rigid rotation of the entire ship.
    return distance > LIMIT + .00001


def relay_frames(start, end, rotation):
    """Centre each upright relay pair on the route and limit actual cable spans."""
    delta = end - start
    distance = delta.length
    if not over_limit(distance):
        return
    forward = delta.normalized()
    up = Vector((0, 0, 1))
    heading = Vector((delta.x, delta.y, 0))
    if heading.length < .0001:
        # On a vertical run, inherit only the source's horizontal heading.
        heading = rotation.col[2].xyz
        heading.z = 0
        if heading.length_squared < 1e-8:
            heading = rotation.col[0].xyz.cross(up)
    heading.normalize()
    facing = Matrix((up.cross(heading), up, heading)).transposed().to_4x4()
    opposite = facing @ Matrix.Rotation(math.pi, 4, 'Y')
    offset = cables.PORTAL_SOCKET
    half_gap = heading * -offset.z
    # The incoming and outgoing ports straddle the route horizontally, even
    # on a vertical climb. Track the previous port relative to its midpoint.
    previous_offset = Vector((0, 0, 0))
    travelled = 0.0
    while over_limit((forward * (distance - travelled) - previous_offset).length):
        remaining = distance - travelled
        # Solve |forward * advance - gap| = STEP for the next midpoint.
        gap = previous_offset + half_gap
        along = gap.dot(forward)
        sideways = gap - forward * along
        advance = along + math.sqrt(STEP * STEP - sideways.length_squared)
        if advance + half_gap.length >= remaining - .0001:
            advance = remaining / 2
        travelled += advance
        midpoint = start + forward * travelled
        origin = midpoint - up * offset.y
        incoming, outgoing = facing.copy(), opposite.copy()
        incoming.translation = outgoing.translation = origin
        yield incoming, outgoing
        previous_offset = half_gap


def fractions(distance):
    if not over_limit(distance):
        return
    count = math.ceil((distance - .00001) / LIMIT)
    # At exact multiples use equally spaced cuts to avoid a sub-millimetre stub.
    stride = max(STEP, distance / count)
    for index in range(1, count):
        yield index * stride / distance


def split(cable, builder):
    kind = cable.get('ObjectID')
    if kind not in cables.KINDS:
        return
    start, end = cables.endpoints(cable)
    if start is None or end is None:
        return
    a, b = start.matrix_world.translation, end.matrix_world.translation
    distance = (b - a).length
    if not over_limit(distance):
        return
    # The move can already be on Blender's undo stack when the routing timer
    # creates new objects. Incremental undo can retain invalid material slots.
    undo_guard.track_generated_preview()
    _history_cables[cable.session_uid] = cable.name
    if kind != cables.TELEPORT:
        cables.subdivide(cable, fractions(distance), builder)
        return
    from . import builder_v2
    original = builder.get_builder_object_from_bpy_object(cable)
    current = original
    left = start
    created = []
    try:
        rotation = direction_frame(cables.attached_device(start))
        for frames in relay_frames(a, b, rotation):
            ports = []
            for frame in frames:
                part = builder_v2.add_part(RELAY, high_res=bpy.context.scene.bbe_detailed_proxies, builder_object=builder)
                device = part.object
                created.append(device)
                device.matrix_world = mirror_pivot.display_matrix(frame, RELAY) if mirror_pivot.is_normalized(device) else frame
                control = cables.make_control(builder, device.name + ' PORTAL_A', kind)
                created.append(control)
                cables.bind(control, device, 'PORTAL_A', kind)
                ports.append(control)
            current.build_rig(left, ports[0])
            left = ports[1]
            current = builder.add_part(kind, user_data=original.user_data, build_rigs=False)
            created.append(current.object)
        current.build_rig(left, end)
        bpy.context.view_layer.update()
    except Exception:
        original.build_rig(start, end)
        if created:
            bpy.data.batch_remove(created)
        raise


def preview_geometry(kind, start, end, owner):
    """World-space lines for the planned junctions and both doors of each relay."""
    segments = []
    if kind == cables.TELEPORT:
        prev = start
        for incoming, outgoing in relay_frames(start, end, direction_frame(owner)):
            segments.extend((prev, incoming @ cables.PORTAL_SOCKET))
            for frame in (incoming, outgoing):
                # The two outlines share a base. The projecting sill shows facing.
                profile = [(-.7, 0, .85), (.7, 0, .85), (.7, 0, 0),
                           (.7, 1.8, 0), (0, 2.15, 0), (-.7, 1.8, 0),
                           (-.7, 0, 0), (-.7, 0, .85)]
                outline = [frame @ Vector(v) for v in profile]
                for left, right in zip(outline, outline[1:]):
                    segments.extend((left, right))
            prev = outgoing @ cables.PORTAL_SOCKET
        if segments:
            segments.extend((prev, end))
    else:
        for f in fractions((end - start).length):
            point = start.lerp(end, f)
            for axis in ((.16,0,0), (0,.16,0), (0,0,.16)):
                offset = Vector(axis)
                segments.extend((point - offset, point + offset))
    return segments


def draw_move_preview():
    if not PENDING or _busy:
        return
    context = bpy.context
    if mode(context.scene) != 'COLLISION_SAFE':
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    for uid, name in tuple(PENDING.items()):
        obj = context.scene.objects.get(name)
        if obj is None or obj.session_uid != uid or not obj.visible_get():
            continue
        start, end = cables.endpoints(obj)
        if start is None or end is None:
            continue
        kind = obj['ObjectID']
        points = preview_geometry(kind, start.matrix_world.translation, end.matrix_world.translation,
                                  cables.attached_device(start))
        if points:
            shader.bind()
            shader.uniform_float('color', cables.COLORS[kind])
            batch_for_shader(shader, 'LINES', {'pos': points}).draw(shader)


def pending_updates(scene, depsgraph):
    if _busy or undo_guard.restoring or scene != bpy.context.scene or mode(scene) != 'COLLISION_SAFE':
        return
    for change in depsgraph.updates:
        obj = change.id.original
        if not isinstance(obj, bpy.types.Object) or obj.get('ObjectID') not in cables.KINDS:
            continue
        # LOC_DIFF drives Z scale from the two real sockets.
        if over_limit(change.id.scale.z) and 'end_control' in obj:
            PENDING[obj.session_uid] = obj.name
    schedule_check()


def schedule_check():
    if PENDING and not bpy.app.timers.is_registered(after_move):
        bpy.app.timers.register(after_move, first_interval=.05)


def after_move():
    wm = bpy.context.window_manager
    if wm.is_interface_locked or any(op and op.bl_idname.startswith('TRANSFORM_OT_')
            for win in wm.windows for op in win.modal_operators):
        return .08
    flush(bpy.context.scene)


def flush(scene):
    global _busy
    if _busy or not PENDING:
        return
    pending = dict(PENDING)
    PENDING.clear()
    if mode(scene) != 'COLLISION_SAFE':
        return
    from .builder import get_builder
    _busy = True
    try:
        for uid, name in pending.items():
            obj = scene.objects.get(name)
            if obj and obj.session_uid == uid:
                split(obj, get_builder())
    finally:
        _busy = False


@persistent
def reset(*_args):
    close_chooser()
    PENDING.clear()
    if bpy.app.timers.is_registered(after_move):
        bpy.app.timers.unregister(after_move)


@persistent
def before_history(*_args):
    # An immediate undo can arrive before the first split has run.
    _history_cables.update(PENDING)
    reset()


@persistent
def after_history(*_args):
    # The native Move snapshot can contain the stretched, unsplit cable.
    # Recheck its restored socket positions once Blender returns to the event loop.
    PENDING.update(_history_cables)
    schedule_check()


@persistent
def clear_history(*_args):
    reset()
    _history_cables.clear()
    _session_modes.clear()


@persistent
def save_pending(*_args):
    for scene in bpy.data.scenes:
        value = mode(scene)
        if value != scene.bbe_cable_distance_mode and scene.is_editable:
            scene.bbe_cable_distance_mode = value
    flush(bpy.context.scene)


pending_updates = persistent(pending_updates)
HANDLERS = ((bpy.app.handlers.depsgraph_update_post, pending_updates),
            (bpy.app.handlers.save_pre, save_pending), (bpy.app.handlers.load_pre, clear_history),
            (bpy.app.handlers.undo_pre, before_history), (bpy.app.handlers.redo_pre, before_history),
            (bpy.app.handlers.undo_post, after_history), (bpy.app.handlers.redo_post, after_history))


_draw_handle = None


def register():
    global _draw_handle
    bpy.utils.register_class(SetCableMode)
    bpy.utils.register_class(ChooseCableMode)
    bpy.types.Scene.bbe_cable_distance_mode = bpy.props.EnumProperty(
        name='Cable distances', items=[('UNKNOWN', 'Ask on first cable', ''), *CHOICES], default='UNKNOWN')
    if not bpy.app.background:
        _draw_handle = bpy.types.SpaceView3D.draw_handler_add(draw_move_preview, (), 'WINDOW', 'POST_VIEW')
    for handlers, fn in HANDLERS:
        handlers.append(fn)


def unregister():
    global _draw_handle
    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, 'WINDOW')
        _draw_handle = None
    clear_history()
    for handlers, fn in HANDLERS:
        if fn in handlers:
            handlers.remove(fn)
    del bpy.types.Scene.bbe_cable_distance_mode
    bpy.utils.unregister_class(ChooseCableMode)
    bpy.utils.unregister_class(SetCableMode)

