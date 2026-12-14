"""Fit the visible faces of an existing 2D shape to a round Shape Studio shell."""

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import shape_deform, shapes

KEY = 'bbe_shape_match'
ROUND = {'SPHERE', 'OBLATE', 'PROLATE', 'ELLIPSOID'}


def controller(obj):
    while obj is not None and not obj.get(shapes.ROOT):
        obj = obj.parent
    return obj


def check_target(target):
    from . import shape_sculpt, shape_surface
    if not target or not target.get(shapes.ROOT) or target.bbe_shape.dimension != 'D3' or target.bbe_shape.shell not in ROUND:
        raise ValueError('Click a Shape Studio sphere, spheroid or ellipsoid.')
    if (shape_deform.is_deformed(target.bbe_shape) or target.get(shape_sculpt.KEY)
            or target.get(shape_surface.KEY) or target.get(shape_surface.DRAFT)):
        raise ValueError('Choose a round shell without sculpt or deform edits.')


def outer_radius(context, target, to_unit):
    """Measure the envelope in unit-sphere coordinates. Flat shell tiles are
    chords, so even a perfect layout can have corners above the nominal skin.
    Never include other artwork parented to the same controller.
    """
    graph = context.evaluated_depsgraph_get()
    vertices = {}
    high = 0.
    for obj in target.children_recursive:
        if obj.type != 'MESH' or not (shapes.INDEX in obj or obj.get(shapes.HELPER)):
            continue
        if controller(obj) != target or not obj.users_collection:
            continue
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.data
        if not len(mesh.vertices):
            continue
        key = mesh.as_pointer()
        if key not in vertices:
            xyz = np.empty(len(mesh.vertices)*3, dtype=np.float32)
            mesh.vertices.foreach_get('co', xyz)
            vertices[key] = xyz.reshape(-1, 3)
        m = np.asarray(to_unit @ evaluated.matrix_world)
        points = vertices[key] @ m[:3, :3].T + m[:3, 3]
        high = max(high, np.einsum('ij,ij->i', points, points).max())
    radius = float(high)**.5
    if not .75 < radius < 1.3:
        raise ValueError('These pieces no longer follow the round shell. Pick an intact shell.')
    # Small relative clearance for depth precision, independent of scene units.
    return max(1., radius) + .0004


def curvature_at_scale(match, settings):
    # Scale the artwork without changing the radius of the surface in world space.
    return np.asarray(match['curvature']) * abs(settings.parent_size / match['scale'])


def flat_placement(root):
    match = root[KEY]
    restore = shapes.decode(match['restore'])
    restore.translation *= match['scale'] / root.bbe_shape.parent_size
    return root.matrix_world @ restore


def measure(context, root, target):
    """Reusable shell envelope for one modal pick session."""
    check_target(target)
    if target in root.children_recursive:
        raise ValueError('Choose a separate shell outside the selected shape.')
    dims = shape_deform.dimensions(target.bbe_shape)
    to_unit = Matrix.Diagonal(Vector([2/d for d in dims] + [1.])) @ target.matrix_world.inverted()
    return to_unit, outer_radius(context, target, to_unit)


def placement(context, root, target, *, surface=None, ray=None):
    """Align to the artwork's centre line, or aim at the mouse ray with Ctrl.
    Rotate onto the tangent with the shortest turn to preserve authored roll.
    """
    world = root.matrix_world.copy()
    basis = np.asarray(world)[:3, :3]
    gram = basis.T @ basis
    if gram[0, 0] < 1e-12 or not np.allclose(gram/gram[0, 0], np.eye(3), atol=1e-4):
        raise ValueError('Use uniform overall scale on the 2D shape. Set width and height in Dimensions.')
    to_unit, radius = surface or measure(context, root, target)
    transform = to_unit @ world
    p, v = transform.translation, transform.col[2].xyz
    side = 1 if p.dot(v) >= 0 else -1
    if ray is not None:
        # Start on the hit tile to avoid precision loss from distant ortho
        # origins. Intersect the smooth skin on this same screen-space ray.
        point, direction = ray
        p, v = to_unit @ point, to_unit.to_3x3() @ direction
    t = -p.dot(v) / v.length_squared
    remaining = radius**2 - (p + t*v).length_squared
    if remaining <= 0:
        raise ValueError('Aim the 2D shape at the surface or hold Ctrl to position it.')
    t += (side if ray is None else -1) * (remaining / v.length_squared)**.5
    hit = p + t*v
    a = transform.to_3x3()
    normal = a.transposed() @ hit
    if ray is None and abs(normal.z) < .05*normal.length:
        raise ValueError('Turn the 2D shape toward the shell or hold Ctrl to position it.')
    turn = Vector((0, 0, side)).rotation_difference(normal).to_matrix()
    placed = world @ turn.to_4x4()
    placed.translation = world @ Vector((0, 0, t)) if ray is None else to_unit.inverted() @ hit
    # Save the local implicit surface 2z + x^T H x = 0 at contact. It travels
    # with the artwork and needs neither live references nor target geometry.
    linear = a @ turn
    h = (linear.transposed() @ linear) * (1. / (linear.transposed() @ hit).z)
    restore = placed.inverted() @ (flat_placement(root) if KEY in root else world)
    return placed, {'curvature': shapes.encode(h), 'restore': shapes.encode(restore),
                    'scale': root.bbe_shape.parent_size}


