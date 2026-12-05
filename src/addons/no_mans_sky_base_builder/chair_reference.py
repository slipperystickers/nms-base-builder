"""Full-size seated references for the measured S_CHAIR0 scale range.

11 user captures (2026-12-02), including yaw and height controls, support
native-axis displacement (0, s-1, 1.032332*(s-1)). The forward coefficient
also matches this chair's SIT_INTO locator. The vertical term is empirical.
This is a reference pose, not a simulation of character-specific idle motion.
"""
import math

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix
from . import character_references
from .character_references import RACES

TAG = 'bbe_chair_reference'
ROOT_TAG = 'bbe_chair_reference_root'
TARGET = 'bbe_chair_reference_target'
SUPPORTED = 'S_CHAIR0'
RACE = 'bbe_chair_race'
DETAIL = 'bbe_chair_detailed'
WARNING = 'bbe_chair_asset_warning'
_tracking = False


def chair_id(obj):
    return str(obj.get('ObjectID', '')).lstrip('^') if obj else ''


def target(context):
    obj = context.view_layer.objects.active
    if context.mode != 'OBJECT' or obj is None or not obj.select_get():
        return None
    chair = obj.get(TARGET) if obj.get(TAG) else obj
    return chair if chair_id(chair) == SUPPORTED and chair.name in context.scene.objects else None


def reference(scene, chair):
    return next((obj for obj in scene.objects if obj.get(TAG) and obj.get(TARGET) == chair), None)


def valid_scale(chair):
    scale = chair.matrix_world.to_scale()
    return min(scale) > 0 and max(scale)-min(scale) <= max(scale)*1e-4 and chair.matrix_world.determinant() > 0


def settings(chair, model=None):
    """Older .blend files stored the chosen style only on the preview."""
    return (model and model.get(RACE)) or chair.get(RACE) or 'ASTRO_DEFAULT'


def apply_appearance(chair, model, race, appearance):
    mesh, detailed, warning = appearance
    model.data = mesh
    model[RACE] = race
    if not chair.library:
        chair[RACE] = race
    model[DETAIL] = detailed
    model[WARNING] = warning


def sync_scene_quality(scene, detailed):
    switched = missing = 0
    for model in scene.objects:
        if model.library or not model.get(TAG):
            continue
        chair = model.get(TARGET)
        if chair_id(chair) != SUPPORTED or chair.name not in scene.objects:
            continue
        race = settings(chair, model)
        try:
            appearance = character_references.resolved_mesh(race, 'CHAIR', detailed)
        except (ValueError, OSError) as exc:
            # Keep embedded geometry when both libraries are unavailable.
            model[WARNING] = str(exc)
            missing += 1
            continue
        apply_appearance(chair, model, race, appearance)
        switched += 1
        missing += bool(appearance[2])
    return switched, missing


def choose(context, race=None):
    global _tracking
    chair = target(context)
    if chair is None:
        raise ValueError('Select an Upholstered Chair (S_CHAIR0)')
    if not valid_scale(chair):
        raise ValueError('Use a positive, uniform chair scale for this preview')
    model = reference(context.scene, chair)
    race = race or settings(chair, model)
    appearance = character_references.resolved_mesh(race, 'CHAIR', bool(context.scene.bbe_detailed_proxies))
    if model is None:
        collection = bpy.data.collections.new('Chair character — ' + chair.name)
        collection['bbe_chair_reference_collection'] = True
        context.scene.collection.children.link(collection)
        root = bpy.data.objects.new('Chair character anchor', None)
        collection.objects.link(root)
        root[ROOT_TAG] = True
        root[TARGET] = chair
        root.hide_select = root.hide_render = True
        root.empty_display_size = .001
        for kind in ('COPY_LOCATION', 'COPY_ROTATION'):
            constraint = root.constraints.new(kind)
            constraint.target = chair
            constraint.target_space = constraint.owner_space = 'WORLD'
        model = bpy.data.objects.new('Chair character preview', appearance[0])
        collection.objects.link(model)
        model.parent = root
        model[TAG] = True
        model[TARGET] = chair
        model['reference_only'] = model['excluded_from_nms_export'] = True
        model.hide_render = True
        model.lock_location = model.lock_rotation = model.lock_scale = (True, True, True)
        # The anchor copies world rotation/position only, so parent and chair
        # scaling never shrinks the person. Library mesh is Blender Z-up.
        model.rotation_euler = (-math.pi/2, 0, 0)
        for axis, expression in ((1, 's-1.0'), (2, '1.032332*(s-1.0)')):
            driver = model.driver_add('location', axis).driver
            driver.type = 'SCRIPTED'
            driver.expression = expression
            variable = driver.variables.new()
            variable.name = 's'
            variable.type = 'TRANSFORMS'
            variable.targets[0].id = chair
            variable.targets[0].transform_type = 'SCALE_Y'
            variable.targets[0].transform_space = 'WORLD_SPACE'
    apply_appearance(chair, model, race, appearance)
    model.name = dict(RACES)[race] + ' — Chair character preview'
    model['bbe_chair_calibration_version'] = 1
    model.hide_set(False)
    from . import undo_guard
    undo_guard.track_generated_preview()
    _tracking = True
    return model


