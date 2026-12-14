"""Interactive surface picking and Shape Studio controls for assembled parts."""
from dataclasses import dataclass
import textwrap

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy_extras import view3d_utils as view
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from . import curve_tools, curve_widgets as ui, i18n, shape_grid, shape_grid_ui, shape_grid_refine
from . import shape_bend_handles as handles, shape_bend_recovery, shape_bend_view, wasd_navigation

# Per viewport, ephemeral controls only. The backend stores the rig in the blend.
_editors = {}
_anchors = {}
_pickers = {}


@dataclass
class Editor:
    uid: int
    row: int = 2
    side: int = -1
    closed: bool = False
    plan: object = None
    notice: str = ''


def picking(area):
    return bool(area and area.as_pointer() in _pickers)


def editor(context, rig):
    key = context.area.as_pointer()
    item = _editors.get(key)
    if item is None or item.uid != rig.session_uid:
        item = _editors[key] = Editor(rig.session_uid)
    return item


def position(context, event):
    return Vector((event.mouse_x - context.region.x, event.mouse_y - context.region.y))


def over_view_controls(context, event):
    # The viewport modal runs before Blender's navigation gizmos. Their anchor
    # moves when the sidebar opens or either header changes position.
    space = context.space_data
    prefs = context.preferences.view
    if not (space.show_gizmo and space.show_gizmo_navigate and prefs.show_gizmo):
        return False
    region = context.region
    right, top = region.x+region.width, region.y+region.height
    for bar in context.area.regions:
        if bar.type=='UI' and bar.width>1:
            right = min(right,bar.x)
        if bar.type in {'HEADER','TOOL_HEADER'} and bar.y>region.y+region.height/2:
            top = min(top,bar.y)
    scale = context.preferences.system.ui_scale
    x,y = (right-event.mouse_x)/scale,(top-event.mouse_y)/scale
    size = prefs.gizmo_size_navigate_v3d
    center = 10 + size/2
    if (x-center)**2 + (y-center)**2 <= (size/2)**2:
        return True
    # Zoom, pan, camera and projection buttons underneath the orbit gizmo.
    return any((x-23)**2 + (y-size-30*i)**2 <= 14**2 for i in range(1,5))


def panel(context, height):
    region = context.region
    toolbar = next((r for r in context.area.regions if r.type == 'TOOLS' and r.width > 1), None)
    margin = max(8, toolbar.x + toolbar.width - region.x + 6 if toolbar else 8)
    scale = max(.25, min(context.preferences.system.ui_scale, (region.width-margin-8)/308,
                         (region.height-12)/height))
    w, h = 308*scale, height*scale
    x, top = _anchors.get(context.area.as_pointer(), (margin+10*scale, region.height-55*scale))
    return max(margin, min(x, region.width-w-3)), max(4, min(top-h, region.height-h-6)), w, h, scale


def project(context, point):
    return view.location_3d_to_region_2d(context.region, context.region_data, Vector(point))


def lines(context, shader, edges, color):
    coords = []
    for a, b in edges:
        a, b = project(context, a), project(context, b)
        if a is not None and b is not None:
            coords.extend((a, b))
    if coords:
        shader.bind()
        shader.uniform_float('color', color)
        batch_for_shader(shader, 'LINES', {'pos': coords}).draw(shader)


def header(text):
    return i18n.interface(text)


