from .. import curve_links
from .. import i18n
from ..furby_errors import report_error
import bpy
from ..utils import blend_utils, curve, dictionary
from ..utils.mirror_utils import ShowMessageBox
from ..builder import get_builder


import ctypes
from ctypes import wintypes

BUILDER = get_builder()

from mathutils import Vector

class BBE_OT_toggle_auto_snap(bpy.types.Operator):
    bl_idname = 'bbe.toggle_auto_snap'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Auto-Snap'
    bl_description = 'Toggle automatic snap placement for parts added from the Asset Browser'

    def execute(self, context):
        from ..utils.asset_browser_utils import toggle_auto_snap
        if not toggle_auto_snap():
            self.report({'WARNING'}, 'Could not save the Auto-Snap setting.')
            return {'CANCELLED'}
        return {'FINISHED'}


class MirrorAcrossX(bpy.types.Operator):
    """Mirror the object along the X axis."""

    bl_idname = "object.nms_universal_mirror_x"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Mirror Across X"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror( axis = "X", center = Vector((0,0,0)), auto_duplicate = False)
        return {"FINISHED"}
    
    
class MirrorAcrossY(bpy.types.Operator):
    """Mirror the object along the Y axis."""

    bl_idname = "object.nms_universal_mirror_y"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Mirror Across Y"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror( axis = "Y", center = Vector((0,0,0)))
        return {"FINISHED"}
    
class MirrorAcrossZ(bpy.types.Operator):
    """Mirror the object along the Z axis."""

    bl_idname = "object.nms_universal_mirror_z"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Mirror Across Z"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror( axis = "Z", center = Vector((0,0,0)))
        return {"FINISHED"}
    

class PeformAdvancedMirrorButton(bpy.types.Operator):
    """Perform Mirroring according to options selected."""

    bl_idname = "object.nms_advanced_mirror"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Perform Mirror"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        try:
            build_tool.advanced_mirror()
        except ValueError as error:
            self.report({'WARNING'},str(error))
            return {'CANCELLED'}
        return {"FINISHED"}
    

class Mirror(bpy.types.Operator):
    """Mirror the object local to itself."""

    bl_idname = "object.nms_mirror"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Mirror"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror("X", change_orientation = True)
        return {"FINISHED"}
    
class Flip(bpy.types.Operator):
    """Flip the object along the Y axis (Only available on certain Corvette pieces)"""

    bl_idname = "object.nms_flip"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Flip"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror("Z", change_orientation = True)
        return {"FINISHED"}
    
    
class Turn(bpy.types.Operator):
    """Turn the object along the Z axis (Only available on certain Corvette pieces)"""

    bl_idname = "object.nms_turn"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Turn"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        build_tool.mirror("Y", change_orientation = True)
        return {"FINISHED"}

    
class SelectDuplicates(bpy.types.Operator):
    """Select duplicate objects, leaving one object duplicated unselected, so that deletion is safe"""

    bl_idname = "object.nms_select_duplicates"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Cleanup Scene"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        result = blend_utils.find_duplicates()
        self.report({'INFO'}, f"Found {result} duplicates")
        return {"FINISHED"}
    
    
# Tool Operators ---
class ToggleRoom(bpy.types.Operator):
    bl_idname = "object.nms_toggle_room_visibility"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Toggle Room Visibility: Normal"
    bl_options = {
        "UNDO",
        "REGISTER",
    }  # I think this must pass "UNDO" because it changes objects, but it probably doesn't interact correctly with the plugin?

    def execute(self, context):
        scene = context.scene
        nms_base_tool = scene.nms_main
        nms_base_tool.toggle_room_visibility()
        return {"FINISHED"}
    
    
# Tool Operators ---
class Duplicate(bpy.types.Operator):
    """Duplicate the selected part."""

    bl_idname = "object.nms_duplicate"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Duplicate"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        duplicates = build_tool.duplicate()
        if duplicates:
            self.report({'INFO'}, f"Duplicated {len(duplicates)} objects")
            blend_utils.select(duplicates)
        return {"FINISHED"}


