"""Use the visible surface under the viewport pointer as the test visitor."""
import bpy
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d


def sensor_under_pointer(context, study, x, y):
    for area in context.window.screen.areas:
        if area.type != 'VIEW_3D':
            continue
        for region in area.regions:
            if region.type != 'WINDOW' or not (region.x <= x < region.x+region.width and
                                                region.y <= y < region.y+region.height):
                continue
            # Floating sidebars and tool shelves can overlap the window region.
            if any(r.type != 'WINDOW' and r.width > 1 and r.height > 1 and
                   r.x <= x < r.x+r.width and r.y <= y < r.y+r.height for r in area.regions):
                return None
            with context.temp_override(area=area, region=region):
                view = context.region_data
                if not view or context.scene != study.scene:
                    return None
                point = (x-region.x, y-region.y)
                origin = region_2d_to_origin_3d(region, view, point, clamp=context.space_data.clip_end)
                direction = region_2d_to_vector_3d(region, view, point)
                hit, _, _, _, obj, _ = study.scene.ray_cast(context.evaluated_depsgraph_get(), origin, direction)
                if (hit and obj.original in study.sensors and
                        obj.original.visible_get(view_layer=context.view_layer, viewport=context.space_data)):
                    return obj.original
            return None
    return None


class CircuitSensorPointer(bpy.types.Operator):
    bl_idname = 'bbe.circuit_sensor_pointer'
    bl_label = 'Circuit proximity sensor'
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        from . import circuit_test as sim
        study = sim.current(context)
        if not study or not study.sensors:
            return {'CANCELLED'}
        self.token = study.pointer_token
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        from . import circuit_test as sim
        study = sim._session
        if not study or study.pointer_token is not self.token:
            return {'FINISHED'}
        if event.type == 'WINDOW_DEACTIVATE' or study.scene != context.scene:
            if study.pointer and study.pointer[0] != context.window:
                return {'PASS_THROUGH'}
            study.pointer = None
            study.set_hover(None)
        elif event.type == 'MOUSEMOVE':
            study.pointer = context.window, event.mouse_x, event.mouse_y
            study.set_hover(sensor_under_pointer(context, study, event.mouse_x, event.mouse_y))
        return {'PASS_THROUGH'}

