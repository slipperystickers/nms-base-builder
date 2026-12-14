"""Native mesh references and modular staff assembly in the Equipment Manager."""
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

import bpy
import numpy as np
from mathutils import Color

from . import equipment_data, equipment_orbit, ship_core, staff_builder_ui, staff_parts, tool_finish

is_modular = staff_parts.is_modular
RES = Path(__file__).resolve().parents[1]/'resources'/'equipment_previews.zip'
W, H = 480, 192
DIALOG_VIEW = None
COLOR_FIELDS = ('paint','crystal','body','accent','base')
COLOR_NAMES = ('Paint','Crystal','Body','Body accent','Bare metal')



@lru_cache(maxsize=40)
def _layer(key):
    with ZipFile(RES) as archive:
        try:
            return np.frombuffer(archive.read(key), np.uint8).reshape(H,W,4)
        except KeyError:
            return None


def _key(tool, equipped_custom=None):
    model = staff_parts.model_name(tool)
    custom = ship_core.get(tool,'CustomisationData',{})
    if is_modular(tool):
        return staff_parts.groups(tool),staff_parts.colours(custom)
    if not ship_core.get(custom,'Colours'):
        custom = equipped_custom
    return (model,),tool_finish.saved_finish(custom)


@lru_cache(maxsize=6)
def _image(key):
    parts, palette = key
    if any(not part for part in parts):
        return None
    # Approximate material groups are shaded from triangles of each native scene.
    colours = np.clip(np.asarray(palette, dtype=np.float32),0,1) ** (1/2.2)
    result = np.zeros((H,W,4),dtype=np.uint8)
    for part in parts:
        layer = _layer(part)
        if layer is None:
            return None
        visible = layer[:,:,3] != 0
        channels = layer[:,:,1][visible].astype(np.int16)-1
        intensity = layer[:,:,0][visible].astype(np.float32)
        result[:,:,:3][visible] = np.minimum(255,(.18+.82*colours[channels])*intensity[:,None])
        result[:,:,3][visible] = 255
    return result


def preview_caption(tool):
    if is_modular(tool):
        return 'Staff parts · approximate finish' if all(staff_parts.groups(tool)) else 'Staff parts unavailable'
    return 'Game textures · seed variants may differ' if equipment_orbit.mesh(staff_parts.model_name(tool)) is not None else 'Model preview unavailable'


def draw_preview(manager, tool, x, y, w, h):
    """Draw in the manager's post-flush layer, in logical panel coordinates."""
    equipment_orbit.draw(_key(tool),equipment_orbit.Camera(),(x,y,w,h),manager.FRAME)


def close_dialog():
    global DIALOG_VIEW
    staff_builder_ui.close(DIALOG_VIEW)
    DIALOG_VIEW = None


def clear_previews():
    close_dialog()
    equipment_orbit.clear()
    _image.cache_clear()
    _layer.cache_clear()


def part_enum(label, slot):
    return bpy.props.EnumProperty(name=label,items=[(identifier,name,'') for identifier,name in staff_parts.PARTS[slot]])


