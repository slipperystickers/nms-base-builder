"""Per-object modelling opacity. Keep save data and shared material colours intact."""
import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty

# Missing object attributes resolve to zero in the material preview shader.
FADE = '_bbe_viewport_fade'
BASE = '_bbe_opacity_original'
ART = 'bbe_solid_art_original_alpha'
MENU = 'BBE_MT_viewport_opacity'
SURFACES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}
_solid_modes = {}
_targets = {}
_reindex = True


def image(obj):
    return obj.type == 'EMPTY' and obj.empty_display_type == 'IMAGE'


def supported(obj):
    return obj and obj.is_editable and (obj.type in SURFACES or image(obj))


def active(context):
    obj = context.active_object
    return obj if supported(obj) and obj.select_get() else None


def percent(obj):
    return round((1.0 - obj.get(FADE, 0.0)) * 100)


def paint_color(obj, rgba):
    """Keep the authored alpha when BBE recolours or swaps the mesh."""
    obj.color = rgba
    if BASE in obj:
        obj[BASE][0] = float(rgba[3])
        obj.color[3] = float(rgba[3]) * (1 - obj[FADE])
    if ART in obj:
        obj[ART] = obj.color[3]
        obj.color[3] = 0


def original_color(obj):
    rgba = tuple(obj.color)
    return (*rgba[:3], obj[BASE][0]) if BASE in obj else rgba


def set_percent(obj, value):
    _change(obj, value)
    redraw()


def _change(obj, value):
    global _reindex
    if not supported(obj) or value == percent(obj):
        return
    fresh = BASE not in obj
    if fresh:
        obj[BASE] = [float(obj.get(ART, obj.color[3])),
                     float(obj.use_empty_image_alpha) if image(obj) else 0.0]
    alpha, use_image_alpha = obj[BASE]
    if value >= 100:
        del obj[FADE]
        del obj[BASE]
        if image(obj):
            obj.use_empty_image_alpha = bool(use_image_alpha)
    else:
        obj[FADE] = 1.0 - value / 100.0
        if image(obj):
            obj.use_empty_image_alpha = True
            alpha = value / 100.0
        else:
            alpha *= value / 100.0
    if ART in obj:
        # The Workbench decal is a separate draw pass. Keep its backing invisible.
        obj[ART] = alpha
    else:
        obj.color[3] = alpha
    obj.update_tag(refresh={'OBJECT'})
    if (fresh or value >= 100) and not image(obj):
        from . import viewport_cutaway, cutaway_materials
        _reindex = True
        cutaway_materials.dirty()
        viewport_cutaway.queue_sync()


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def changed(scene):
    return [o for o in scene.objects if FADE in o and supported(o)]


def index_targets():
    """Scan only on membership changes, never per frame or per slider tick."""
    global _reindex
    if _reindex:
        _targets.clear()
        for scene in bpy.data.scenes:
            objects = [o for o in scene.objects if FADE in o and o.type in SURFACES]
            if objects:
                _targets[scene.session_uid] = objects
        _reindex = False


def surfaces(scene):
    return _targets.get(scene.session_uid, ())


def scene_changed(graph):
    global _reindex
    if _targets and (graph.id_type_updated('COLLECTION') or graph.id_type_updated('SCENE')):
        _reindex = True
        return True
    return False


def sync_solid(space, wanted):
    # Workbench reads per-object RGBA only in Object colour mode. Remember the
    # user's colour source independently in each viewport. Never change shading type.
    key = space.as_pointer()
    shading = space.shading
    if wanted and shading.type == 'SOLID':
        if key not in _solid_modes:
            _solid_modes[key] = (space, shading.color_type)
            shading.color_type = 'OBJECT'
    elif key in _solid_modes:
        _, previous = _solid_modes.pop(key)
        if shading.color_type == 'OBJECT':
            shading.color_type = previous


def needs_sync(space, scene):
    wanted = bool(surfaces(scene))
    if wanted and space.shading.type == 'SOLID':
        return space.as_pointer() not in _solid_modes
    return space.as_pointer() in _solid_modes


def suspend():
    global _reindex
    for space, _ in tuple(_solid_modes.values()):
        try:
            sync_solid(space, False)
        except ReferenceError:
            pass
    _solid_modes.clear()
    _targets.clear()
    _reindex = True