class BBE_OT_bend_existing_parts(bpy.types.Operator):
    bl_idname = 'bbe.bend_existing_parts'
    bl_label = 'Bend Existing Parts'
    bl_description = 'Bend a flat face, edit a complete shell or paint a region to sculpt'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.area and context.area.type == 'VIEW_3D' and context.mode == 'OBJECT'

    def execute(self, context):
        return self.invoke(context, None)

    def invoke(self, context, event):
        if context.region.type != 'WINDOW':
            region = next(r for r in context.area.regions if r.type == 'WINDOW')
            with context.temp_override(region=region):
                return bpy.ops.bbe.bend_existing_parts('INVOKE_DEFAULT')
        from . import shape_bend as bend
        self.area = context.area
        self.window = context.window
        self.key = context.area.as_pointer()
        if self.key in _pickers:
            return {'CANCELLED'}
        rig = bend.selected_rig(context)
        if rig:
            try:
                if len(rig.data.edges):
                    shape_bend_recovery.restore(context, rig)
            except (ValueError, RuntimeError) as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
            editor(context, rig).closed = False
            shape_bend_view.enter(context, rig)
            self.area.tag_redraw()
            return {'FINISHED'}
        self.live = None
        self.use_selection(context)
        existing = shape_grid.selected(context)
        if existing:
            try:
                self.start_grid(context,rig=existing)
            except (ValueError,RuntimeError) as exc:
                self.report({'WARNING'},str(exc))
                return {'CANCELLED'}
        self.move_start = None
        self.region = context.region
        self.mouse = None
        self.last_view = None
        self.alive = True
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
        self.world_handler = bpy.types.SpaceView3D.draw_handler_add(self.draw_hover, (), 'WINDOW', 'POST_VIEW')
        self.timer = context.window_manager.event_timer_add(.035, window=context.window)
        _pickers[self.key] = self
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def use_selection(self, context):
        from . import shape_bend as bend
        from .shape_bend_hover import FaceHover
        self.mode = 'SELECT'
        self.targets = ()
        self.has_group = self.has_shape = self.shell = False
        self.roots = ()
        self.notice = ''
        if context.selected_objects:
            try:
                self.targets, roots = shape_grid.targets(context)
            except (ValueError, RuntimeError) as error:
                self.notice = str(error)
            else:
                self.has_group = any(obj.get('GroupID') for obj in self.targets)
                self.has_shape = bool(roots)
                self.roots = roots
                self.shell = any(root.bbe_shape.dimension=='D3' for root in roots)
                self.mode = 'SHELL' if self.shell else 'FACE'
        self.hover = FaceHover(self.targets)

    def start_grid(self,context,paint=False,rig=None):
        from . import shapes
        state = shape_grid.Session(context,self.targets,self.roots,rig)
        try:
            state.start_preview(context)
            self.live = shape_grid_ui.Live(state,paint)
            # Hide Blender's orange tile outlines behind the handles. Session
            # restores the original selection on cancel and selects a part on Done.
            shapes.choose(context,[])
        except Exception:
            state.cancel(context)
            raise
        self.hover.clear()
        self.notice = ''

    def finish(self):
        if self.alive:
            if getattr(wasd_navigation._active, '_owner', None) == self:
                wasd_navigation.stop()
            if self.live and not self.live.state.closed:
                self.live.state.cancel(bpy.context)
            self.alive = False
            _pickers.pop(self.key, None)
            bpy.types.SpaceView3D.draw_handler_remove(self.handler, 'WINDOW')
            bpy.types.SpaceView3D.draw_handler_remove(self.world_handler, 'WINDOW')
            bpy.context.window_manager.event_timer_remove(self.timer)
            self.hover = None
            try:
                self.area.tag_redraw()
            except ReferenceError:
                pass

    def cancel(self, context):
        self.finish()

    def card_layout(self,context):
        card = shape_grid_ui.Card(self,context)
        return card.rect,card.buttons,card.message

    def draw_overlay(self):
        context = bpy.context
        if (not self.alive or context.window != self.window or context.area != self.area
                or context.region != self.region or not context.region_data):
            return
        ui.update_theme(context)
        card = shape_grid_ui.Card(self,context)
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        with ui.canvas(context):
            if self.live:
                self.live.draw(context,shader,self.mouse,card.rect[-1])
            card.draw(shader)

    def draw_hover(self):
        context = bpy.context
        if self.alive and context.window == self.window and context.area == self.area and context.region == self.region:
            self.hover.draw(context)

    def update_hover(self, context, mouse):
        (x,y,w,h,_), _, _ = self.card_layout(context)
        if (self.mode == 'FACE' and 0 <= mouse.x < self.region.width and 0 <= mouse.y < self.region.height
                and not (x <= mouse.x <= x+w and y <= mouse.y <= y+h)
                and not any(r.type != 'WINDOW' and r.x <= self.region.x+mouse.x < r.x+r.width
                            and r.y <= self.region.y+mouse.y < r.y+r.height for r in self.area.regions)):
            self.hover.update(context, mouse)
        else:
            self.hover.clear()
        self.mouse = mouse
        self.last_view = context.region_data.perspective_matrix.copy()

    def pick(self, context, mouse):
        from . import shape_bend as bend
        self.update_hover(context, mouse)
        if self.hover.location is None:
            raise ValueError('Click a visible surface on one of the selected parts.')
        point = self.hover.location.copy()
        normal = self.hover.normal.copy()
        origin = point
        direction = None
        preview = bend.prepare(context, self.targets, origin, normal, direction, columns=5)
        if not shape_bend_recovery.near_pick(preview['surface']):
            raise ValueError('The stored parts do not line up with this face. The selection has been kept.')
        rig = bend.commit(context, preview)
        from .curve_studio import choose
        # Keep a real panel active, including when a merged group was opened.
        # The helper has no faces, so the same ray can still hit the original surface.
        from .shape_bend_hover import visible_hit
        hit, _, _, _, picked, _ = visible_hit(context, mouse)
        choose(context, [picked.original if hit and picked.original.parent == rig else rig])
        state = editor(context, rig)
        state.closed = False
        nearest = min(range(len(preview['grid'])),key=lambda i:(preview['grid'][i]-origin).length_squared)
        state.row,state.side = divmod(nearest, preview['surface']['columns'])
        shape_bend_view.enter(context, rig)
        self.finish()
        return {'FINISHED'}

    def modal(self, context, event):
        if not self.alive:
            return {'CANCELLED'}
        if context.area != self.area or context.window != self.window:
            return {'PASS_THROUGH'}
        # Modal event coordinates are in window space even when launched from a menu.
        reg = next((r for r in self.area.regions if r.type=='WINDOW'), None)
        if reg is None:
            self.finish()
            return {'CANCELLED'}
        if context.region != reg:
            with context.temp_override(region=reg):
                return self.handle(context, event)
        return self.handle(context, event)

    def prepare_navigation(self):
        # A nested viewport operator can consume the left-button release. End
        # the current stroke once, before its screen-space anchor goes stale.
        if self.live:
            self.live.end_stroke()
            self.live.slider = self.live.hover = None
        self.move_start = self.mouse = self.last_view = None
        self.hover.clear()
        self.area.tag_redraw()

    def handle(self, context, event):
        if event.type=='RIGHTMOUSE' and event.value=='PRESS':
            prefs = wasd_navigation.preferences(context)
            if prefs and prefs.bbe_wasd_enabled:
                self.prepare_navigation()
                if bpy.ops.bbe.wasd_navigation.poll():
                    bpy.ops.bbe.wasd_navigation('INVOKE_DEFAULT',from_surface_grid=True)
                return {'RUNNING_MODAL'}
        if event.type in {'ESC','RIGHTMOUSE'} and event.value=='PRESS':
            if self.live and self.live.drag:
                self.live.state.restore(context,self.live.drag[0])
                self.live.drag = None
                self.live.refresh()
                self.area.tag_redraw()
                return {'RUNNING_MODAL'}
            self.finish()
            return {'CANCELLED'}
        if (self.live and event.type in {'F','NUMPAD_PERIOD'} and event.value=='PRESS'
                and not (event.shift or event.alt or event.ctrl or event.oskey)):
            self.prepare_navigation()
            self.live.frame(context)
            return {'RUNNING_MODAL'}
        if (event.type in {'MIDDLEMOUSE','WHEELUPMOUSE','WHEELDOWNMOUSE','WHEELINMOUSE',
                           'WHEELOUTMOUSE','TRACKPADPAN','TRACKPADZOOM','MOUSEROTATE',
                           'MOUSESMARTZOOM','HOME'} or event.type.startswith('NDOF')
                or (event.type.startswith('NUMPAD') and event.type!='NUMPAD_ENTER')
                or (event.type=='LEFTMOUSE' and event.alt and event.value=='PRESS')):
            if event.value!='RELEASE':
                self.prepare_navigation()
            return {'PASS_THROUGH'}
        mouse = position(context, event)
        if (event.type=='LEFTMOUSE' and event.value=='PRESS' and over_view_controls(context,event)
                and not shape_grid_ui.Card(self,context).contains(mouse)):
            self.prepare_navigation()
            return {'PASS_THROUGH'}
        if self.move_start is not None:
            if event.type == 'MOUSEMOVE':
                start, anchor = self.move_start
                _anchors[self.key] = anchor + mouse-start
                self.area.tag_redraw()
            elif event.type == 'LEFTMOUSE' and event.value=='RELEASE':
                self.move_start = None
            return {'RUNNING_MODAL'}
        if self.live:
            if event.type=='TIMER':
                return {'PASS_THROUGH'}
            self.mouse = mouse
            try:
                result = self.live.handle(self,context,event,mouse)
                if result=={'FINISHED'}:
                    self.finish()
            except (RuntimeError,ValueError,ReferenceError) as error:
                self.notice = str(error)
                result = None
            self.area.tag_redraw()
            return result or {'RUNNING_MODAL'}
        if self.mode == 'SELECT':
            if event.type=='MOUSEMOVE':
                self.mouse = mouse
                self.area.tag_redraw()
            if event.type in {'RET','NUMPAD_ENTER'} and event.value=='PRESS':
                self.use_selection(context)
                self.area.tag_redraw()
                return {'RUNNING_MODAL'}
            if event.type!='LEFTMOUSE' or event.value!='PRESS':
                return {'PASS_THROUGH'}
            (x,y,w,h,_), _, _ = self.card_layout(context)
            if not (x<=mouse.x<=x+w and y<=mouse.y<=y+h):
                return {'PASS_THROUGH'}
        if event.type == 'TIMER':
            if self.mouse is not None and self.last_view != context.region_data.perspective_matrix:
                self.update_hover(context, self.mouse)
                self.area.tag_redraw()
            if self.hover.advance():
                self.area.tag_redraw()
            return {'PASS_THROUGH'}
        if event.type == 'MOUSEMOVE':
            self.update_hover(context, mouse)
            self.area.tag_redraw()
            return {'PASS_THROUGH'}
        if event.value != 'PRESS':
            return {'PASS_THROUGH'}
        try:
            if event.type != 'LEFTMOUSE':
                # Keep scene mutations from invalidating the staged surface.
                return {'RUNNING_MODAL'}
            if not (0 <= mouse.x < context.region.width and 0 <= mouse.y < context.region.height):
                return {'RUNNING_MODAL'}
            (x,y,w,h,_), buttons, _msg = self.card_layout(context)
            button = next((k for k,(a,b,bw,bh) in buttons.items()
                           if a <= mouse.x <= a+bw and b <= mouse.y <= b+bh), None)
            self.notice = ''
            if button=='USE':
                self.use_selection(context)
            elif button in {'WHOLE','PAINT'}:
                self.start_grid(context,paint=button=='PAINT')
            elif button=='FACE':
                self.mode = button
            elif button=='CANCEL':
                self.finish()
                return {'CANCELLED'}
            elif button=='MOVE':
                self.move_start = (mouse,Vector((x,y+h)))
            elif not (x<=mouse.x<=x+w and y<=mouse.y<=y+h):
                if self.mode=='SHELL':
                    self.start_grid(context)
                    return {'RUNNING_MODAL'}
                result = self.pick(context, mouse)
                self.area.tag_redraw()
                return result
        except (ValueError, ReferenceError, RuntimeError) as error:
            self.notice = str(error) or 'The selection changed. Cancel and select the parts again.'
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}


