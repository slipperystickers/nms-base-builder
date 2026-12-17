"""Temporary first/third person inspection of a build. No timeline or player objects."""
import math
import time

import bpy
from bpy.app.handlers import persistent
from bpy_extras import view3d_utils
from mathutils import Vector

from . import character_references, walk_controls, walk_motion

_session = None
_last_race = None
_LABELS = dict(character_references.RACES)
_RACES = tuple(_LABELS)
_FORWARD = Vector((0, 1, 0))
_MOVE = {'W', 'A', 'S', 'D', 'UP_ARROW', 'DOWN_ARROW', 'LEFT_ARROW', 'RIGHT_ARROW'}


def active_in(context):
    return _session is not None and _session.area == context.area and _session.region == context.region


def walking(view):
    return _session is not None and _session.view == view and _session.playing


@persistent
def stop(*_):
    if _session:
        _session.close()


def _restore(changed):
    while changed:
        owner, name, value = changed.pop()
        try:
            setattr(owner, name, value)
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass


def _set(changes, owner, name, value):
    old = getattr(owner, name)
    if old != value:
        changes.append((owner, name, old))
        setattr(owner, name, value)


class Session:
    def __init__(self, context, region):
        self.wm, self.window = context.window_manager, context.window
        self.area, self.region = context.area, region
        self.space, self.view = context.space_data, region.data
        self.scene, self.layer = context.scene, context.view_layer
        self.closed = self.playing = self.paused = self.failed = False
        self.handles, self.changes, self.play_changes = [], [], []
        self.timer = self.world = self.avatar = self.strip = None
        self.keys = set()
        self.jump = self.space_pressed = False
        self.hold = self.yaw = self.body_yaw = self.pitch = self.elapsed = 0.
        self.last = time.monotonic()
        self.third, self.hints = True, True
        self.prefs = context.preferences.addons[__package__].preferences
        self.settings = False
        self.drag = self.outfit = None
        self.suit_info = ''
        self.distance = 1.
        self.boom = None
        self.shoulder = 0.
        self.inside = False
        self.next_probe = 0.
        self.orbit = 0.
        self.fast = self.space.shading.type not in {'MATERIAL', 'RENDERED'}
        self.grid = None
        self.buttons = {}
        self.mouse = (-1., -1.)
        self.hit = None
        self.message = ''
        self.frames = 0
        self.fps = 0
        self.measured = self.last
        self.start_view = self.capture()
        self.pick_view = self.start_view
        self.forward = _FORWARD.copy()

    def capture(self):
        view = self.view
        return view.view_location.copy(), view.view_rotation.copy(), view.view_distance, view.view_perspective

    def restore_view(self, state):
        view = self.view
        view.view_location, view.view_rotation, view.view_distance, view.view_perspective = state
        view.update()

    def start(self, context):
        from . import asset_strip, walk_world
        self.world = walk_world.World(context, ground=True)
        obj = context.active_object
        selected = obj.get('bbe_character_race') if obj and obj.select_get() else None
        # Explicit reference objects and previously chosen presets take priority.
        from . import walk_appearance
        preset = selected if selected in _LABELS else _last_race
        outfit = None if preset else walk_appearance.selected(context)
        self.character(outfit.race if outfit else preset or _RACES[0], outfit)
        self.implicit_preset = preset is None and outfit is None
        self.corvette = any(str(o.get('ObjectID', '')).lstrip('^').startswith(('B_COK_', 'B_HAB', 'B_LND_'))
                            for o in context.visible_objects)
        self.strip = asset_strip.state_for(context)
        self.show_strip = self.strip['enabled']
        self.strip['enabled'] = False
        # Never change the scene camera, selection, parts, frame or proxy quality.
        _set(self.changes, self.space, 'show_gizmo', False)
        overlay = self.space.overlay
        # Eevee omits the depth pass when overlays are off. Keep that pass
        # for the rig and marker, hiding the editing guides individually.
        shaded = self.space.shading.type in {'MATERIAL', 'RENDERED'}
        _set(self.changes, overlay, 'show_overlays', shaded)
        for name in ('show_floor', 'show_ortho_grid', 'show_axis_x', 'show_axis_y', 'show_axis_z',
                     'show_text', 'show_stats', 'show_cursor', 'show_annotation', 'show_extras',
                     'show_relationship_lines', 'show_outline_selected', 'show_object_origins',
                     'show_object_origins_all', 'show_bones', 'show_motion_paths', 'show_wireframes',
                     'show_face_orientation', 'show_viewer_attribute'):
            if hasattr(overlay, name):
                _set(self.changes, overlay, name, False)
        _set(self.changes, self.space, 'lock_cursor', False)
        _set(self.changes, self.space, 'lock_camera', False)
        self.window.cursor_modal_set('CROSSHAIR')
        for stage in ('POST_VIEW', 'POST_PIXEL'):
            self.handles.append(bpy.types.SpaceView3D.draw_handler_add(self.draw, (stage,), 'WINDOW', stage))
        self.timer = self.wm.event_timer_add(1/60, window=self.window)
        self.area.tag_redraw()

    def character(self, race, outfit=None):
        from .walk_avatar import Avatar
        model = Avatar(race, appearance=outfit, local_motion=True)
        if self.avatar:
            self.avatar.close()
        self.outfit = outfit
        self.implicit_preset = False
        self.suit_info = ''
        self.avatar, self.race = model, race
        self.name = outfit.label if outfit else _LABELS[race]
        if outfit:
            if not outfit.matched:
                self.suit_info = 'Closest available outfit with your colours'
            elif not model.textured:
                self.suit_info = 'Matching parts · HD textures unavailable'
            else:
                self.suit_info = 'Matching outfit · HD textures · Saved colours'
        self.player = walk_motion.Walker(self.world, Vector(), model.height)
        walk_controls.tune(self.player, self.prefs)
        self.hit = None
        self.message = 'Point at a deck or the ground grid'

    def pick(self):
        from . import viewport_cutaway
        x, y = self.mouse
        self.hit = None
        self.message = 'Point at a deck or the ground grid'
        if self.settings or not (0 <= x < self.region.width and 0 <= y < self.region.height) or self.hover():
            return
        # Clamp orthographic origins to the build to avoid precision loss on
        # workspaces with enormous far clips.
        lo, hi = self.world.bounds or (Vector(), Vector())
        reach = (hi-lo).length + (self.view.view_location-lo).length + self.view.view_distance + 10
        start = view3d_utils.region_2d_to_origin_3d(self.region, self.view, self.mouse, clamp=reach)
        direction = view3d_utils.region_2d_to_vector_3d(self.region, self.view, self.mouse)
        reach = max(self.space.clip_end, (lo-start).length + (hi-lo).length + 1)
        ray = viewport_cutaway.ray_segment(viewport_cutaway.scene_limits(self.scene), start,
                                           direction, reach)
        point = None
        if ray:
            point, normal, _, _ = self.world.ray_cast(ray[0], direction, ray[1])
        # The temporary grid is independent of the editor's cutaway box.
        if point is None and direction.z < -1e-8:
            depth = (self.world.ground - start.z) / direction.z
            if 0. <= depth <= reach:
                point = start + direction * depth
                point.z = self.world.ground
                normal = Vector((0., 0., 1.))
        if point is None:
            return
        self.hit = point
        self.normal = normal if normal.z >= 0 else -normal
        if not walk_motion.walkable(normal) or direction.z > 0:
            self.message = 'Choose a flatter surface from above'
        elif not self.player.can_place(point):
            self.message = 'Too little room here. Try an open spot'
        else:
            self.message = ''
            # Let the builder see the selected face before the camera follows.
            self.forward = -self.heading()

    def heading(self):
        forward = self.view.view_rotation @ Vector((0, 0, -1))
        if forward.xy.length < .01:
            forward = self.view.view_rotation @ _FORWARD
        forward.z = 0.
        return forward.normalized()

    def hover(self):
        x, y = self.mouse
        return next((key for key, (a,b,w,h) in self.buttons.items()
                     if a <= x <= a+w and b <= y <= b+h), None)

    def begin(self):
        global _last_race
        from . import viewport_cutaway
        self.pick()
        if self.message or self.hit is None:
            return
        _last_race = None if self.outfit or self.implicit_preset else self.race
        self.pick_view = self.capture()
        self.player.place(self.hit)
        self.playing, self.paused = True, False
        self.buttons.clear()
        self.forward = self.heading()
        self.next_probe = 0.
        self.boom = None
        self.body_yaw = self.yaw = self.start_yaw = math.atan2(self.forward.x, self.forward.y)
        self.pitch = -.17 if self.third else 0.
        self.frames = self.fps = self.elapsed = 0
        self.last = self.measured = time.monotonic()
        space = self.space
        _set(self.play_changes, space, 'lens', 21.)
        _set(self.play_changes, space, 'clip_start', .035)
        _set(self.play_changes, space, 'show_region_toolbar', False)
        _set(self.play_changes, space, 'show_region_ui', False)
        self.view.view_perspective = 'PERSP'
        # A cutaway can be used to place the player inside a ship. Reveal
        # that view's walls during the walk without changing the XYZ sliders.
        if self.fast:
            _set(self.play_changes, space.shading, 'type', 'SOLID')
            _set(self.play_changes, space.overlay, 'show_overlays', False)
            _set(self.play_changes, space.shading, 'show_xray', False)
            _set(self.play_changes, space.shading, 'show_object_outline', False)
        else:
            if space.shading.type not in {'MATERIAL', 'RENDERED'}:
                _set(self.play_changes, space.shading, 'type', 'MATERIAL')
            _set(self.play_changes, space.overlay, 'show_overlays', True)
        viewport_cutaway.queue_sync()
        self.window.cursor_modal_set('NONE')
        self.update_camera()

    def reset_input(self):
        self.keys.clear()
        self.jump = self.space_pressed = False
        self.orbit = self.hold = 0.
        self.settings = False
        self.drag = None

    def relocate(self):
        from . import viewport_cutaway
        self.reset_input()
        self.playing = self.paused = False
        self.hit = None
        self.buttons.clear()
        self.window.cursor_modal_set('CROSSHAIR')
        _restore(self.play_changes)
        self.restore_view(self.pick_view)
        viewport_cutaway.queue_sync()
        self.message = 'Point at a deck or the ground grid'
        self.avatar.update(.1, 0., True)

    def pause(self):
        self.reset_input()
        self.paused = not self.paused
        self.buttons.clear()
        self.window.cursor_modal_set('DEFAULT' if self.paused else 'NONE')
        self.last = self.measured = time.monotonic()
        self.frames = 0

    def update_camera(self, dt=0.):
        p = self.player
        self.forward = Vector((math.sin(self.body_yaw), math.cos(self.body_yaw), 0.))
        yaw = self.yaw + self.orbit
        look = Vector((math.sin(yaw), math.cos(yaw), 0.)) * math.cos(self.pitch)
        look.z = math.sin(self.pitch)
        if self.third:
            # A short vertical test distinguishes a low deck from an open roof.
            if self.elapsed >= self.next_probe:
                up = Vector((0, 0, 1))
                ceiling = self.world.ray_cast(p.feet + up*p.eye_height, up, 2.6)
                self.inside = ceiling[0] is not None
                self.next_probe = self.elapsed + .12
            boom, side = walk_controls.camera_boom(p.speed, self.inside, not p.grounded,
                                                    p.speed > 5., self.corvette)
            gain = 1. if self.boom is None else 1. - math.exp(-6.*dt)
            self.boom = boom if self.boom is None else self.boom + (boom-self.boom)*gain
            self.shoulder += (side-self.shoulder)*gain
        eye = p.camera(look, self.third, self.distance*(self.boom or 0.), shoulder=self.shoulder)
        self.view.view_rotation = look.to_track_quat('-Z', 'Y')
        self.view.view_distance = 1.
        self.view.view_location = eye + look
        self.view.update()

    def tick(self):
        now = time.monotonic()
        dt = min(.1, max(.00001, now - self.last))
        self.last = now
        if self.paused:
            return
        if not self.playing:
            # Repick after Blender finishes an orbit, pan or zoom.
            matrix = self.view.perspective_matrix
            if getattr(self, 'last_matrix', None) != matrix:
                self.last_matrix = matrix.copy()
                self.pick()
                self.area.tag_redraw()
            return
        self.elapsed += dt
        self.hold = self.hold + dt if self.space_pressed else 0.
        fwd = Vector((math.sin(self.yaw), math.cos(self.yaw), 0.))
        right = Vector((fwd.y, -fwd.x, 0.))
        keys = self.keys
        if self.orbit and 'MIDDLEMOUSE' not in keys:
            self.orbit *= math.exp(-10 * dt)
            if abs(self.orbit) < .0001:
                self.orbit = 0.
        x = bool(keys & {'D','RIGHT_ARROW'}) - bool(keys & {'A','LEFT_ARROW'})
        y = bool(keys & {'W','UP_ARROW'}) - bool(keys & {'S','DOWN_ARROW'})
        p = self.player
        strafe = not self.third or self.prefs.bbe_walk_strafe
        sprint = bool(keys & {'LEFT_SHIFT', 'RIGHT_SHIFT'}) and (not strafe or y > 0)
        wish = fwd*y + right*x
        # Backing up while facing the camera direction takes shorter steps.
        # Free travel instead turns the body and moves at the regular pace.
        slow = bool(keys & {'LEFT_ALT', 'RIGHT_ALT'})
        if strafe and y < 0 and not self.space_pressed and not slow:
            wish *= 2.15/4.4
        p.advance(dt, wish, sprint, self.jump,
                  thrust=self.space_pressed and self.hold >= .18,
                  slow=slow)
        self.jump = False
        # Resolve animation in body space, even while turning through a reversal.
        self.body_yaw, turn = walk_controls.facing(
            self.body_yaw, self.yaw, p.velocity, dt,
            strafe=strafe, sprint=sprint, flying=p.jetpack)
        body = Vector((math.sin(self.body_yaw), math.cos(self.body_yaw), 0.))
        lateral = p.velocity.x*body.y - p.velocity.y*body.x
        self.avatar.update(dt, p.speed, p.grounded, jetpack=p.jetpack, vertical=p.velocity.z,
                           turn=turn, lateral=lateral, backwards=p.velocity.dot(body) < -.05)
        self.update_camera(dt)
        self.region.tag_redraw()

    def slider(self):
        x, _, width, _ = self.buttons[self.drag]
        fraction = max(0., min(1., (self.mouse[0] - x)/width))
        key, _, _, lo, hi, step, _ = next(row for row in walk_controls.JET if row[0] == self.drag)
        value = lo + step*round(fraction*(hi-lo)/step)
        setattr(self.prefs, 'bbe_walk_'+key, value)
        walk_controls.tune(self.player, self.prefs)

    def action(self, key):
        if key == 'exit':
            return False
        if key in ('prev', 'next'):
            delta = -1 if key == 'prev' else 1
            self.character(_RACES[(_RACES.index(self.race)+delta) % len(_RACES)])
            self.pick()
        elif key == 'suit':
            from . import walk_appearance
            appearance = walk_appearance.selected(bpy.context)
            if appearance:
                self.character(appearance.race, appearance)
            else:
                self.suit_info = walk_appearance.status(bpy.context)
        elif key == 'settings':
            self.hit = self.drag = None
            self.buttons.clear()
            self.settings = not self.settings
        elif key == 'reset':
            for name, _, _, _, _, _, default in walk_controls.JET:
                setattr(self.prefs, 'bbe_walk_'+name, default)
            walk_controls.tune(self.player, self.prefs)
        elif key in ('travel', 'strafe'):
            self.prefs.bbe_walk_strafe = key == 'strafe'
        elif self.settings and any(row[0] == key for row in walk_controls.JET):
            self.drag = key
            self.slider()
        elif key == 'view':
            self.third = not self.third
            self.orbit = 0.
            if self.playing:
                self.update_camera()
        elif key == 'fast':
            self.fast = not self.fast
        elif key == 'pause':
            self.pause()
        elif key == 'relocate':
            self.relocate()
        return True

    def handle(self, context, event):
        if self.closed or self.failed or context.window != self.window or context.scene != self.scene \
                or context.view_layer != self.layer or context.mode != 'OBJECT' or self.area.type != 'VIEW_3D' \
                or self.area not in self.window.screen.areas[:] or self.area.spaces.active != self.space:
            return 'EXIT'
        key = event.type
        press = event.value == 'PRESS'
        if key in {'ESC', 'WINDOW_DEACTIVATE'}:
            return 'EXIT'
        if event.ctrl and key == 'S':
            return 'SAVE'
        if key == 'TIMER':
            if getattr(event, 'timer', self.timer) == self.timer and time.monotonic()-self.last >= .004:
                self.tick()
            return 'RUN'
        if not self.playing or self.paused:
            self.mouse = (event.mouse_x-self.region.x, event.mouse_y-self.region.y)
            if self.settings:
                if key == 'LEFTMOUSE' and press and self.hover():
                    self.action(self.hover())
                elif self.drag and key == 'MOUSEMOVE' and self.drag in self.buttons:
                    self.slider()
                elif key == 'LEFTMOUSE' and event.value == 'RELEASE':
                    self.drag = None
                elif press and key == 'J' and not event.is_repeat:
                    if self.paused:
                        self.pause()
                    else:
                        self.action('settings')
                elif press and key in {'RIGHTMOUSE', 'TAB'}:
                    self.action('settings')
                self.region.tag_redraw()
                return 'RUN'
            if not self.paused and key in {'MIDDLEMOUSE','WHEELUPMOUSE','WHEELDOWNMOUSE',
                                           'TRACKPADPAN','TRACKPADZOOM','NDOF_MOTION','NUMPAD_1',
                                           'NUMPAD_3','NUMPAD_7','NUMPAD_5','NUMPAD_PERIOD'}:
                return 'PASS'
            if key == 'MOUSEMOVE' and not self.paused:
                self.pick()
            if key == 'LEFTMOUSE' and press:
                target = self.hover()
                if target:
                    if not self.action(target):
                        return 'EXIT'
                elif not self.paused:
                    self.begin()
            if press and key == 'RIGHTMOUSE':
                return 'EXIT'
            if press and key == 'TAB' and self.paused:
                self.pause()
            if press and key == 'J' and not event.is_repeat:
                self.action('settings')
            if press and key == 'C' and not self.playing:
                self.action('next')
            if press and key == 'V':
                self.action('view')
            self.region.tag_redraw()
            return 'RUN'
        if key in _MOVE or key in {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_ALT', 'RIGHT_ALT', 'MIDDLEMOUSE'}:
            if press:
                self.keys.add(key)
            elif event.value == 'RELEASE':
                self.keys.discard(key)
        elif key == 'SPACE':
            if press and not self.space_pressed:
                self.jump = self.space_pressed = True
            elif event.value == 'RELEASE':
                self.space_pressed = False
                self.hold = 0.
        elif key == 'MOUSEMOVE':
            # High-rate and coalesced events may report identical previous
            # coordinates. Track positions across delivered moves instead.
            pos = (event.mouse_x-self.region.x, event.mouse_y-self.region.y)
            dx, dy = pos[0]-self.mouse[0], pos[1]-self.mouse[1]
            self.mouse = pos
            if abs(dx) > self.region.width*.5 or abs(dy) > self.region.height*.5:
                return 'RUN'  # cursor wrapped to the opposite screen edge
            prefs = context.preferences.addons[__package__].preferences
            sensitivity = prefs.bbe_wasd_sensitivity * .002
            if self.third and 'MIDDLEMOUSE' in self.keys:
                # Orbit independently so W keeps its heading even when viewed from the front.
                self.orbit = math.remainder(self.orbit + dx*sensitivity, math.tau)
            else:
                self.yaw += dx*sensitivity
            self.pitch = max(-1.45, min(1.45, self.pitch+dy*sensitivity))
        elif key in {'WHEELUPMOUSE','WHEELDOWNMOUSE'} and self.third:
            self.distance = max(.55, min(2.5, self.distance * (.9 if key == 'WHEELUPMOUSE' else 1/.9)))
        elif press and not event.is_repeat:
            if key == 'V':
                self.action('view')
            elif key == 'H':
                self.hints = not self.hints
            elif key == 'R':
                self.player.place(self.player.spawn)
                self.body_yaw = self.yaw = self.start_yaw
                self.boom, self.next_probe = None, 0.
                self.pitch = -.17 if self.third else 0.
                self.reset_input()
            elif key == 'P':
                self.relocate()
            elif key == 'J':
                self.pause()
                self.action('settings')
            elif key in {'TAB','RIGHTMOUSE'}:
                self.pause()
        return 'RUN'

    def draw(self, stage):
        if self.closed or self.failed or not active_in(bpy.context):
            return
        try:
            from . import walk_hud
            if stage == 'POST_VIEW':
                walk_hud.draw_model(self)
            else:
                self.frames += 1
                now = time.monotonic()
                if now-self.measured >= .7:
                    self.fps = round(self.frames/(now-self.measured))
                    self.frames, self.measured = 0, now
                walk_hud.overlay(self, bpy.context)
        except Exception:
            import traceback
            traceback.print_exc()
            self.failed = True

    def close(self):
        global _session
        if self.closed:
            return
        self.closed = True
        if _session is self:
            _session = None
        for handle in self.handles:
            bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        self.handles.clear()
        if self.timer:
            try:
                self.wm.event_timer_remove(self.timer)
            except (ReferenceError, RuntimeError):
                pass
            self.timer = None
        if self.strip is not None:
            self.strip['enabled'] = self.show_strip
        _restore(self.play_changes)
        _restore(self.changes)
        try:
            self.window.cursor_modal_restore()
            self.restore_view(self.start_view)
            self.area.tag_redraw()
        except (ReferenceError, RuntimeError):
            pass
        if self.avatar:
            self.avatar.close()
        self.grid = None
        if self.world:
            self.world.close()
        from . import viewport_cutaway
        viewport_cutaway.queue_sync()


class BBE_OT_walk_around(bpy.types.Operator):
    bl_idname = 'bbe.walk_around'
    bl_label = 'Walk Around'
    bl_description = 'Choose a character and click the grid or a deck to walk, jump or use the jetpack. Esc returns to editing'
    bl_options = {'BLOCKING', 'GRAB_CURSOR'}

    @classmethod
    def poll(cls, context):
        return bool(_session is None and context.mode == 'OBJECT' and context.area
                    and context.area.type == 'VIEW_3D')

    def invoke(self, context, event):
        global _session
        from . import wasd_navigation
        region = next((r for r in context.area.regions if r.type == 'WINDOW'), None)
        if not region or context.space_data.region_quadviews or context.space_data.lock_object:
            self.report({'WARNING'}, 'Use a single unlocked viewport for Walk Around.')
            return {'CANCELLED'}
        if wasd_navigation.input_is_owned(context):
            self.report({'WARNING'}, 'Finish the current tool first, then choose Walk Around.')
            return {'CANCELLED'}
        try:
            self.session = _session = Session(context, region)
            with context.temp_override(window=context.window, area=context.area, region=region):
                self.session.start(bpy.context)
            context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        except Exception as exc:
            stop()
            self.report({'WARNING'}, f'Could not start Walk Around. {exc}')
            return {'CANCELLED'}

    def modal(self, context, event):
        # An external save or undo may have ended the session between events.
        if self.session.closed:
            return {'FINISHED', 'PASS_THROUGH'}
        try:
            result = self.session.handle(context, event)
            if result in {'RUN','PASS'}:
                return {'RUNNING_MODAL'} if result == 'RUN' else {'PASS_THROUGH'}
            self.session.close()
            if self.session.failed:
                self.report({'WARNING'}, 'Walk preview stopped. Could not draw this character.')
            return {'FINISHED','PASS_THROUGH'} if result == 'SAVE' else {'FINISHED'}
        except Exception as exc:
            self.session.close()
            self.report({'WARNING'}, f'Walk preview stopped. {exc}')
            return {'CANCELLED'}

    def cancel(self, context):
        self.session.close()


def register():
    bpy.utils.register_class(BBE_OT_walk_around)
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.save_pre,
                     bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        if stop not in handlers:
            handlers.append(stop)


def unregister():
    stop()
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.save_pre,
                     bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        if stop in handlers:
            handlers.remove(stop)
    bpy.utils.unregister_class(BBE_OT_walk_around)