class BBE_OT_equipment_staff(bpy.types.Operator):
    bl_idname = 'bbe.equipment_staff'
    bl_label = 'Assemble Voltaic Staff'
    bl_description = 'Combine a head, core and backbone and preview the assembled staff'

    action: bpy.props.EnumProperty(items=[('CREATE','Create',''),('EDIT','Edit','')],options={'HIDDEN'})
    name: bpy.props.StringProperty(name='Name', default='Voltaic Staff', maxlen=64)
    grade: bpy.props.EnumProperty(name='Class', items=[(g, g, '') for g in equipment_data.TOOL_CLASSES],
                                  default='C', options={'SKIP_SAVE'})
    head: part_enum('Head','head')
    core: part_enum('Core','core')
    backbone: part_enum('Backbone','backbone')
    paint: bpy.props.FloatVectorProperty(name='Paint',subtype='COLOR',size=3,min=0,max=1)
    crystal: bpy.props.FloatVectorProperty(name='Crystal',subtype='COLOR',size=3,min=0,max=1)
    body: bpy.props.FloatVectorProperty(name='Body',subtype='COLOR',size=3,min=0,max=1)
    accent: bpy.props.FloatVectorProperty(name='Body accent',subtype='COLOR',size=3,min=0,max=1)
    base: bpy.props.FloatVectorProperty(name='Bare metal',subtype='COLOR',size=3,min=0,max=1)

    def invoke(self,context,event):
        global DIALOG_VIEW
        from . import equipment_ui as ui, equipment_data as data
        s = ui.SESSION
        try:
            if not s: raise ValueError('Open the Multi-Tool manager first.')
            if DIALOG_VIEW:
                self.report({'WARNING'},'A staff is already being edited.')
                return {'CANCELLED'}
            self._session = s
            self._context = s['context']
            if self.action == 'EDIT':
                self._index = s['index']
                tool = data.tool(s['root'], self._context, self._index)
                if not is_modular(tool):
                    raise ValueError('Select a modular Voltaic Staff to edit its parts.')
                self.name = ship_core.get(tool,'Name') or 'Voltaic Staff'
                self._custom = ship_core.translate(ship_core.get(tool,'CustomisationData',{}))
            else:
                rack = ship_core.get(ship_core.player(s['root'], self._context), 'Multitools', [])
                if not any(isinstance(ship_core.get(slot,'Seed'),list) and
                           ship_core.get(slot,'Seed')[:1] == [False] for slot in rack):
                    if not rack:
                        raise ValueError('This save context has no carried multi-tool slots for a new staff.')
                    raise ValueError('No free carried slot for a staff. Select a carried tool and click Move to weapon rack.')
                tool = staff_parts.new_staff()
                self.name = tool['Name']
                self.grade = tool['Store']['Class']['InventoryClass']
                self._template = tool
                self._custom = tool['CustomisationData']
            for field,gid in zip(staff_parts.PARTS,staff_parts.groups(tool)):
                if not gid:
                    raise ValueError('This staff uses unrecognised parts.')
                setattr(self,field,gid)
            for field,rgb in zip(COLOR_FIELDS,staff_parts.colours(self._custom)):
                setattr(self,field,rgb)
            self._original_colours = self._colours()
            s['busy'] = True
            DIALOG_VIEW = self._view = staff_builder_ui.start(self,context)
            context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        except (ValueError,KeyError,TypeError) as exc:
            if s:
                s['error'] = str(exc)
                ui.finish_dialog()
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}

    def _colours(self):
        return tuple(tuple(getattr(self,name)) for name in COLOR_FIELDS)

    def modal(self,context,event):
        return staff_builder_ui.modal(self._view,context,event)

    def execute(self,context):
        close_dialog()
        from . import equipment_ui as ui, equipment_data as data
        try:
            s = ui.SESSION
            if s is not self._session or s['context'] != self._context:
                raise ValueError('The selected save context changed. Open the staff builder again.')
            palette = self._colours()
            changes = {i:rgb for i,rgb in enumerate(palette) if self.action == 'CREATE' or rgb != self._original_colours[i]}
            custom = staff_parts.customise(self._custom,(self.head,self.core,self.backbone),changes)
            if self.action == 'CREATE':
                candidate = self._template
                candidate['CustomisationData'] = custom
                candidate['Name'] = ship_core.clean_equipment_name(self.name)
                candidate['Store']['Class']['InventoryClass'] = self.grade
                ship_core.ensure_class_supercharges(candidate['Store'], self.grade)
                index = data.create_staff(s['root'], self._context, candidate)
            else:
                index = self._index
                if custom == self._custom:
                    return {'FINISHED'}
                data.set_tool_customisation(s['root'], self._context, index, custom)
            s['dirty'] = True
            ui.refresh(select_index=index)
            return {'FINISHED'}
        except (ValueError,KeyError,TypeError) as exc:
            if ui.SESSION:
                ui.SESSION['error'] = str(exc)
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        finally:
            ui.finish_dialog()

    def cancel(self,context):
        if DIALOG_VIEW is getattr(self,'_view',None) and DIALOG_VIEW:
            close_dialog()
            from . import equipment_ui
            equipment_ui.finish_dialog()