def parts_rig(context):
    from . import shape_bend
    return shape_bend.selected_rig(context)


def panel_height(state):
    return 294 + 14*len(textwrap.wrap(header(state.notice), width=44))


class BBE_OT_bend_surface_action(bpy.types.Operator):
    bl_idname = 'bbe.bend_surface_action'
    bl_label = 'Edit Bend Surface'
    bl_options = {'UNDO', 'INTERNAL'}

    action: bpy.props.EnumProperty(items=[(k, v, '') for k,v in (
        ('AUTO','Auto refine'), ('FILL','Fill gaps'), ('ROW_ADD','Add row'), ('ROW_SUB','Remove row'),
        ('COL_ADD','Add column'), ('COL_SUB','Remove column'),
        ('START','Pin start'), ('END','Pin end'), ('NONE','No pin'), ('PREVIEW','Refine this bend'),
        ('APPLY','Apply refinement'), ('BACK','Cancel refinement'), ('DONE','Done'), ('RELEASE','Release parts'))])

    def execute(self, context):
        from . import shape_bend as bend, shape_bend_refine as refine
        rig = parts_rig(context)
        if rig is None:
            return {'CANCELLED'}
        state = editor(context,rig)
        try:
            if self.action == 'AUTO':
                bend.set_refine(context,rig,not shape_grid_refine.enabled(rig))
                state.plan = None
            elif self.action == 'FILL':
                bend.set_fill(context,rig,not rig.get(bend.FILL,False))
                state.plan = None
            elif self.action in {'START', 'END', 'NONE'}:
                bend.set_pin(rig, self.action)
                state.plan = None
            elif self.action in {'ROW_ADD','ROW_SUB','COL_ADD','COL_SUB'}:
                cols = bend.surface(rig).get('columns',2)
                rows = len(rig.data.vertices)//cols
                step = 1 if self.action.endswith('ADD') else -1
                nr = rows + (step if self.action.startswith('ROW') else 0)
                nc = cols + (step if self.action.startswith('COL') else 0)
                nc = max(3,nc) if cols == 2 else nc
                bend.resize_grid(context,rig,nr,nc)
                state.row = round(state.row*(nr-1)/(rows-1))
                state.side = round((state.side/(cols-1) if state.side>=0 else .5)*(nc-1))
                state.plan = None
            elif self.action == 'PREVIEW':
                state.plan = refine.preview(context, rig, state.row)
            elif self.action == 'APPLY':
                if state.plan is None:
                    return {'CANCELLED'}
                refine.apply(context, rig, state.plan)
                state.plan = None
            elif self.action == 'BACK':
                state.plan = None
            elif self.action == 'DONE':
                shape_bend_view.leave(context)
                state.closed = True
                state.plan = None
            elif self.action == 'RELEASE':
                parts = bend.release(context, rig)
                shape_bend_view.leave(context)
                from .curve_studio import choose
                choose(context, parts)
                _editors.pop(context.area.as_pointer(), None)
            state.notice = ''
        except ValueError as error:
            state.plan = None
            state.notice = str(error)
            context.area.tag_redraw()
            return {'CANCELLED'}
        context.area.tag_redraw()
        return {'FINISHED'}