def transport(points, curvature, *, validate=False):
    """Follow surface arcs for the original 2D distances, without projecting
    each tile independently onto a different flat panel of the target.
    """
    h = np.asarray(curvature, dtype=float).reshape(3, 3)
    tangent = points.copy()
    tangent[:, 2] = 0.
    z = np.array([0., 0., 1.])
    k = h[0, 0]
    too_large = 'The 2D shape extends around the back of the shell. Reduce its size first.'
    if abs(k) < 1e-12:
        return points, np.broadcast_to(z, points.shape)
    if np.allclose(h, np.eye(3)*k, atol=abs(k)*1e-5):
        # Exact spherical exponential map, including the point at the origin.
        angle = np.linalg.norm(tangent, axis=1) * k
        if validate and np.any(np.abs(angle) >= np.pi/2):
            raise ValueError(too_large)
        pos = tangent * np.sinc(angle[:, None]/np.pi)
        pos[:, 2] = -2*np.sin(angle/2)**2/k
    else:
        # On an ellipsoid a geodesic accelerates only along its normal.
        # Differentiate the implicit surface twice to keep unit arc speed.
        def acceleration(x, v):
            g = x @ h + z
            return -g * (np.sum((v @ h)*v, axis=1) / np.sum(g*g, axis=1))[:, None]

        pos = np.zeros_like(tangent)
        v = tangent
        dt = 1./12
        for _ in range(12):
            a1 = acceleration(pos, v)
            v2 = v + a1*(dt/2)
            a2 = acceleration(pos + v*(dt/2), v2)
            v3 = v + a2*(dt/2)
            a3 = acceleration(pos + v2*(dt/2), v3)
            v4 = v + a3*dt
            a4 = acceleration(pos + v3*dt, v4)
            pos += (v + 2*v2 + 2*v3 + v4)*(dt/6)
            v = v + (a1 + 2*a2 + 2*a3 + a4)*(dt/6)
            if validate and np.any(pos @ h[:, 2] <= -1):
                raise ValueError(too_large)
    normal = pos @ h + z
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    return pos + points[:, 2:3]*normal, normal


def wrap_frames(frames, curvature, thickness):
    """Rotate each complete face frame, before applying native pivot offsets.
    The small relief between overlapping tiles is carried along the normal.
    """
    points = frames[:, :3, 3].copy()
    if curvature[8] < 0:
        # The viewer sees the back. Seat that side without mirroring the design.
        points[:, 2] += thickness*np.linalg.norm(frames[:, :3, 2], axis=1)
    pos, normal = transport(points, curvature, validate=True)
    # Shortest rotation from +Z to the transported normal (Rodrigues).
    # Stay on the facing hemisphere to prevent an oversized layout folding over.
    if not np.isfinite(pos).all() or not np.isfinite(normal).all() or np.any(normal[:, 2] <= .01):
        raise ValueError('The 2D shape extends around the back of the shell. Reduce its size first.')
    rotation = np.empty_like(frames[:, :3, :3])
    xy = normal[:, :2]
    rotation[:, :2, :2] = np.eye(2) - xy[:, :, None]*xy[:, None, :]/(1+normal[:, 2:, None])
    rotation[:, 2, :2] = -xy
    rotation[:, :, 2] = normal
    frames[:, :3, :3] = rotation @ frames[:, :3, :3]
    frames[:, :3, 3] = pos


def apply(context, root, target=None, *, plan=None):
    """Match or flatten in place. Preflight every piece before changing any."""
    from .shape_studio import Gesture
    if root is None or root.bbe_shape.dimension != 'D2':
        raise ValueError('Select a 2D Shape Studio shape or one of its pieces first.')
    if abs(root.bbe_shape.parent_size) < 1e-6:
        raise ValueError('Increase the 2D shape scale first.')
    if not shapes.shape_parts(root):
        raise ValueError('This 2D shape has no pieces to wrap.')
    if target is None:
        if KEY not in root:
            raise ValueError('This shape is already flat.')
        world = flat_placement(root)
        match = None
    else:
        world, match = plan or placement(context, root, target)
    edit = Gesture(root, 'size')
    if edit.surface.slots != [p[shapes.INDEX] for p in edit.pieces]:
        raise ValueError('The piece layout changed. Refit the 2D shape first.')
    edit.surface.match = match
    frames = edit.surface.matrices(root.bbe_shape)
    display = frames if edit.deltas is None else frames @ edit.deltas
    old_world = root.matrix_world.copy()
    old_frames = [list(p[shapes.FRAME]) for p in edit.pieces]
    try:
        root.matrix_world = world
        for obj, frame, matrix in zip(edit.pieces, frames, display.tolist()):
            obj.matrix_basis = Matrix(matrix)
            obj[shapes.FRAME] = frame.ravel().tolist()
        context.view_layer.update()
        if not np.allclose(root.matrix_world, world, atol=1e-4):
            raise ValueError('Release the shape from its parent or constraints before wrapping.')
        if match is None:
            del root[KEY]
        else:
            root[KEY] = match
    except Exception:
        root.matrix_world = old_world
        for obj, frame, matrix in zip(edit.pieces, old_frames, edit.before):
            obj.matrix_basis = matrix
            obj[shapes.FRAME] = frame
        context.view_layer.update()
        raise
    shapes.choose(context, [root])


