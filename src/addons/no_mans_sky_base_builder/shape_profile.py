"""Four independent corner arcs for a filled or outlined 2D ellipse."""
import json

import bpy
import gpu
import numpy as np
from bpy.props import FloatProperty, IntProperty, StringProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from . import curve_widgets as ui, shape_deform, shape_layers, shape_layout, shape_match, shapes


def ellipse_layers(root):
    if root.bbe_shape.dimension != 'D2':
        return []
    layers = shape_layers.specs(root)
    if not layers:
        return [0] if root.bbe_shape.outline == 'ELLIPSE' else []
    return [i for i, layer in enumerate(layers) if layer['outline'] == 'ELLIPSE']


def current_layer(root):
    choices = ellipse_layers(root)
    idx = root.bbe_shape.profile_layer
    return idx if idx in choices else choices[0]


def current_layout(root):
    i = current_layer(root)
    return next(pair for j,pair in enumerate(shape_layers.layouts(root)) if j == i)


def mode_for(root):
    """Resolve old shapes from their saved profile, before any drag preview."""
    layout, _ = current_layout(root)
    if layout.profile_mode == 'AUTO':
        return 'CAPSULE' if any(layout.profile) else 'ELLIPSE'
    return layout.profile_mode


def current_values(root):
    i = current_layer(root)
    if not i:
        return tuple(root.bbe_shape.profile)
    return tuple(shape_layers.specs(root)[i]['profile'])


def active(context):
    from .shape_studio import valid_root
    root = valid_root(context)
    if root is not None and ellipse_layers(root):
        return root
    return None


def linked(s, corner):
    """Indices run counterclockwise from local +X,+Y. Flip X and Y independently."""
    corners = [corner]
    if s.profile_mirror_x:
        corners.append(corner ^ 1)
    if s.profile_mirror_y:
        corners += [i ^ 3 for i in corners]
    return corners


def change_corner(s, original, amount):
    profile = list(original)
    for i in linked(s, s.profile_corner):
        profile[i] = max(0., min(1., amount))
    return tuple(profile)


def refit(context, root, values, mode=None):
    s = root.bbe_shape
    before = current_values(root)
    old_mode = current_layout(root)[0].profile_mode
    if before == values and mode in (None, old_mode):
        return
    # Lock the resolved mode when editing an old shape. In particular, a
    # previously untouched ellipse must stay curved on the first corner edit.
    mode = mode or mode_for(root)
    layer = current_layer(root)
    if layer:
        old_data = root[shape_layers.KEY]
        layers = json.loads(old_data)
        layers[layer]['profile'] = list(values)
        layers[layer]['profile_mode'] = mode
        root[shape_layers.KEY] = json.dumps(layers, separators=(',', ':'), allow_nan=False)
    else:
        s.profile = values
        s.profile_mode = mode
    try:
        shapes.build(context, owner=root, reflow=True)
    except Exception:
        if layer:
            root[shape_layers.KEY] = old_data
        else:
            s.profile = before
            s.profile_mode = old_mode
        raise


# Keep drag previews out of the saved shape until the user releases the mouse.
_preview = {}


def values_for(root):
    return _preview.get(root.session_uid, current_values(root))


def controls(row, root):
    s = root.bbe_shape
    values = values_for(root)
    mode = mode_for(root)

    def button(label, option):
        return (label, 'bbe.shape_profile', {'action': option},
                'PRIMARY' if mode == option else 'BUTTON')

    row([button('Ellipse', 'ELLIPSE'), button('Capsule', 'CAPSULE')])
    switches = row([('Mirror '+axis, 'bbe.shape_profile', {'action': axis}, 'SWITCH') for axis in 'XY'])
    for switch, enabled in zip(switches, (s.profile_mirror_x, s.profile_mirror_y)):
        switch.enabled = enabled
        switch.value = 'On' if enabled else 'Off'
    group = sorted(linked(s, s.profile_corner))
    label = ('All corners' if len(group) == 4 else 'Corner ' + 'ABCD'[group[0]] if len(group) == 1
             else 'Corners ' + ' + '.join('ABCD'[i] for i in group))
    slider = row([(label, 'bbe.shape_profile_drag', {'corner': -1}, 'SLIDER')], 40)[0]
    slider.fraction = values[s.profile_corner]
    slider.value = f'{slider.fraction*100:.1f}%'
    choices = ellipse_layers(root)
    if len(choices) > 1:
        i = choices.index(current_layer(root))
        label = f'Ellipse {i+1} of {len(choices)}'
        if i == 0: label += ' · Back'
        if i == len(choices)-1: label += ' · Front'
        row([('‹', 'bbe.shape_profile', {'action':'PREV'}, 'BUTTON'),
             (label, 'bbe.shape_profile', {'action':'NEXT'}, 'PRIMARY'),
             ('›', 'bbe.shape_profile', {'action':'NEXT'}, 'BUTTON')], widths=(40,200,40))