class BBE_OT_frame_bend(bpy.types.Operator):
    bl_idname = 'bbe.frame_bend'
    bl_label = 'Frame bend'
    bl_description = 'Center and fit the bend handles in this viewport'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        from . import import_view
        rig = parts_rig(context)
        if rig is None or context.area.type != 'VIEW_3D' or context.region.type != 'WINDOW':
            return {'CANCELLED'}
        bounds = import_view.object_bounds([rig], context.evaluated_depsgraph_get())
        if bounds is None:
            return {'CANCELLED'}
        # Leave space for the arrows and floating Shape Studio card around the grid.
        import_view.frame_region(context.space_data, context.region, bounds, padding=1.65)
        context.area.tag_redraw()
        return {'FINISHED'}


class BBE_OT_bend_surface_card_move(bpy.types.Operator):
    bl_idname = 'bbe.bend_surface_card_move'
    bl_label = 'Move Bend Surface Controls'
    bl_options = {'INTERNAL','BLOCKING'}

    def invoke(self, context, event):
        rig = parts_rig(context)
        if rig is None:
            return {'CANCELLED'}
        x,y,w,h,s = panel(context,panel_height(editor(context,rig)))
        self.anchor = Vector((x,y+h))
        p = curve_tools.press_position(context, event)
        self.press = Vector((p.mouse_region_x,p.mouse_region_y))
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        key = context.area.as_pointer()
        if event.type in {'ESC','RIGHTMOUSE'}:
            _anchors[key] = self.anchor
            context.area.tag_redraw()
            return {'CANCELLED'}
        _anchors[key] = self.anchor + position(context,event) - self.press
        context.area.tag_redraw()
        return {'FINISHED'} if event.type=='LEFTMOUSE' and event.value=='RELEASE' else {'RUNNING_MODAL'}