def remove_model(model):
    root = model.parent
    collections = list(model.users_collection)
    bpy.data.objects.remove(model, do_unlink=True)
    if root and root.get(ROOT_TAG):
        bpy.data.objects.remove(root, do_unlink=True)
    for collection in collections:
        if collection.get('bbe_chair_reference_collection') and not collection.objects and not collection.children:
            bpy.data.collections.remove(collection)


def prune():
    from . import undo_guard
    if not undo_guard.history_ready():
        return .25
    for scene in bpy.data.scenes:
        for obj in [item for item in scene.objects if item.get(TAG)]:
            chair = obj.get(TARGET)
            if chair is None or chair.name not in scene.objects or chair_id(chair) != SUPPORTED:
                remove_model(obj)
    for obj in list(bpy.data.objects):
        if obj.get(ROOT_TAG) and not obj.children:
            collections = list(obj.users_collection)
            bpy.data.objects.remove(obj, do_unlink=True)
            for collection in collections:
                if collection.get('bbe_chair_reference_collection') and not collection.objects and not collection.children:
                    bpy.data.collections.remove(collection)
    return None


@persistent
def queue_prune(*_):
    from . import undo_guard
    if not _tracking or undo_guard.restoring:
        return
    if not bpy.app.timers.is_registered(prune):
        bpy.app.timers.register(prune, first_interval=.25)


@persistent
def loaded(_):
    _open_picker.clear()
    global _tracking
    from . import undo_guard
    _tracking = any(obj.get(TAG) for obj in bpy.data.objects)
    if _tracking:
        for obj in bpy.data.objects:
            if obj.get(ROOT_TAG):
                obj.empty_display_size = .001
        for scene in bpy.data.scenes:
            if not scene.library:
                sync_scene_quality(scene, bool(scene.bbe_detailed_proxies))
        undo_guard.track_generated_preview()
        queue_prune()


def refresh_open_references():
    loaded(None)


_open_picker = {}


def picker_key(context):
    return context.window.as_pointer(), context.area.as_pointer()


class BBE_OT_chair_picker(bpy.types.Operator):
    bl_idname = 'bbe.chair_picker'
    bl_label = 'Choose Seated Character'
    bl_description = 'Choose a seated character. Click to show or hide an existing reference. Shift-click to change character'
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        chair = target(context)
        if (chair and _open_picker.get(picker_key(context)) != chair.session_uid
                and reference(context.scene, chair) and not event.shift):
            return bpy.ops.bbe.chair_character_preview(action='VISIBILITY')
        return self.execute(context)

    def execute(self, context):
        chair = target(context)
        if chair is None:
            return {'CANCELLED'}
        key = picker_key(context)
        if _open_picker.get(key) == chair.session_uid:
            _open_picker.pop(key)
        else:
            _open_picker[key] = chair.session_uid
        context.area.tag_redraw()
        return {'FINISHED'}