class BBE_OT_shape_profile(bpy.types.Operator):
    bl_idname = 'bbe.shape_profile'
    bl_label = 'Edit Ellipse Outline'
    bl_options = {'UNDO'}
    action: StringProperty()

    @classmethod
    def description(cls, context, props):
        return {'PREV': 'Edit the previous ellipse in the stack',
                'NEXT': 'Edit the next ellipse in the stack',
                'ELLIPSE': 'Reset to an ellipse. Adjust corners while keeping the sides curved and widest at the middle',
                'CAPSULE': 'Reset to straight sides and semicircular ends. Adjust corners to change the end radius',
                'X': 'Link corners on opposite sides along the local X direction',
                'Y': 'Link corners on opposite sides along the local Y direction'}.get(props.action, cls.bl_label)

    def execute(self, context):
        root = active(context)
        if root is None:
            return {'CANCELLED'}
        s = root.bbe_shape
        if self.action in {'NEXT','PREV'}:
            choices = ellipse_layers(root)
            if len(choices) < 2:
                return {'CANCELLED'}
            layer = current_layer(root)
            layers = shape_layers.specs(root)
            layers[layer]['mirror'] = [s.profile_mirror_x, s.profile_mirror_y]
            root[shape_layers.KEY] = json.dumps(layers, separators=(',', ':'), allow_nan=False)
            i = choices.index(layer)
            s.profile_layer = choices[(i+(1 if self.action=='NEXT' else -1)) % len(choices)]
            s.profile_mirror_x, s.profile_mirror_y = layers[s.profile_layer]['mirror']
            context.area.tag_redraw()
            return {'FINISHED'}
        flags = s.profile_mirror_x, s.profile_mirror_y
        mode = None
        if self.action in {'X', 'Y'}:
            attr = 'profile_mirror_' + self.action.lower()
            setattr(s, attr, not getattr(s, attr))
            values = list(current_values(root))
            if getattr(s, attr):
                # The active side is authoritative when reconnecting a pair.
                flip, across = (1, 3) if self.action == 'X' else (3, 1)
                for i in (s.profile_corner, s.profile_corner ^ across):
                    values[i ^ flip] = values[i]
            values = tuple(values)
        elif self.action in {'ELLIPSE', 'CAPSULE'}:
            mode = self.action
            values = (.5 if self.action == 'CAPSULE' else 0.,)*4
        else:
            return {'CANCELLED'}
        try:
            refit(context, root, values, mode)
        except (ValueError, RuntimeError) as exc:
            s.profile_mirror_x, s.profile_mirror_y = flags
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        context.area.tag_redraw()
        return {'FINISHED'}


def project(context, root, points):
    s = root.bbe_shape
    if current_layer(root):
        _, matrix = current_layout(root)
        points = [matrix @ p for p in points]
    coords = np.asarray(points, dtype=float)
    if shape_deform.is_deformed(s):
        coords = shape_deform.map_points(coords, s)
    if shape_match.KEY in root:
        coords, _ = shape_match.transport(coords, shape_match.curvature_at_scale(root[shape_match.KEY], s))
    world = root.matrix_world
    return [location_3d_to_region_2d(context.region, context.region_data, world @ Vector(p)) for p in coords]