class BBE_OT_bend_surface_grip(bpy.types.Operator):
    bl_idname = 'bbe.bend_surface_grip'
    bl_label = 'Drag Bend Handle'
    bl_description = 'Select a point or drag it freely. The arrows move it along the surface or lift it away'
    bl_options = {'UNDO','BLOCKING','INTERNAL'}

    row: bpy.props.IntProperty(min=0)
    side: bpy.props.IntProperty(min=-1, max=14, default=-1)  # -1 = legacy whole row.
    direction: bpy.props.EnumProperty(items=[('FREE','Free','')] + [(k,label,'') for k,label,_ in handles.AXES])

    def invoke(self, context, event):
        from . import shape_bend as bend
        rig = parts_rig(context)
        if rig is None:
            return {'CANCELLED'}
        self.rig = rig
        self.initial = [Vector(p) for p in bend.grid(rig)]
        cols = bend.surface(rig).get('columns',2)
        i = cols*self.row
        if i+cols > len(self.initial) or self.side>=cols:
            return {'CANCELLED'}
        state = editor(context, rig)
        shape_bend_view.enter(context, rig)
        state.row, state.side = self.row, self.side
        state.plan = None
        state.notice = ''
        self.indices = range(i,i+cols) if self.side==-1 else (i+self.side,)
        self.center, axes = handles.frame(self.initial, self.row, self.side, cols)
        pin = rig.get('bbe_bend_pin','START')
        if (pin=='START' and i==0) or (pin=='END' and i+cols==len(self.initial)):
            state.notice = 'This row is pinned. Choose Free or pin the other end to move it.'
            context.area.tag_redraw()
            return {'FINISHED'}
        self.normal = context.region_data.view_rotation @ Vector((0,0,1))
        event_pos = curve_tools.press_position(context,event)
        xy = Vector((event_pos.mouse_region_x, event_pos.mouse_region_y))
        self.press_xy = xy
        self.axis = None
        if self.direction == 'FREE':
            self.drag_plane = handles.view_pixel_vectors(context, self.center)
            if self.drag_plane is None:
                return {'CANCELLED'}
        else:
            axis_index = next(i for i, axis in enumerate(handles.AXES) if axis[0] == self.direction)
            mappings = handles.screen_axes(context, self.center, axes)
            if not mappings:
                return {'CANCELLED'}
            _, self.screen_direction, self.units, _ = mappings[axis_index]
            self.world_direction = axes[axis_index]
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            context.area.tag_redraw()
            return {'FINISHED'}
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        from . import shape_bend as bend
        if event.type in {'ESC','RIGHTMOUSE'}:
            bend.set_grid(context, self.rig, self.initial)
            context.area.tag_redraw()
            return {'CANCELLED'}
        if event.type=='LEFTMOUSE' and event.value=='RELEASE':
            try:
                if shape_grid_refine.enabled(self.rig):
                    bend.refine(context,self.rig)
            except (ValueError,RuntimeError) as error:
                editor(context,self.rig).notice = str(error)
            context.area.tag_redraw()
            return {'FINISHED'}
        if self.direction=='FREE' and event.type in {'X','Y','Z'} and event.value=='PRESS':
            self.axis = None if self.axis==event.type else event.type
        elif event.type!='MOUSEMOVE':
            return {'RUNNING_MODAL'}
        mouse = position(context,event)
        if self.direction == 'FREE':
            pixels = mouse-self.press_xy
            right, up = self.drag_plane
            delta = curve_tools.control_drag_delta(right*pixels.x + up*pixels.y, self.normal, axis=self.axis)
        else:
            travel = (mouse-self.press_xy).dot(self.screen_direction)
            delta = self.world_direction * (travel*self.units)
        if event.shift:
            delta *= .1
        grid = list(self.initial)
        for i in self.indices:
            grid[i] = grid[i]+delta
        try:
            bend.set_grid(context,self.rig,grid)
            editor(context,self.rig).notice = ''
        except ValueError as error:
            editor(context,self.rig).notice = str(error)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}