class BBE_OT_chair_character(bpy.types.Operator):
    bl_idname = 'bbe.chair_character_preview'
    bl_label = 'Character Preview'
    bl_description = 'Choose a full-size seated character that follows this chair'
    bl_options = {'REGISTER', 'UNDO'}
    race: bpy.props.EnumProperty(items=[(key, label, '') for key, label in RACES], default='ASTRO_DEFAULT')
    action: bpy.props.EnumProperty(items=[('SHOW', 'Show', ''), ('HIDE', 'Hide', ''),
                                         ('VISIBILITY', 'Show / hide', ''), ('REMOVE', 'Remove', '')])

    @classmethod
    def poll(cls, context):
        return target(context) is not None

    def execute(self, context):
        try:
            if self.action == 'SHOW':
                race = self.race if self.properties.is_property_set('race') else None
                model = choose(context, race)
                if race and model.get(DETAIL) and context.area and context.area.type == 'VIEW_3D':
                    shading = context.area.spaces.active.shading
                    if shading.type == 'SOLID':
                        shading.type = 'MATERIAL'
                if model.get(WARNING):
                    self.report({'WARNING'}, model[WARNING])
            else:
                chair = target(context)
                model = reference(context.scene, chair)
                if model is None:
                    return {'CANCELLED'}
                if context.view_layer.objects.active == model:
                    model.select_set(False)
                    chair.select_set(True)
                    context.view_layer.objects.active = chair
                if self.action == 'REMOVE':
                    remove_model(model)
                else:
                    model.hide_set(self.action == 'HIDE' or not model.hide_get())
        except (ValueError, OSError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if context.area:
            _open_picker.pop(picker_key(context), None)
            context.area.tag_redraw()
        return {'FINISHED'}


class BBE_PT_chair_character(bpy.types.Panel):
    bl_label = 'Character Preview'
    bl_idname = 'BBE_PT_chair_character'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'BBE'

    @classmethod
    def poll(cls, context):
        return target(context) is not None

    def draw(self, context):
        chair = target(context)
        model = reference(context.scene, chair)
        self.layout.label(text='Upholstered Chair')
        grid = self.layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for race, label in RACES:
            op = grid.operator('bbe.chair_character_preview', text=label,
                               depress=bool(model and model.get(RACE) == race))
            op.race = race
            op.action = 'SHOW'
        if model:
            row = self.layout.row(align=True)
            row.operator('bbe.chair_character_preview', text='Show' if model.hide_get() else 'Hide').action = 'VISIBILITY'
            row.operator('bbe.chair_character_preview', text='Remove').action = 'REMOVE'
        self.layout.label(text='Full-size reference • not exported')
        if not valid_scale(chair):
            self.layout.label(text='Use uniform, positive scale', icon='ERROR')
        elif not .001 <= chair.matrix_world.to_scale().y <= 1.00001:
            self.layout.label(text='Outside the tested size range', icon='INFO')


class BBE_GGT_chair_character(bpy.types.GizmoGroup):
    bl_idname = 'BBE_GGT_chair_character'
    bl_label = 'Chair Character Preview'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT'}

    @classmethod
    def poll(cls, context):
        from . import undo_guard
        chair = target(context) if not undo_guard.restoring and len(context.selected_objects) == 1 else None
        key = picker_key(context) if context.area else None
        if not chair or _open_picker.get(key) != chair.session_uid:
            _open_picker.pop(key, None)
        return chair is not None

    def setup(self, context):
        self.card = self.gizmos.new('BBE_GT_tube_button')
        self.card.hide_select = True
        self.card.color, self.card.alpha = (.055, .07, .09), .96
        self.buttons = []
        choices = [('SHOW', race, label) for race, label in RACES]
        choices.extend((('REMOVE', None, 'Remove'), ('PICK', None, 'Close')))
        for action, race, label in choices:
            button = self.gizmos.new('BBE_GT_tube_button')
            button.text = label
            button.color, button.alpha = (.18, .23, .29), 1
            button.color_highlight, button.alpha_highlight = (.22, .43, .61), 1
            button.use_tooltip = True
            if action == 'PICK':
                operator = button.target_set_operator('bbe.chair_picker')
            else:
                operator = button.target_set_operator('bbe.chair_character_preview')
                operator.action = action
            if race:
                operator.race = race
            self.buttons.append(button)
        self.card.buttons = tuple(self.buttons)

    def draw_prepare(self, context):
        from .bubble_controls import panel_position, projected_bounds, overlap
        from .viewport_overlay import studio_obstacles
        scale = context.preferences.system.ui_scale
        region = context.region
        chair = target(context)
        bounds = projected_bounds(context, chair) if chair else None
        left, right = 10*scale, region.width-10*scale
        for side in context.area.regions:
            if side.type == 'TOOLS' and side.width > 1 and context.space_data.show_region_toolbar:
                left = max(left, side.x + side.width - region.x + 6*scale)
            if side.type == 'UI' and side.width > 1 and context.space_data.show_region_ui:
                right = min(right, side.x - region.x - 6*scale)
        view = (left, 18*scale, right, region.height-42*scale)
        if bounds is None or not overlap(bounds, view):
            self.card.hide = True
            for button in self.buttons:
                button.hide = True
            return
        model = reference(context.scene, chair)
        rows = (len(RACES) + 1) // 2
        obstacles = [bounds]
        obstacles.extend((sx, sy, sx+sw, sy+sh) for sx, sy, sw, sh in studio_obstacles(context))
        if model and not model.hide_get():
            model_bounds = projected_bounds(context, model)
            if model_bounds:
                obstacles.append(model_bounds)
        self.card.hide = False
        remove, picker = self.buttons[-2:]
        if _open_picker.get(picker_key(context)) != chair.session_uid:
            for button in self.buttons:
                button.hide = True
            button = picker
            button.text = ('Show reference' if model.hide_get() else 'Hide reference') if model else 'Choose character'
            width, height = min(125*scale, right-left), 24*scale
            x, y = panel_position(bounds, obstacles, view, (width, height), gap=42*scale)
            rect = (x, y, x+width, y+height)
            if any(overlap(rect, obstacle) for obstacle in obstacles):
                self.card.hide = True
                return
            button.hide = False
            button.matrix_basis = self.card.matrix_basis = Matrix.Translation((x, y, 0))
            button.width = self.card.width = width
            button.height = self.card.height = height
            button.font_size = 11*scale
            self.card.lines = ((0, 0, '', (0, 0, 0, 0)),)
            return
        from .pilot_reference import picker_position
        width = min(310*scale, right-left)
        height = (53 + 27*(rows + 1))*scale
        x, y = picker_position(context, width, height)
        picker.text = 'Close'
        self.card.matrix_basis = Matrix.Translation((x, y, 0))
        self.card.width, self.card.height, self.card.font_size = width, height, 11*scale
        self.card.lines = ((9*scale, height-17*scale, 'Chair · Character preview', (.94, .95, .97, 1)),
                           (9*scale, 8*scale, 'Full size · Excluded from game export', (.72, .79, .85, 1)))
        stride = (width - 12*scale)/2
        for index, button in enumerate(self.buttons):
            if index < len(RACES):
                row, col = divmod(index, 2)
                button.hide = False
                active = model and model.get(RACE) == RACES[index][0]
                button.color = (.17, .36, .5) if active else (.18, .23, .29)
            else:
                row, col = rows, index-len(RACES)
                button.hide = button == remove and model is None
            button.matrix_basis = Matrix.Translation((x+8*scale+col*stride, y+height-(49+27*row)*scale, 0))
            button.width, button.height, button.font_size = stride-4*scale, 23*scale, 11*scale


_classes = (BBE_OT_chair_picker, BBE_OT_chair_character, BBE_PT_chair_character, BBE_GGT_chair_character)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.app.handlers.load_post.append(loaded)
    bpy.app.handlers.depsgraph_update_post.append(queue_prune)
    if not bpy.app.timers.is_registered(refresh_open_references):
        bpy.app.timers.register(refresh_open_references, first_interval=.1)


def unregister():
    _open_picker.clear()
    if bpy.app.timers.is_registered(refresh_open_references):
        bpy.app.timers.unregister(refresh_open_references)
    for handlers, callback in ((bpy.app.handlers.load_post, loaded), (bpy.app.handlers.depsgraph_update_post, queue_prune)):
        if callback in handlers:
            handlers.remove(callback)
    if bpy.app.timers.is_registered(prune):
        bpy.app.timers.unregister(prune)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