class BBE_OT_shape_profile_drag(bpy.types.Operator):
    bl_idname = 'bbe.shape_profile_drag'
    bl_label = 'Corner Shape'
    bl_description = 'Drag to adjust the selected corners. Hold Shift for fine control'
    bl_options = {'UNDO', 'BLOCKING'}
    corner: IntProperty(default=-1, min=-1, max=3, options={'HIDDEN','SKIP_SAVE'})
    amount: FloatProperty(name='Corner shape', min=0, max=100, subtype='PERCENTAGE', precision=1)

    @classmethod
    def description(cls, context, props):
        root = active(context)
        if root is None:
            return cls.bl_description
        return ('Drag to round the ends while keeping the sides curved. The midpoint dots stay fixed'
                if mode_for(root) == 'ELLIPSE' else
                'Drag to adjust the corner radius. 50% gives semicircular ends and straight sides')

    def draw(self, context):
        self.layout.prop(self, 'amount')

    def invoke(self, context, event):
        from . import curve_tools, shape_studio
        root = active(context)
        if root is None:
            return {'CANCELLED'}
        self.owner = root
        self.uid = root.session_uid
        s = root.bbe_shape
        self.previous = s.profile_corner
        self.before = current_values(root)
        p = curve_tools.press_position(context, event)
        self.press = Vector((p.mouse_region_x, p.mouse_region_y))
        x,y,w,h,scale = shape_studio.rect(context, root)
        self.exact = self.corner == -1 and self.press.x >= x+w-76*scale and self.press.y > y+h-129*scale
        if self.exact:
            self.amount = self.before[s.profile_corner]*100
            return context.window_manager.invoke_props_dialog(self, width=230)
        if self.corner < 0:
            self.left = x+16*scale
            self.width = w-32*scale
            self.track = self.press.y <= y+h-127*scale
        else:
            s.profile_corner = self.corner
            layout, _ = current_layout(root)
            mode = mode_for(root)
            anchors = [shape_layout.profile_corner(layout.width, layout.depth, self.corner, a, mode=mode)
                       for a in (0., .5, 1.)]
            low, middle, high = project(context, root, anchors)
            self.direction = Vector((1.,0.))
            self.first = self.second = 50*scale
            if None not in (low, middle, high) and (high-low).length > 1.:
                self.direction = (high-low).normalized()
                self.first = max(12*scale, (middle-low).dot(self.direction))
                self.second = max(12*scale, (high-middle).dot(self.direction))
        context.area.tag_redraw()
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            return self.modal(context, event)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        root = active(context)
        if root is None:
            return {'CANCELLED'}
        s = root.bbe_shape
        try:
            refit(context, root, change_corner(s, current_values(root), self.amount/100))
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        context.area.tag_redraw()
        return {'FINISHED'}

    def cancel(self, context):
        if hasattr(self, 'uid'):
            _preview.pop(self.uid, None)
            try:
                self.owner.bbe_shape.profile_corner = self.previous
            except ReferenceError:
                pass
        if context.area:
            context.area.tag_redraw()

    def modal(self, context, event):
        if event.type in {'ESC','RIGHTMOUSE','WINDOW_DEACTIVATE'} or active(context) != self.owner:
            self.cancel(context)
            return {'CANCELLED'}
        release = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
        if event.type not in {'MOUSEMOVE','INBETWEEN_MOUSEMOVE'} and not release:
            return {'RUNNING_MODAL'}
        s = self.owner.bbe_shape
        mouse = Vector((event.mouse_region_x, event.mouse_region_y))
        if self.corner < 0:
            if self.track and not event.shift:
                amount = (mouse.x - self.left) / self.width
            else:
                delta = (mouse.x-self.press.x) / self.width
                amount = self.before[s.profile_corner] + delta*(.1 if event.shift else 1.)
        else:
            if (mouse-self.press).length < 2:
                _preview.pop(self.uid, None)
                context.area.tag_redraw()
                return {'FINISHED'} if release else {'RUNNING_MODAL'}
            start = self.before[self.corner]-.5
            offset = 2*start*(self.first if start < 0 else self.second)
            offset += (mouse-self.press).dot(self.direction) * (.1 if event.shift else 1.)
            amount = .5 + .5*offset/(self.first if offset < 0 else self.second)
        context.area.tag_redraw()
        if release:
            _preview.pop(self.uid, None)
            self.amount = 100*max(0., min(1., amount))
            return self.execute(context)
        _preview[self.uid] = change_corner(s, self.before, amount)
        return {'RUNNING_MODAL'}