class BBE_GT_bend_surface_grid(bpy.types.Gizmo):
    bl_idname = 'BBE_GT_bend_surface_grid'
    __slots__ = ('points', 'segments', 'shader')

    def setup(self):
        self.points = ()
        self.segments = ()
        self.shader = gpu.shader.from_builtin('UNIFORM_COLOR')

    def draw(self, context):
        with ui.canvas(context):
            for vertices, color in ((self.points, ui.CYAN), (self.segments, (1,.7,.23,1))):
                if vertices:
                    self.shader.bind()
                    self.shader.uniform_float('color', color)
                    batch_for_shader(self.shader, 'LINES', {'pos': vertices}).draw(self.shader)

    def draw_select(self, context, select_id):
        pass

    def test_select(self, context, location):
        return -1


class BBE_GT_bend_surface_point(bpy.types.Gizmo):
    bl_idname = 'BBE_GT_bend_surface_point'
    __slots__ = ('center', 'active', 'pinned', 'scale', 'shader')

    def setup(self):
        self.center = self.active = self.pinned = False
        self.scale = 1
        self.shader = gpu.shader.from_builtin('UNIFORM_COLOR')

    def draw(self, context):
        x,y = self.matrix_basis.translation.xy
        s = self.scale
        color = ui.TEXT if self.is_highlight or self.is_modal else (
            (1,.72,.30,1) if self.pinned else ui.CYAN if self.active else ui.MUTED)
        with ui.canvas(context):
            if self.center:
                ui.rounded(self.shader,x-6*s,y-6*s,12*s,12*s,2*s,ui.INK)
                ui.rounded(self.shader,x-4*s,y-4*s,8*s,8*s,1*s,color)
            else:
                ui.disc(self.shader,x,y,6*s,ui.INK)
                ui.disc(self.shader,x,y,4*s,color)

    def draw_select(self, context, select_id):
        pass

    def test_select(self, context, location):
        delta = Vector(location)-self.matrix_basis.translation.xy
        return 0 if delta.length <= 8*self.scale else -1


class BBE_GT_bend_surface_axis(bpy.types.Gizmo):
    bl_idname = 'BBE_GT_bend_surface_axis'
    __slots__ = ('direction', 'index', 'end_on', 'scale', 'shader')

    def setup(self):
        self.direction = Vector((1,0))
        self.index = 0
        self.end_on = False
        self.scale = 1
        self.shader = gpu.shader.from_builtin('UNIFORM_COLOR')

    def draw(self, context):
        center = self.matrix_basis.translation.xy
        s, d = self.scale, self.direction
        tip = center + d*46*s
        tangent = Vector((-d.y, d.x))
        _, label, color = handles.AXES[self.index]
        with ui.canvas(context):
            if self.is_highlight or self.is_modal:
                color = ui.TEXT
            ui.line(self.shader, center+d*9*s, tip, 4*s, ui.INK)
            ui.line(self.shader, center+d*9*s, tip, 2*s, color)
            if self.end_on:
                ui.disc(self.shader, *tip, 7*s, ui.INK)
                ui.disc(self.shader, *tip, 5*s, color)
                ui.disc(self.shader, *tip, 2*s, ui.INK)
            else:
                base = tip-d*10*s
                ui.polygon(self.shader, (tip, base+tangent*4.5*s, base-tangent*4.5*s), color)
            if self.is_highlight:
                hint = label + ' · drag up / down' if self.end_on else label
                ui.text(header(hint), tip.x+8*s, tip.y+7*s, 12*s, ui.TEXT)

    def draw_select(self, context, select_id):
        pass

    def test_select(self, context, location):
        delta = Vector(location)-self.matrix_basis.translation.xy
        along = min(46*self.scale,max(16*self.scale,delta.dot(self.direction)))
        return 0 if (delta-self.direction*along).length <= 6*self.scale else -1


