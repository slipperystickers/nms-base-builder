"""Temporarily show only the bend handles in the viewport being edited."""
from dataclasses import dataclass, field

import bpy
from bpy.app.handlers import persistent


_TRANSFORM_TOOLS = {'builtin.move', 'builtin.rotate', 'builtin.scale', 'builtin.scale_cage', 'builtin.transform'}
_CONTEXT_FLAGS = ('show_gizmo_object_translate', 'show_gizmo_object_rotate', 'show_gizmo_object_scale')
_sessions = {}


@dataclass
class View:
    window: object
    area: object
    space: object
    rig_uid: int
    previous: dict = field(default_factory=dict)

    def editing(self):
        if self.area not in self.window.screen.areas[:] or self.area.spaces.active != self.space:
            return False
        layer = self.window.view_layer
        obj = layer.objects.active
        if obj is None or obj.mode != 'OBJECT' or not obj.select_get(view_layer=layer):
            return False
        return obj.session_uid == self.rig_uid or bool(obj.parent and obj.parent.session_uid == self.rig_uid)

    def set_flags(self, desired):
        # Record only the switches this editor actually changes. In particular,
        # a switch to a different native tool restores its own tool gizmo.
        for name in self.previous.keys() - desired.keys():
            previous, applied = self.previous.pop(name)
            if getattr(self.space, name) == applied:
                setattr(self.space, name, previous)
        for name, value in desired.items():
            current = getattr(self.space, name)
            if current != value:
                self.previous[name] = (current, value)
                setattr(self.space, name, value)

    def apply(self):
        desired = dict.fromkeys(_CONTEXT_FLAGS, False)
        desired['show_gizmo'] = True
        tool = self.window.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
        if tool and tool.idname in _TRANSFORM_TOOLS:
            desired['show_gizmo_tool'] = False
        self.set_flags(desired)


def enter(context, rig):
    space = context.space_data
    key = space.as_pointer()
    active = _sessions.get(key)
    if active is None or active.rig_uid != rig.session_uid:
        if active:
            active.set_flags({})
        active = _sessions[key] = View(context.window, context.area, space, rig.session_uid)
    active.apply()
    if not bpy.app.timers.is_registered(watch):
        bpy.app.timers.register(watch, first_interval=.1)


def leave(context):
    active = _sessions.pop(context.space_data.as_pointer(), None)
    if active:
        active.set_flags({})


def watch():
    for key, active in tuple(_sessions.items()):
        try:
            if active.editing():
                active.apply()
                continue
            active.set_flags({})
        except ReferenceError:
            pass  # Blender closed this viewport.
        del _sessions[key]
    return .1 if _sessions else None


@persistent
def suspend(*unused):
    if bpy.app.timers.is_registered(watch):
        bpy.app.timers.unregister(watch)
    for active in _sessions.values():
        try:
            active.set_flags({})
        except ReferenceError:
            pass


@persistent
def resume(*unused):
    if _sessions and watch() and not bpy.app.timers.is_registered(watch):
        bpy.app.timers.register(watch, first_interval=.1)


def reset():
    suspend()
    _sessions.clear()


def save_handlers():
    hooks = bpy.app.handlers
    return ((hooks.save_pre, suspend), (hooks.save_post, resume), (hooks.save_post_fail, resume))
