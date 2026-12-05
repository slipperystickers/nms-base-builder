"""Viewport-only feedback for BBE electrical tests. Draws leave scene data untouched."""
import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from . import circuit_test as sim, curve_widgets as widgets
from .door_circuit import DOORS


def visible(obj, ctx):
    return obj.visible_get(view_layer=ctx.view_layer, viewport=ctx.space_data)


def lamp_batch(mesh, shader):
    mesh.calc_loop_triangles()
    faces = {i for i, mat in enumerate(mesh.materials) if mat and
             any(token in mat.name.lower() for token in ('redlight_mat', 'lightoff', 'lightbulb'))}
    indices = [tuple(t.vertices) for t in mesh.loop_triangles if not faces or t.material_index in faces]
    if indices:
        return batch_for_shader(shader, 'TRIS', {'pos': [v.co for v in mesh.vertices]}, indices=indices)


def lamps():
    ctx = bpy.context
    study = sim.current(ctx)
    if not study or not ctx.region_data:
        return
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    depth, mask = gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    try:
        gpu.state.depth_test_set('LESS_EQUAL')
        gpu.state.depth_mask_set(False)
        for obj, pid in study.ids.items():
            color = sim.lamp_colors().get(pid)
            if not color or obj.type != 'MESH' or not visible(obj, ctx):
                continue
            mesh = obj.data
            if mesh not in study.batches:
                study.batches[mesh] = lamp_batch(mesh, shader)
            batch = study.batches[mesh]
            if batch:
                with gpu.matrix.push_pop():
                    # Lift the surface slightly toward the viewer to avoid coplanar flicker.
                    eye = ctx.region_data.view_rotation @ Vector((0, 0, 1))
                    gpu.matrix.multiply_matrix(Matrix.Translation(eye * .003) @ obj.matrix_world)
                    shader.bind()
                    shader.uniform_float('color', (*color, 1) if study.powered(obj) else (.045, .05, .055, 1))
                    batch.draw(shader)
        study.switch_preview.draw(ctx, study, shader)
        # Wire centres lie inside their proxy tubes. Draw the test trace over them.
        gpu.state.depth_test_set('NONE')
        lines = [[], []]
        # Light floors have rear sockets. Keep the bright wiring diagram on the
        # service side so users can read a panel from the front while it runs.
        eye_axis = ctx.region_data.view_rotation @ Vector((0, 0, 1))
        eye_pos = ctx.region_data.view_matrix.inverted().translation if ctx.region_data.is_perspective else None
        front_panels = set()
        for obj, pid in study.ids.items():
            if pid == 'L_FLOOR_Q':
                pose = obj.matrix_world
                toward_eye = eye_pos - pose.translation if eye_pos is not None else eye_axis
                if pose.to_3x3().col[1].dot(toward_eye) > 0:
                    front_panels.add(obj)
        for wire, ends in study.controls.items():
            if wire != ctx.active_object and any(obj in front_panels for obj, _ in study.wires[wire]):
                continue
            if visible(wire, ctx):
                lines[study.powered(wire)].extend(end.matrix_world.translation for end in ends)
        line_shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        for points, color in zip(lines, ((.19,.2,.24,1), (.15,.95,1,1))):
            if points:
                batch = batch_for_shader(line_shader, 'LINES', {'pos': points})
                line_shader.bind()
                line_shader.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
                line_shader.uniform_float('lineWidth', 3.0)
                line_shader.uniform_float('color', color)
                batch.draw(line_shader)
    except ReferenceError:
        # Removed objects are cleaned up by the next clock tick.
        return
    finally:
        gpu.state.depth_mask_set(mask)
        gpu.state.depth_test_set(depth)


def indicators():
    ctx = bpy.context
    study = sim.current(ctx)
    if not study or not ctx.region_data:
        return
    scale = ctx.preferences.system.ui_scale
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    with widgets.canvas(ctx):
        try:
            for obj, pid in study.ids.items():
                is_lamp = pid in sim.lamp_colors()
                if not (is_lamp or pid in DOORS or pid == sim.BEAT or obj == ctx.active_object) or not visible(obj, ctx):
                    continue
                center = sum((Vector(p) for p in obj.bound_box), Vector()) / 8
                pos = location_3d_to_region_2d(ctx.region, ctx.region_data, obj.matrix_world @ center)
                if pos is None:
                    continue
                x, y = pos
                on = study.powered(obj)
                if is_lamp:
                    color = sim.lamp_colors()[pid]
                    if on:
                        widgets.disc(shader, x, y, 8*scale, (*color, .28))
                    widgets.disc(shader, x, y, 3.5*scale, (*color, 1) if on else (.13,.14,.16,1))
                    if obj != ctx.active_object or not obj.select_get():
                        continue
                if pid in DOORS:
                    motion = study.doors.motions.get(obj)
                    if motion and abs(motion.position-motion.target) > .00001:
                        label = 'Closing' if on else 'Opening'
                    else:
                        label = 'Closed' if on else 'Open'
                elif pid == sim.PROX:
                    label = 'Detected' if study.visual_state(obj) else 'Hover to trigger'
                elif pid in sim.GATES:
                    control = study.nets[study.pins[obj][sim.CTRL]] in study.high
                    label = f"Control {'on' if control else 'off'} | Output {'on' if on else 'off'}"
                elif pid in sim.INPUTS:
                    label = 'Output on' if on else 'Output off'
                else:
                    label = 'Powered' if on else 'No power'
                width = (12 + 7 * len(label))*scale
                widgets.rounded(shader, x-width/2, y+10*scale, width, 20*scale, 4*scale, (.06,.08,.11,.95))
                widgets.text(label, x, y+15*scale, 11*scale, (.76,.98,.88,1), 'CENTER')
        except ReferenceError:
            return