class BBE_GGT_bend_surface(bpy.types.GizmoGroup):
    bl_idname = 'BBE_GGT_bend_surface'
    bl_label = 'Shape Studio · Bend Surface'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT','SHOW_MODAL_ALL'}
    button = curve_tools.BBE_GGT_curve_controls.button

    @classmethod
    def poll(cls, context):
        if (context.mode != 'OBJECT' or context.area.as_pointer() in _pickers
                or not context.active_object):
            return False
        rig = parts_rig(context)
        return rig is not None and not editor(context,rig).closed

    def setup(self, context):
        self.wire = self.gizmos.new('BBE_GT_bend_surface_grid')
        self.wire.hide_select = True
        self.card = self.gizmos.new('BBE_GT_curve_widget')
        self.card.style = 'STUDIO_CARD'
        self.card.hide_select = True
        self.buttons = []
        self.button_ops = {}
        self.grips = []
        self.axes = []

    def draw_prepare(self, context):
        from . import shape_bend as bend
        rig = parts_rig(context)
        if rig is None:
            return
        ui.update_theme(context)
        state = editor(context,rig)
        vertices = bend.grid(rig)
        screen = [project(context, point) for point in vertices]
        cols = bend.surface(rig).get('columns',2)
        nrows = len(vertices)//cols
        state.row = min(state.row,nrows-1)
        state.side = min(state.side,cols-1)
        if cols>2 and state.side<0:
            state.side = cols//2
        wire = []
        for i,p in enumerate(screen):
            if p is None:
                continue
            for other in (i-1 if i%cols else -1,i-cols):
                if other>=0 and screen[other] is not None:
                    wire.extend((p,screen[other]))
        self.wire.points = wire
        preview = ((project(context,a), project(context,b)) for a,b in state.plan.segments) if state.plan else ()
        self.wire.segments = [p for a,b in preview if a is not None and b is not None for p in (a,b)]
        x,y,w,h,s = panel(context, panel_height(state))
        self.scale = s
        self.card.matrix_basis = Matrix.Translation((x,y,0))
        self.card.width, self.card.height, self.card.scale = w,h,s
        self.used_buttons = set()
        head = self.button(0,'SHAPE STUDIO','bbe.bend_surface_card_move',x+8*s,y+h-47*s,w-16*s,
                           style='SHAPE_HEADER',height=39)
        head.subtitle = header('Bend Existing Parts')+f' · {nrows} × {cols}'
        idx = 1
        def row(labels, actions, bottom, active=()):
            nonlocal idx
            gap=4*s
            width=(w-20*s-gap*(len(labels)-1))/len(labels)
            for n,(label,action) in enumerate(zip(labels,actions)):
                operator, props = ('bbe.frame_bend', {}) if action == 'FRAME' else ('bbe.bend_surface_action', {'action':action})
                self.button(idx,label,operator,x+10*s+n*(width+gap),
                            y+bottom*s,width,props,
                            style='PRIMARY' if action in active else 'BUTTON',height=25)
                idx+=1
        top = h/s
        pin = rig.get('bbe_bend_pin','START')
        row(('Pin start','Pin end','Free'),('START','END','NONE'),top-79,(pin,))
        row(('− Row','+ Row','− Col','+ Col'),('ROW_SUB','ROW_ADD','COL_SUB','COL_ADD'),top-110)
        if state.plan is None:
            if shape_grid_refine.enabled(rig):
                row(('Frame bend',),('FRAME',),top-141)
            else:
                row(('Refine this bend','Frame bend'),('PREVIEW','FRAME'),top-141)
            detail = ('Drag any dot · X/Y/Z constrain · Shift for fine' if cols>2 else 'Add a column for independent interior points')
        else:
            row(('Apply refinement','Cancel'),('APPLY','BACK'),top-141,('APPLY',))
            detail = f'{state.plan.before_count} → {state.plan.after_count} parts'
        switch = self.button(idx,'Fill gaps','bbe.bend_surface_action',x+10*s,y+h-172*s,w-20*s,
                             {'action':'FILL'},style='SWITCH',height=25)
        switch.enabled = bool(rig.get(bend.FILL,False))
        switch.value = 'On' if switch.enabled else 'Off'
        idx += 1
        switch = self.button(idx,'Auto refine','bbe.bend_surface_action',x+10*s,y+h-203*s,w-20*s,
                             {'action':'AUTO'},style='SWITCH',height=25)
        switch.enabled = shape_grid_refine.enabled(rig)
        switch.value = 'On' if switch.enabled else 'Off'
        head.subtitle += f' · {len(rig.children)} parts'
        idx += 1
        row(('Release parts','Done'),('RELEASE','DONE'),19,('DONE',))
        self.card.children = list(self.buttons[i] for i in sorted(self.used_buttons))
        self.card.lines = [(12*s,h-222*s,header(detail),ui.TEXT)]
        if state.plan is None and not state.notice:
            self.card.lines.append((12*s,h-239*s,header('Arrows follow the face · Purple lifts the point'),ui.MUTED))
        for n,msg in enumerate(textwrap.wrap(header(state.notice),width=44)):
            self.card.lines.append((12*s,h-(239+14*n)*s,msg,(1,.72,.30,1)))
        for i,b in enumerate(self.buttons):
            if i not in self.used_buttons:
                b.hide=True
        stride = 3 if cols==2 else cols
        while len(self.grips)<stride*nrows:
            grip=self.gizmos.new('BBE_GT_bend_surface_point')
            op=grip.target_set_operator('bbe.bend_surface_grip')
            self.grips.append((grip,op))
        for i,(grip,op) in enumerate(self.grips):
            r,k=divmod(i,stride)
            whole = cols==2 and k==2
            point=None
            if r<nrows:
                if whole:
                    a,b = vertices[r*2:r*2+2]
                    point = project(context,(a+b)*.5)
                else:
                    point = screen[r*cols+k]
            hidden=point is None or x<=point.x<=x+w and y<=point.y<=y+h
            if grip.hide!=hidden:
                grip.hide=hidden
            if not hidden:
                grip.center=whole
                grip.active=r==state.row and state.side==(-1 if whole else k)
                grip.pinned=(pin=='START' and r==0) or (pin=='END' and r==nrows-1)
                grip.scale=s
                op.row=r
                op.side=-1 if whole else k
                grip.matrix_basis=Matrix.Translation((point.x,point.y,0))
        if not self.axes:
            for i,(axis,_,_) in enumerate(handles.AXES):
                arrow = self.gizmos.new('BBE_GT_bend_surface_axis')
                arrow.index = i
                op = arrow.target_set_operator('bbe.bend_surface_grip')
                op.direction = axis
                self.axes.append((arrow,op))
        origin, frame_axes = handles.frame(vertices,state.row,state.side,cols)
        point = project(context,origin)
        pinned = (state.row==0 and pin=='START') or (state.row==nrows-1 and pin=='END')
        mappings = handles.screen_axes(context,origin,frame_axes) if point is not None and not pinned else []
        for i,(arrow,op) in enumerate(self.axes):
            arrow.hide = not mappings or (x<=point.x<=x+w and y<=point.y<=y+h)
            if not arrow.hide:
                arrow.direction, _, _, arrow.end_on = mappings[i]
                arrow.scale = s
                arrow.matrix_basis = Matrix.Translation((point.x,point.y,0))
                op.row, op.side = state.row, state.side


@persistent
def reset(*unused):
    shape_bend_view.reset()
    for picker in list(_pickers.values()):
        picker.finish()
    _editors.clear()


CLASSES = (BBE_OT_frame_bend, BBE_OT_bend_existing_parts, BBE_OT_bend_surface_action, BBE_OT_bend_surface_card_move,
           BBE_OT_bend_surface_grip, BBE_GT_bend_surface_grid, BBE_GT_bend_surface_point, BBE_GT_bend_surface_axis, BBE_GGT_bend_surface)


def register():
    shape_bend_recovery.register()
    for handlers, callback in shape_bend_view.save_handlers():
        handlers.append(callback)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        handlers.append(reset)


def unregister():
    shape_bend_recovery.unregister()
    reset()
    for handlers, callback in shape_bend_view.save_handlers():
        if callback in handlers:
            handlers.remove(callback)
    _anchors.clear()
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre):
        if reset in handlers:
            handlers.remove(reset)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