class BBE_GT_profile_outline(bpy.types.Gizmo):
    bl_idname = 'BBE_GT_profile_outline'
    __slots__ = ('points', 'anchors', 'shader', 'scale')

    def setup(self):
        self.points = []
        self.anchors = []
        self.scale = 1.
        self.shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')

    def draw(self, context):
        if not self.points:
            return
        with ui.canvas(context):
            self.shader.bind()
            self.shader.uniform_float('viewportSize', (context.region.width,context.region.height))
            batch = batch_for_shader(self.shader, 'LINES', {'pos': self.points})
            for color, width in ((ui.INK, 4.), ((.35,.92,1.,1.), 2.)):
                self.shader.uniform_float('color', color)
                self.shader.uniform_float('lineWidth', width*self.scale)
                batch.draw(self.shader)
            for p in self.anchors:
                ui.disc(self.shader, p.x, p.y, 4*self.scale, ui.INK)
                ui.disc(self.shader, p.x, p.y, 2.5*self.scale, ui.TEXT)

    def draw_select(self, context, select_id):
        pass

    def test_select(self, context, location):
        return -1


class BBE_GGT_shape_profile(bpy.types.GizmoGroup):
    bl_idname = 'BBE_GGT_shape_profile'
    bl_label = 'Shape Studio · Ellipse Outline'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        root = active(context)
        return root is not None and root.bbe_shape.studio_tab == 'PROFILE'

    def setup(self, context):
        self.outline = self.gizmos.new('BBE_GT_profile_outline')
        self.outline.hide_select = True
        self.grips = []
        for i in range(4):
            grip = self.gizmos.new('BBE_GT_shape_grip')
            op = grip.target_set_operator('bbe.shape_profile_drag')
            op.corner = i
            self.grips.append(grip)

    def draw_prepare(self, context):
        from .shape_studio import rect
        root = active(context)
        if root is None:
            return
        s = root.bbe_shape
        x,y,w,h,scale = rect(context,root)
        values = values_for(root)
        layout, _ = current_layout(root)
        mode = mode_for(root)
        arc = shape_layout.ring('ELLIPSE', 100, layout.width, layout.depth, values, mode)
        anchors = arc[::len(arc)//4] if mode == 'ELLIPSE' else []
        grips = [shape_layout.profile_corner(layout.width, layout.depth, i, v, mode=mode)
                 for i,v in enumerate(values)]
        if shape_deform.is_deformed(s) or shape_match.KEY in root:
            # A single long straight side can become an arc after wrapping.
            smooth = []
            for a,b in zip(arc,arc[1:]+arc[:1]):
                n = max(1, round((b-a).length*48/max(layout.width,layout.depth)))
                smooth.extend(a.lerp(b, k/n) for k in range(n))
            arc = smooth
        screen = project(context, root, grips + anchors + arc)
        def visible(p):
            return p is not None and not (x <= p.x <= x+w and y <= p.y <= y+h)
        start = len(grips) + len(anchors)
        line = screen[start:]
        self.outline.anchors = [p for p in screen[len(grips):start] if visible(p)]
        self.outline.scale = scale
        self.outline.points = [(p.x,p.y,0.) for a,b in zip(line, line[1:]+line[:1])
                               if visible(a) and visible(b) for p in (a,b)]
        for i, grip in enumerate(self.grips):
            p = screen[i]
            hidden = not visible(p)
            if grip.hide != hidden:
                grip.hide = hidden
            if not grip.hide:
                grip.label = ('> ' if i == s.profile_corner else '') + 'ABCD'[i]
                grip.scale = scale
                grip.matrix_basis = Matrix.Translation((p.x,p.y,0.))


CLASSES = (BBE_OT_shape_profile, BBE_OT_shape_profile_drag, BBE_GT_profile_outline, BBE_GGT_shape_profile)
