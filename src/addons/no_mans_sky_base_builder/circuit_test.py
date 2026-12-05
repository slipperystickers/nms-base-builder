"""Transient logic preview of a selected, physically connected power network."""
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from . import cable_connections as cables, door_circuit
from .circuit_proximity import CircuitSensorPointer, sensor_under_pointer
from .circuit_plans import AUTO, INV, BUTTON, SWITCH, FEED, OUT, CTRL

PRESSURE, PROX, BEAT = 'U_SWITCHPRESS', 'U_SWITCHPROX', 'BYTEBEATSWITCH'
INPUTS = {BUTTON, SWITCH, PRESSURE, PROX, BEAT}
GATES = {AUTO, INV}
_session = None
_handles = []


def reachable(links, starts):
    found = set(starts)
    stack = list(found)
    while stack:
        for node in links.get(stack.pop(), ()):
            if node not in found:
                found.add(node)
                stack.append(node)
    return found


def join(links, a, b):
    links[a].add(b)
    links[b].add(a)


def terminals(wire):
    ends = cables.endpoints(wire)
    return tuple(map(cables.socket_identity, ends)) if all(ends) else ()


def eligible(obj):
    if obj is None:
        return False
    return (obj.get('ObjectID') == cables.POWER or
            bool(cables.local_sockets(obj, cables.POWER)))


@lru_cache(maxsize=1)
def lamp_colors():
    lights = json.loads((Path(__file__).parent / 'resources/lights.json').read_text())
    colors = {pid: tuple(next(iter(groups.values()))['color']) for pid, groups in lights.items() if groups}
    colors.update({'L_FLOOR_Q': (.95, .85, .55), 'LIGHTBOX': (1, 1, 1)})
    return colors