class Delete(bpy.types.Operator):
    """Remove the selected part from the scene."""

    bl_idname = "object.nms_delete"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Delete"
    bl_options = {"UNDO", "REGISTER"}

    remove_cabling: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    def invoke(self, context, event):
        from .. import cable_delete
        plan = cable_delete.make_plan(context, 'BUILDER')
        if plan and plan.attached:
            return cable_delete.ask(self, context, plan)
        return self._delete(context, plan)

    def draw(self, context):
        if hasattr(self, '_cables'):
            from .. import cable_delete
            cable_delete.draw(self)

    def execute(self, context):
        from .. import cable_delete
        plan = cable_delete.make_plan(context, 'BUILDER')
        if not cable_delete.valid(self, context, plan):
            self.report({'WARNING'}, "Selection or connections changed. Delete again to review.")
            return {'CANCELLED'}
        return self._delete(context, plan)

    def _delete(self, context, plan):
        if plan:
            plan.apply(context, self.remove_cabling, global_delete=True)
            return {'FINISHED'}
        scene = context.scene
        build_tool = scene.nms_build_tool
        deleted_count = build_tool.delete()
        self.report({'INFO'}, f"Deleted {deleted_count} objects")
        return {"FINISHED"}


class DuplicateAlongCurve(bpy.types.Operator):
    
    """Repeat the selected parts together along one guide curve."""

    bl_idname = "object.nms_duplicate_along_curve"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Duplicate Along Curve"
    bl_options = {"UNDO", "REGISTER"}
    
    number_of_objects: bpy.props.IntProperty(
        name="Number of Objects",
        default = 10,
        
        min=1,       # Absolute lowest value allowed
        max=1000,      # Absolute highest value allowed
        soft_min=5,  # Slider UI floor
        soft_max=500  # Slider UI ceiling
    )
    
    overall_Radius: bpy.props.FloatProperty(
        name="Overall Radius",
        default = 1.0,
        
        min=0.0,       # Absolute lowest value allowed
        max=100.0,      # Absolute highest value allowed
        soft_min=0.01,  # Slider UI floor
        soft_max=5.0   # Slider UI ceiling
    )

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        result = build_tool.duplicate_along_curve(self.number_of_objects, self.overall_Radius)
        if result == {"CANCELLED"}:
            return result
        return {"FINISHED"}

    def invoke(self, context, event):
        wm = context.window_manager
        selected_objects = bpy.context.selected_objects

        guide, seeds = curve.duplication_selection(selected_objects)
        if not seeds:
            curve.show_duplicate_selection_help(context)
            return {"CANCELLED"}

        if curve_links.has_followers(guide):
            return self.execute(context)
        else :
            return wm.invoke_props_dialog(self)
    

class CreateCurve(bpy.types.Operator):
    """Add a default Bezier curve to location of 3d cursor in scene"""

    bl_idname = "object.nms_create_curve"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Create Curve"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        cursor = bpy.context.scene.cursor
        bpy.ops.curve.primitive_bezier_curve_add(
            radius=1.0,
            location=cursor.location,
            rotation=(0, 0, 0)
        )
        curve_obj = bpy.context.active_object
        from ..curve_tools import open_viewport_controls
        open_viewport_controls(context, curve_obj)
        self.report({'INFO'}, f"Created Bezier Curve ({curve_obj.name}) on 3d cursor")
        return {"FINISHED"}
    

class Snap(bpy.types.Operator):
    """Snap the selected object to another selected object."""

    bl_idname = "object.nms_snap"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Snap"
    bl_options = {"UNDO", "REGISTER"}

    next_source: bpy.props.BoolProperty()
    prev_source: bpy.props.BoolProperty()
    next_target: bpy.props.BoolProperty()
    prev_target: bpy.props.BoolProperty()

    def execute(self, context):
        scene = context.scene
        build_tool = scene.nms_build_tool
        
        
        kwargs = {
            "next_source": self.next_source,
            "prev_source": self.prev_source,
            "next_target": self.next_target,
            "prev_target": self.prev_target,
        }
        return build_tool.snap(**kwargs)

    