class BBE_OT_opacity_action(bpy.types.Operator):
    bl_idname = 'bbe.opacity_action'
    bl_label = 'Viewport opacity'
    bl_description = 'Select a faded object or restore its original viewport appearance'
    bl_options = {'UNDO', 'INTERNAL'}

    action: EnumProperty(items=[(a, a.title(), '') for a in ('SELECT', 'RESET', 'ALL', 'MATCH', 'SELECTION')])
    name_key: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        if self.action in {'RESET', 'SELECT'}:
            obj = context.scene.objects.get(self.name_key)
            if not supported(obj):
                return {'CANCELLED'}
            if self.action == 'SELECT':
                if obj not in context.selectable_objects or context.mode != 'OBJECT':
                    self.report({'INFO'}, 'Return to Object Mode and show this object to select it.')
                    return {'CANCELLED'}
                for other in context.selected_objects:
                    other.select_set(False)
                obj.select_set(True)
                context.view_layer.objects.active = obj
                redraw()
                return {'FINISHED'}
            objects = [obj]
        elif self.action == 'ALL':
            objects = changed(context.scene)
        else:
            objects = context.selected_objects
        if self.action == 'MATCH' and not active(context):
            return {'CANCELLED'}
        value = percent(active(context)) if self.action == 'MATCH' else 100
        for obj in objects:
            _change(obj, value)
        redraw()
        return {'FINISHED'}


class BBE_MT_viewport_opacity(bpy.types.Menu):
    bl_idname = MENU
    bl_label = 'Viewport opacity'

    def draw(self, context):
        layout = self.layout
        obj = active(context)
        if obj:
            layout.label(text=obj.name, icon='IMAGE_DATA' if image(obj) else 'OBJECT_DATA')
            layout.prop(obj, 'bbe_view_opacity', text='Opacity (%)', slider=True)
            if len(context.selected_objects) > 1:
                row = layout.row(align=True)
                row.operator('bbe.opacity_action', text='Apply to selected').action = 'MATCH'
                row.operator('bbe.opacity_action', text='Reset selected').action = 'SELECTION'
        else:
            layout.label(text='Select a part, blank, curve or reference image.')
        items = sorted(changed(context.scene), key=lambda o: o.name.casefold())
        if not items:
            layout.label(text='No opacity adjustments in this scene.')
            return
        layout.separator()
        row = layout.row()
        row.label(text=f'Adjusted objects ({len(items):,})')
        row.operator('bbe.opacity_action', text='Reset all', icon='LOOP_BACK').action = 'ALL'
        if hasattr(layout, 'list_window'):
            box, start = layout.list_window('bbe_opacity_offset', len(items), min(8, len(items)), 28)
        else:
            box, start = layout, 0
        for target in items[start:start + 8]:
            row = box.split(factor=.77)
            select = row.operator('bbe.opacity_action', text=f'{percent(target)}%   {target.name}',
                                  icon='IMAGE_DATA' if image(target) else 'OBJECT_DATA', depress=target == obj)
            select.action, select.name_key = 'SELECT', target.name
            reset = row.operator('bbe.opacity_action', text='Reset')
            reset.action, reset.name_key = 'RESET', target.name
        layout.label(text='Click a name to select it, even at 0% opacity.')


class BBE_OT_opacity_drag(bpy.types.Operator):
    bl_idname = 'bbe.opacity_drag'
    bl_label = 'Adjust viewport opacity'
    bl_options = {'UNDO', 'INTERNAL'}

    left: IntProperty(options={'SKIP_SAVE'})
    width: IntProperty(options={'SKIP_SAVE'})

    def move(self, event):
        value = round((event.mouse_x - self.left) * 100 / max(1, self.width))
        set_percent(self.obj, max(0, min(100, value)))

    def invoke(self, context, event):
        self.obj = active(context)
        if not self.obj:
            return {'CANCELLED'}
        self.before = percent(self.obj)
        self.move(event)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'} or active(context) != self.obj:
            self.cancel(context)
            return {'CANCELLED'}
        if event.type == 'MOUSEMOVE':
            self.move(event)
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.move(event)
            return {'FINISHED'}
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        try:
            set_percent(self.obj, self.before)
        except ReferenceError:
            pass


_CLASSES = BBE_OT_opacity_action, BBE_MT_viewport_opacity, BBE_OT_opacity_drag


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.bbe_view_opacity = IntProperty(
        name='Viewport opacity', description='Adjust this object in Blender only. 100 restores its original appearance',
        min=0, max=100, default=100, subtype='PERCENTAGE', get=percent, set=set_percent)
    bpy.types.WindowManager.bbe_opacity_offset = IntProperty(min=0, options={'SKIP_SAVE'})


def unregister():
    del bpy.types.WindowManager.bbe_opacity_offset
    del bpy.types.Object.bbe_view_opacity
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)