class Circuit:
    def __init__(self, scene, selected):
        self.scene = scene
        wires, _ = door_circuit.electrical_grid(scene)
        start = terminals(selected) if selected.get('ObjectID') == cables.POWER else ()
        if selected.get('ObjectID') == cables.POWER and not start:
            raise ValueError('This wire has no usable endpoints.')
        owners = defaultdict(set)
        for node in wires:
            owners[node[0]].add(node)
        if not start:
            start = [(selected, k) for k in cables.local_sockets(selected, cables.POWER)]
        # Discover the entire test network, including the far side of open switches.
        stack = list(start)
        devices = set()
        while stack:
            obj, _ = stack.pop()
            if obj in devices:
                continue
            devices.add(obj)
            for node in owners[obj]:
                stack.extend(wires[node])
        self.pins = {}
        self.ids = {obj: obj.get('ObjectID', '') for obj in devices}
        self.sources = set()
        for obj, pid in self.ids.items():
            pins = {key: (obj, key) for key in cables.local_sockets(obj, cables.POWER)}
            self.pins[obj] = pins
            if pid in door_circuit.SUPPLIES:
                self.sources.update(pins.values())
            # Passive loads and supplies share a power bus. Logic contacts are isolated.
            if pins and pid not in INPUTS | GATES:
                first = next(iter(pins.values()))
                for pin in pins.values():
                    join(wires, first, pin)

        # Collapse permanent wiring once. A clock tick only evaluates the gates.
        self.nets = {}
        for pins in self.pins.values():
            for pin in pins.values():
                if pin not in self.nets:
                    net = len(self.nets)
                    self.nets.update(dict.fromkeys(reachable(wires, [pin]), net))
        self.switches = {}
        for obj, pid in self.ids.items():
            if pid not in INPUTS | GATES:
                continue
            pins = self.pins[obj]
            out = CTRL if pid == BEAT else OUT
            if FEED in pins and out in pins:
                self.switches[obj] = (self.nets[pins[FEED]], self.nets[pins[out]])
        self.supply_nets = {self.nets[pin] for pin in self.sources}
        self.high = set()
        self.inputs = set()
        self.pulses = set()
        self.closed = set()
        self.sensors = {obj for obj in self.switches if self.ids[obj] == PROX}
        sensor_nets = {net for sensor in self.sensors for net in self.switches[sensor]}
        self.sensor_inverters = {}
        for obj, contacts in self.switches.items():
            if self.ids[obj] == INV:
                control = self.nets.get(self.pins[obj].get(CTRL))
                if control in sensor_nets and control not in contacts:
                    self.sensor_inverters[obj] = control
        self.hovered = self.pointer = None
        self.pointer_token = object()
        self.wires = {}
        for obj in scene.objects:
            if obj.get('ObjectID') == cables.POWER:
                pair = terminals(obj)
                if pair and pair[0] in self.nets:
                    self.wires[obj] = pair
        self.controls = {wire: cables.endpoints(wire) for wire in self.wires}
        self.count = len(scene.objects)
        self.tick_count = 0
        self.batches = {}
        self.tick()

    def tick(self):
        self.closed.clear()
        for obj in self.switches:
            pid = self.ids[obj]
            if pid in GATES:
                trigger = self.pins[obj].get(CTRL)
                closed = (self.nets.get(trigger) in self.high) == (pid == AUTO)
            else:
                closed = obj in self.inputs or obj in self.pulses or obj == self.hovered
            if closed:
                self.closed.add(obj)
        self.high = self.powered_nets()
        self.pulses.clear()
        self.tick_count += 1

    def powered_nets(self):
        contacts = defaultdict(set)
        for obj in self.closed:
            join(contacts, *self.switches[obj])
        return reachable(contacts, self.supply_nets)

    def refresh_sensors(self):
        active = self.inputs.intersection(self.sensors)
        if self.hovered is not None:
            active.add(self.hovered)
        if active == self.closed.intersection(self.sensors):
            return
        self.closed.difference_update(self.sensors)
        self.closed.update(active)
        high = self.powered_nets()
        # Apply sensor edges to directly driven inverters on this event. Preserve
        # the sampled contacts of clocks, feedback gates and pending button pulses.
        changed = high ^ self.high
        for inv, control in self.sensor_inverters.items():
            if control in changed:
                if control in high:
                    self.closed.discard(inv)
                else:
                    self.closed.add(inv)
        self.high = self.powered_nets() if changed and self.sensor_inverters else high
        if self is _session:
            self.sync_preview()

    def sync_preview(self):
        self.switch_preview.sync(self)
        self.doors.sync(self)
        if any(m.position != m.target for m in self.doors.motions.values()) and not bpy.app.timers.is_registered(animate_doors):
            bpy.app.timers.register(animate_doors, first_interval=0.0)
        redraw()

    def visual_state(self, obj):
        # ConOn1 puts the green lamps on the output side of the inverter.
        if self.ids[obj] == INV:
            return self.powered(obj)
        if self.ids[obj] == PROX:
            return obj == self.hovered or obj in self.inputs
        return obj in self.closed

    def set_hover(self, obj):
        if self.hovered != obj:
            self.hovered = obj
            self.refresh_sensors()

    def powered(self, obj):
        if obj in self.wires:
            return self.nets[self.wires[obj][0]] in self.high
        pins = self.pins.get(obj, {})
        if obj in self.switches:
            return self.switches[obj][1] in self.high
        return any(self.nets[pin] in self.high for pin in pins.values())

    def operate(self, obj):
        if self.ids.get(obj) == BUTTON:
            self.pulses.add(obj)
        elif obj in self.switches and self.ids[obj] in INPUTS:
            self.inputs.symmetric_difference_update((obj,))
            if obj in self.sensors:
                self.refresh_sensors()

    def intact(self):
        return (len(self.scene.objects) == self.count and
                all(terminals(wire) == pair for wire, pair in self.wires.items()))


def current(context):
    return _session if _session and _session.scene == context.scene else None


def redraw():
    wm = bpy.context.window_manager
    if wm:
        for win in wm.windows:
            for area in win.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


def animate_doors():
    if _session is None:
        return None
    changing = _session.doors.frame()
    redraw()
    return 1/30 if changing else None


@persistent
def before_save(*args):
    if _session and _session.doors.groups:
        stop()


def clear():
    global _session
    if bpy.app.timers.is_registered(animate_doors):
        bpy.app.timers.unregister(animate_doors)
    if _session:
        _session.doors.close()
    _session = None
    while _handles:
        bpy.types.SpaceView3D.draw_handler_remove(_handles.pop(), 'WINDOW')
    redraw()