class BBE_OT_match_curve(bpy.types.Operator):
    bl_idname = 'bbe.match_curve'
    bl_label = 'Match Curve'
    bl_description = 'Preview on a sphere, spheroid or ellipsoid. Click to wrap or hold Ctrl to aim at the pointer'
    bl_options = {'UNDO', 'BLOCKING'}
    flatten: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props):
        if props.flatten:
            return 'Remove the matched curve and return to the original flat placement'
        return cls.bl_description

    def execute(self, context):
        return self.invoke(context, None)

    def invoke(self, context, event):
        self.owner = shapes.selected_root(context)
        if context.mode != 'OBJECT' or not self.owner or self.owner.bbe_shape.dimension != 'D2':
            self.report({'WARNING'}, 'Select a 2D shape or one of its pieces first.')
            return {'CANCELLED'}
        if self.flatten:
            return self.finish_match(context, None)
        if not context.area or context.area.type != 'VIEW_3D':
            return {'CANCELLED'}
        self.window, self.area = context.window, context.area
        self.key = self.window.as_pointer()
        if self.key in shapes._viewport_pickers:
            return {'CANCELLED'}
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        from .shape_match_preview import Preview
        try:
            self.preview = Preview(self.owner)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.pointer = shapes.PickPointer(self.window)
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_pointer, (), 'WINDOW', 'POST_PIXEL')
        self.world_handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_preview, (), 'WINDOW', 'POST_VIEW')
        self.timer = context.window_manager.event_timer_add(.05, window=self.window)
        shapes._viewport_pickers[self.key] = self
        self.area.header_text_set('Match Curve   ·   Click to wrap   ·   Hold Ctrl to aim   ·   Esc cancels')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def draw_preview(self):
        context = bpy.context
        if context.window == self.window and context.area == self.area and context.region == self.region:
            self.preview.draw(context)

    def draw_pointer(self):
        import textwrap
        from . import curve_widgets as ui
        context = bpy.context
        if (context.window != self.window or context.area != self.area or context.region != self.region
                or self.pointer.position is None):
            return
        self.pointer.draw(context)
        scale = context.preferences.system.ui_scale
        lines = textwrap.wrap(self.preview.hint, width=39)
        w, h = 247*scale, (33+14*len(lines))*scale
        x, y = self.preview.caption(context, self.pointer.position, w, h)
        ui.update_theme(context)
        with ui.canvas(context):
            ui.rounded(None, x, y, w, h, 9*scale, ui.INK)
            ui.text(self.preview.label, x+11*scale, y+h-20*scale, 13*scale, ui.CYAN)
            for i, line in enumerate(lines):
                ui.text(line, x+11*scale, y+h-(38+14*i)*scale, 11*scale, ui.MUTED)

    def cancel(self, context):
        if shapes._viewport_pickers.pop(self.key, None) is not self:
            return
        bpy.types.SpaceView3D.draw_handler_remove(self.handler, 'WINDOW')
        bpy.types.SpaceView3D.draw_handler_remove(self.world_handler, 'WINDOW')
        context.window_manager.event_timer_remove(self.timer)
        self.pointer.close()
        self.preview = None
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def finish_match(self, context, target, plan=None):
        try:
            apply(context, self.owner, target, plan=plan)
        except (ValueError, RuntimeError, ReferenceError, KeyError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}

    def modal(self, context, event):
        if shapes._viewport_pickers.get(self.key) is not self:
            return {'CANCELLED'}
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.cancel(context)
            return {'CANCELLED'}
        click = event.type == 'LEFTMOUSE' and event.value == 'PRESS'
        navigation = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}
        if event.type == 'TIMER':
            if (self.pointer.position is None or
                    self.preview.view == self.area.spaces.active.region_3d.perspective_matrix):
                return {'PASS_THROUGH'}
        elif event.type in {'MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL'} or click:
            self.pointer.move(self.area, self.region, event)
        else:
            return {'PASS_THROUGH'} if event.type in navigation else {'RUNNING_MODAL'}
        try:
            with context.temp_override(area=self.area, region=self.region):
                self.preview.update(context, self.pointer.position, event.ctrl)
            self.area.tag_redraw()
        except (ReferenceError, RuntimeError, ValueError) as exc:
            self.cancel(context)
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if click and self.preview.plan is not None:
            target, plan = self.preview.target, self.preview.plan
            self.cancel(context)
            return self.finish_match(context, target, plan)
        return {'PASS_THROUGH'} if event.type in {'MOUSEMOVE', 'TIMER'} else {'RUNNING_MODAL'}