class CurveBreakApart(bpy.types.Operator):
    """Break apart objects linked to curve."""

    bl_idname = "object.nms_curve_break_apart"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Detach Curve Parts"
    bl_options = {"UNDO", "REGISTER"}
    bl_description = "Detach all copies from a selected guide or one of its parts, preserving their positions"

    def execute(self, context):
        from ..curve_tools import selected_guide
        guides = dict.fromkeys(
            guide for obj in context.selected_objects
            if (guide := selected_guide(obj, context.scene, context.view_layer))
            and curve_links.has_followers(guide) and curve.is_bezier_or_nurbs_path(guide))
        if not guides:
            self.report({'WARNING'}, "Select a curve or one of its linked parts.")
            return {"CANCELLED"}
        unlinked_objects = []
        for guide in guides:
            _, duplicates = curve.apply_curve_transforms_and_detach(guide)
            unlinked_objects.extend(duplicates)
        context.view_layer.update()
        blend_utils.select([obj for obj in unlinked_objects if obj.visible_get()])
        from ..curve_studio import restore_if_left
        restore_if_left(context.scene)
        self.report({'INFO'}, f"Detached {len(unlinked_objects)} parts")
        return {"FINISHED"}
    

class CurveDelete(bpy.types.Operator):
    """Delete selected curve and objects linked to it"""

    bl_idname = "object.nms_curve_delete"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Delete Curve"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        from ..curve_tools import active_curve
        try:
            deleted_count = curve.delete_curve_and_children(active_curve(context))
            from ..curve_studio import restore_if_left
            restore_if_left(context.scene)
            self.report({'INFO'}, f"Deleted curve and {deleted_count} objects linked to it")
        except TypeError as error_message:
            report_error(self,{'ERROR'}, str(error_message))
            return {'CANCELLED'}
        return {"FINISHED"}

class SelectObjectParentCurve(bpy.types.Operator):
    """Select parent curve of object selected"""

    bl_idname = "object.nms_selecte_object_parent_curve"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Select Parent Curve"
    bl_options = {"UNDO", "REGISTER"}
    bl_description = "Select parent curve of object selected"

    def execute(self, context):
        scene = context.scene
        properties = scene.nms_properties
        properties.select_parent_curve()
        return {"FINISHED"}
    
class SelectChildrenOfCurve(bpy.types.Operator):
    """Select duplicated objects linked to a curve"""

    bl_idname = "object.nms_select_children_of_curve"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Select Curve Parts"
    bl_options = {"UNDO", "REGISTER"}
    bl_description = "Select duplicated objects linked to a curve"

    def execute(self, context):
        scene = context.scene
        properties = scene.nms_properties
        properties.select_children_of_curve()
        return {"FINISHED"}
    

class ShowCurveToolInfo(bpy.types.Operator):
    bl_idname = "object.nms_show_curve_info_popup"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Info"
    bl_description = "Show tips on how to use curve tool"

    def execute(self, context):

        message = (
                "Select the curve and press Tab to enter Edit Mode.\n"
                "Click a curve point to select it.\n"
                "Press Ctrl + T and move the mouse to twist the selected point.\n"
                "Press Alt + S and move the mouse to make the point thicker or thinner.\n"
                "When you're done, press Tab again to return to the normal viewport."
            )
        
        def draw(self, context):
            for line in message.split("\n"):
                i18n.localized_layout(self.layout).label(text=line)

        bpy.context.window_manager.popup_menu(
            draw,
            title="How to Edit curve after duplication ?",
            icon='HELP'
        )

        return {'FINISHED'}
    

    

    
    

    
classes = (
    BBE_OT_toggle_auto_snap,
    MirrorAcrossX,
    MirrorAcrossY,
    MirrorAcrossZ,
    PeformAdvancedMirrorButton,
    
    Duplicate,
    DuplicateAlongCurve,
    CreateCurve,
    CurveBreakApart,
    CurveDelete,
    
    SelectObjectParentCurve,
    SelectChildrenOfCurve,
    ShowCurveToolInfo,
    
    Delete,
    Mirror,
    Flip,
    Turn,
    ToggleRoom,
    Snap,
    
    SelectDuplicates,
)
