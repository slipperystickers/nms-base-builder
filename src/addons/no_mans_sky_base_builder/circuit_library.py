"""Place editable electrical examples through BBE's native part and cable paths."""
from math import pi
from pathlib import Path
import textwrap
import bpy
import bpy.utils.previews
from mathutils import Matrix, Vector
from . import circuit_plans as plans
from . import builder_v2, cable_connections as cables
from .builder import get_builder
from .utils import blend_utils, mirror_pivot

_art = None


def diagram(kind):
    global _art
    if _art is None:
        _art = bpy.utils.previews.new()
    if kind not in _art:
        path = Path(__file__).parent / 'images' / 'circuits' / (kind.lower() + '.png')
        _art.load(kind, str(path), 'IMAGE')
    return _art[kind].icon_id


def clear_art():
    global _art
    if _art is not None:
        bpy.utils.previews.remove(_art)
        _art = None


class CircuitRow(bpy.types.PropertyGroup):
    pass


class BBE_UL_circuits(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=plans.CATALOG[item.name][0], icon_value=diagram(item.name))


class CircuitLibrary(bpy.types.Operator):
    bl_idname = 'bbe.circuit_library'
    bl_label = 'Circuit Library'
    bl_description = 'Place a wired circuit at the 3D cursor with its controls and example lights'
    bl_options = {'UNDO'}

    entries: bpy.props.CollectionProperty(type=CircuitRow, options={'SKIP_SAVE'})
    index: bpy.props.IntProperty(min=0, max=len(plans.CATALOG) - 1, options={'SKIP_SAVE'})
    seconds: bpy.props.IntProperty(name='Delay (seconds)', default=5, min=1, max=60,
                                  description='One Auto Switch per nominal one-second game tick')

    increment_one: bpy.props.IntProperty(name='Points per press', default=1, min=1, max=9)
    increment_two: bpy.props.IntProperty(name='Points per press', default=1, min=1, max=99)
    steps: bpy.props.IntProperty(name='Steps', default=4, min=2, max=plans.MAX_SEQUENCER_STEPS)
    loop: bpy.props.BoolProperty(name='Loop', default=True,
                                description='Advance from the last step back to the first')

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def invoke(self, context, event):
        self.entries.clear()
        for kind in plans.CATALOG:
            self.entries.add().name = kind
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text='Place Circuit')

    def draw(self, context):
        layout = self.layout
        layout.template_list('BBE_UL_circuits', '', self, 'entries', self, 'index', rows=4, maxrows=4)
        kind = tuple(plans.CATALOG)[self.index]
        info = layout.row()
        info.template_icon(icon_value=diagram(kind), scale=3)
        col = info.column(align=True)
        col.label(text=plans.CATALOG[kind][0])
        for line in textwrap.wrap(plans.CATALOG[kind][1], width=49):
            col.label(text=line)
        if kind in ('TIMER', 'HOLD'):
            layout.prop(self, 'seconds', text='Hold (seconds)' if kind == 'HOLD' else 'Delay (seconds)')
        if kind in ('SCORE1', 'SCORE2'):
            layout.prop(self, 'increment_one' if kind == 'SCORE1' else 'increment_two')
        if kind == 'SEQUENCER':
            layout.prop(self, 'steps')
            layout.prop(self, 'loop')
            layout.label(text='After the last step, Next returns to step 1.' if self.loop
                         else 'The last output stays on until Reset.')
        if kind in ('COUNTER', 'RAM'):
            layout.label(text='Let the lamps settle between presses.')
        if kind == 'RAM':
            layout.label(text='Address off selects 0. Address on selects 1.')
        layout.label(text='Place at the 3D cursor. Fuel the generator in game.', icon='INFO')

    def execute(self, context):
        kind = tuple(plans.CATALOG)[self.index]
        increment = self.increment_two if kind == 'SCORE2' else self.increment_one
        from . import corvette_cables
        if corvette_cables.prompt(context, 'bbe.circuit_library', index=self.index, seconds=self.seconds,
                                  increment_one=self.increment_one, increment_two=self.increment_two,
                                  steps=self.steps, loop=self.loop):
            return {'FINISHED'}
        plan = plans.build_plan(kind, self.seconds, increment, steps=self.steps, loop=self.loop)
        builder = get_builder()
        before = set(bpy.data.objects)
        selected = list(context.selected_objects)
        active = context.view_layer.objects.active
        origin = context.scene.cursor.location.copy()
        parts = []
        try:
            for device in plan.devices:
                obj = builder_v2.add_part(device.part, builder_object=builder).object
                place = origin + Vector((device.x * 1.8, device.y * 1.8, device.z))
                pose = Matrix.Translation(place) @ builder_v2.X_ROT_90
                if device.wall_panel:
                    pose = Matrix.Translation(place) @ Matrix.Rotation(pi, 4, 'X') @ Matrix.Scale(plans.PANEL_SCALE, 4)
                obj.matrix_world = (mirror_pivot.display_matrix(pose, device.part)
                                    if mirror_pivot.is_normalized(obj) else pose)
                obj.name = plans.CATALOG[kind][0] + ' - ' + device.label
                parts.append(obj)
            context.view_layer.update()
            for pins in plan.nets().values():
                # Short branches keep the wiring legible when a supply feeds many gates.
                positions = {(i, pin): cables.sockets(parts[i], cables.POWER)[pin] for i, pin in pins}
                attached = [pins[0]]
                for b in pins[1:]:
                    a = min(attached, key=lambda pin: (positions[pin] - positions[b]).length_squared)
                    cables.connect(parts[a[0]], a[1], parts[b[0]], b[1], cables.POWER, builder,
                                   check_existing=False, allow_feedback=True)
                    attached.append(b)
            blend_utils.select(parts)
        except Exception as exc:
            created = set(bpy.data.objects) - before
            if created:
                bpy.data.batch_remove(created)
            for obj in selected:
                obj.select_set(True)
            context.view_layer.objects.active = active
            self.report({'ERROR'}, f'Could not place circuit: {exc}')
            return {'CANCELLED'}
        self.report({'INFO'}, plans.CATALOG[kind][0] + ' placed. Fuel the generator or connect base power.')
        return {'FINISHED'}


CLASSES = (CircuitRow, BBE_UL_circuits, CircuitLibrary)