@persistent
def stop(*args):
    if bpy.app.timers.is_registered(advance):
        bpy.app.timers.unregister(advance)
    if _session:
        clear()


def advance():
    if _session:
        try:
            if _session.intact():
                if _session.pointer:
                    window, x, y = _session.pointer
                    if window in list(bpy.context.window_manager.windows):
                        with bpy.context.temp_override(window=window):
                            _session.set_hover(sensor_under_pointer(bpy.context, _session, x, y))
                    else:
                        _session.pointer = None
                        _session.set_hover(None)
                _session.tick()
                _session.sync_preview()
                return 1.0
        except ReferenceError:
            pass
    clear()
    return None


@persistent
def recover_previews(*_args):
    from . import circuit_doors
    circuit_doors.recover_previews(_session.doors.groups if _session else ())


def start(context, obj):
    global _session
    study = Circuit(context.scene, obj)
    from . import circuit_test_draw as draw
    stop()
    recover_previews()
    from .circuit_doors import DoorPreview
    from .circuit_switches import SwitchPreview
    study.switch_preview = SwitchPreview()
    study.doors = DoorPreview()
    _session = study
    try:
        study.doors.build(study)
        study.switch_preview.build(study, study.doors)
        if study.sensors and not bpy.app.background:
            for window in context.window_manager.windows:
                if window.scene == study.scene:
                    with context.temp_override(window=window):
                        bpy.ops.bbe.circuit_sensor_pointer('INVOKE_DEFAULT')
        for callback, stage in ((draw.lamps, 'POST_VIEW'), (draw.indicators, 'POST_PIXEL')):
            _handles.append(bpy.types.SpaceView3D.draw_handler_add(callback, (), 'WINDOW', stage))
        bpy.app.timers.register(advance, first_interval=1.0)
    except Exception:
        stop()
        raise
    redraw()
    return study


def control_label(study, obj):
    pid = study.ids.get(obj)
    on = obj in study.inputs
    if pid == BUTTON:
        return 'Press button'
    if pid == SWITCH:
        return 'Switch off' if on else 'Switch on'
    if pid == PROX:
        return 'Release sensor' if on else 'Hold sensor on'
    if pid == PRESSURE:
        return 'Step off' if on else 'Step on'
    if pid == BEAT:
        return 'Beat off' if on else 'Beat on'
    return ''


class CircuitTestAction(bpy.types.Operator):
    bl_idname = 'bbe.test_circuit'
    bl_label = 'Test Circuit'
    bl_description = 'Test the powered network with live proximity sensors and a one-second logic clock'
    action: bpy.props.EnumProperty(items=[('START', 'Test', ''), ('INPUT', 'Operate', ''),
                                         ('STOP', 'Stop', '')], options={'SKIP_SAVE'})
    owner: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        obj = context.scene.objects.get(self.owner) if self.owner else context.active_object
        if self.action == 'STOP':
            stop()
        elif self.action == 'INPUT':
            study = current(context)
            if not study or obj not in study.switches:
                return {'CANCELLED'}
            study.operate(obj)
        elif eligible(obj):
            try:
                study = start(context, obj)
            except ValueError as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
            if not study.sources:
                self.report({'INFO'}, 'No connected power source. Connect a supply and test again.')
        else:
            return {'CANCELLED'}
        redraw()
        return {'FINISHED'}


def header(self, context):
    if current(context):
        self.layout.operator('bbe.test_circuit', text='Stop Circuit Test', icon='PAUSE').action = 'STOP'


def register():
    bpy.app.handlers.save_pre.append(before_save)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.append(recover_previews)
    bpy.app.timers.register(recover_previews, first_interval=0.0)
    bpy.utils.register_class(CircuitSensorPointer)
    bpy.utils.register_class(CircuitTestAction)
    bpy.types.VIEW3D_HT_header.prepend(header)
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        handlers.append(stop)


def unregister():
    stop()
    bpy.app.handlers.save_pre.remove(before_save)
    if bpy.app.timers.is_registered(recover_previews):
        bpy.app.timers.unregister(recover_previews)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.remove(recover_previews)
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        handlers.remove(stop)
    bpy.types.VIEW3D_HT_header.remove(header)
    bpy.utils.unregister_class(CircuitTestAction)
    bpy.utils.unregister_class(CircuitSensorPointer)