def _colour_hex(rgb):
    srgb = Color(rgb).from_scene_linear_to_srgb()
    return '#' + ''.join(f'{round(min(1., max(0., channel)) * 255):02X}' for channel in srgb)


def _read_hex(props):
    return props.get('invalid_hex', _colour_hex(props.colour))


def _write_hex(props, value):
    digits = value.strip().removeprefix('#')
    if len(digits) == 3:
        digits = ''.join(ch * 2 for ch in digits)
    # Blender also copies an alpha byte. Staff material controls edit RGB only.
    if len(digits) not in (6, 8) or any(ch not in '0123456789abcdefABCDEF' for ch in digits):
        props['invalid_hex'] = value
        return
    if 'invalid_hex' in props:
        del props['invalid_hex']
    if digits[:6].upper() != _colour_hex(props.colour)[1:]:
        srgb = [int(digits[i:i+2], 16) / 255 for i in (0, 2, 4)]
        props.colour = Color(srgb).from_srgb_to_scene_linear()


def _preview_colour(props, context):
    if 'invalid_hex' in props:
        del props['invalid_hex']
    # Blender calls RNA property updates on OperatorProperties, not the operator.
    view = DIALOG_VIEW
    if view and view['colour_popup'] == props.as_pointer():
        setattr(view['operator'], props.field, tuple(props.colour))
        view['area'].tag_redraw()


class BBE_OT_staff_colour(bpy.types.Operator):
    bl_idname = 'bbe.staff_colour'
    bl_label = 'Staff Colour'
    bl_options = {'INTERNAL'}

    field: bpy.props.EnumProperty(items=[(key,label,'') for key,label in zip(COLOR_FIELDS,COLOR_NAMES)],
                                  options={'HIDDEN','SKIP_SAVE'})

    colour: bpy.props.FloatVectorProperty(name='Colour', subtype='COLOR', size=3, min=0, max=1,
                                          options={'SKIP_SAVE'}, update=_preview_colour)
    hex_value: bpy.props.StringProperty(name='Hex', description='sRGB hexadecimal colour, for example #19A4DF',
                                        options={'SKIP_SAVE'}, get=_read_hex, set=_write_hex)

    def invoke(self,context,event):
        if not DIALOG_VIEW or DIALOG_VIEW['colour_popup']:
            return {'CANCELLED'}
        self._view = DIALOG_VIEW
        self._original = tuple(getattr(self._view['operator'],self.field))
        self.colour = self._original
        self._view['colour_popup'] = self.properties.as_pointer()
        label = COLOR_NAMES[COLOR_FIELDS.index(self.field)]
        return context.window_manager.invoke_props_dialog(self,width=245,title=label,confirm_text='Apply colour')

    def draw(self,context):
        self.layout.template_color_picker(self,'colour',value_slider=True)
        row = self.layout.split(factor=.82, align=True)
        row.alert = 'invalid_hex' in self.properties
        row.prop(self,'hex_value')
        row.prop(self,'colour',text='')
        if row.alert:
            self.layout.label(text='Enter an sRGB hex colour, e.g. #19A4DF.', icon='ERROR')

    def _finish(self, rgb):
        if DIALOG_VIEW is not getattr(self, '_view', None) or not DIALOG_VIEW:
            return False
        if DIALOG_VIEW['colour_popup'] != self.properties.as_pointer():
            return False
        setattr(DIALOG_VIEW['operator'], self.field, tuple(rgb))
        DIALOG_VIEW['colour_popup'] = False
        DIALOG_VIEW['area'].tag_redraw()
        return True

    def execute(self,context):
        if 'invalid_hex' in self.properties:
            self.report({'WARNING'}, 'Enter a valid hex colour before applying.')
            self.cancel(context)
            return {'CANCELLED'}
        return {'FINISHED'} if self._finish(self.colour) else {'CANCELLED'}

    def cancel(self,context):
        self._finish(self._original)


CLASSES = (BBE_OT_staff_colour, BBE_OT_equipment_staff)
