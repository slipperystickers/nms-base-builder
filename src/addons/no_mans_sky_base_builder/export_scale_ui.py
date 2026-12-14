"""Viewport scale review shared by both Save Manager export buttons."""
from functools import partial
from types import SimpleNamespace

import blf
import bpy

from . import build_metadata, export_scale, icons, menu_surface as ui, string_field
from .build_editors import PagedEditor, action, paint


class ScaleReview(PagedEditor):
    preferred_width = 396
    header_icon = ''

    def __init__(self, owner, context):
        super().__init__(owner)
        self.scene = context.scene
        self.offsets = {'parts': 0}
        self.follow = {}
        self.lists = {}
        self.dirty = False
        self.rows = list(export_scale.iter_issues(self.scene))
        self.problem = ''
        self.selected = None
        self.draft = []
        self.target = self.destination(context)

    def rebuild(self, context):
        super().rebuild(context)
        scale = self.scale
        width, height = self.region.width, self.region.height
        self.viewport_size = (width, height)
        self.position_limits = (max(8, width/scale-self.width-8), height/scale-8)
        if self.workspace_position is None:
            toolbar = next((r.width for r in self.area.regions if r.type == 'TOOLS'), 0)
            inset = toolbar if self.area.spaces.active.show_region_toolbar else 0
            self.move_settings(inset/scale+10, height/scale-52)
        else:
            self.move_settings(*self.workspace_position)
        self.hover = self.hit_test(*self.mouse)

    def draw_surface(self):
        super().draw_surface()
        context = bpy.context
        if context.area != self.area or context.region != self.region:
            return
        s = self.scale
        with paint.canvas(context):
            for dx in (22, 28):
                for dy in (19, 25, 31):
                    paint.rounded(self.shader,(self.left+dx)*s,(self.top-dy)*s,
                                  3*s,3*s,1.5*s,ui.MUTED)
            if self.width > 265:
                paint.text('Drag to move',(self.left+self.width-14)*s,(self.top-29)*s,
                           12*s,ui.MUTED,'RIGHT')

    def handle_event(self, context, event):
        if self.closed or context.scene != self.scene or self.area.type != 'VIEW_3D':
            return super().handle_event(context, event)
        if context.window != self.window:
            return {'PASS_THROUGH'}
        if event.type == 'WINDOW_DEACTIVATE':
            self.panel_drag = None
            return {'PASS_THROUGH'}
        if event.type == 'TIMER':
            if self.viewport_size != (self.region.width, self.region.height):
                self.rebuild(context)
            return super().handle_event(context, event)

        x = event.mouse_x - self.region.x
        y = event.mouse_y - self.region.y
        self.mouse = (x, y)
        if self.panel_drag:
            return self.settings_drag_event(context, event)
        s = self.scale
        inside = ui.inside((self.left*s, (self.top-self.height)*s,
                            self.width*s, self.height*s), x, y)
        if not inside:
            if self.hover:
                self.hover = None
                self.area.tag_redraw()
            if self.edit and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                self.edit_event(context, event)
            elif self.edit and event.type not in {
                'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'MIDDLEMOUSE', 'RIGHTMOUSE',
                'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM',
                'MOUSEROTATE', 'MOUSESMARTZOOM',
            } and not event.type.startswith('NDOF'):
                return super().handle_event(context, event)
            return {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS' and y/s > self.top-45:
            if self.edit:
                self.edit_event(context, event)
            self.panel_drag = (x/s-self.left, y/s-self.top, (self.left,self.top))
            return {'RUNNING_MODAL'}
        return super().handle_event(context, event)

    def destination(self, context):
        try:
            return build_metadata.save_target_signature(context, self.modal_owner.pinned)
        except ValueError:
            return None

    def changed(self, scene, depsgraph):
        if scene == self.scene and (depsgraph.id_type_updated('OBJECT') or
                                    depsgraph.id_type_updated('COLLECTION')):
            self.dirty = True

    def refresh_rows(self):
        self.rows = list(export_scale.iter_issues(self.scene))
        self.dirty = False
        if self.selected:
            current = next((row for row in self.rows if row.obj == self.selected.obj
                            and row.child == self.selected.child), None)
            if current != self.selected:
                self.set_selected(current)

    def set_selected(self, issue):
        self.selected = issue
        self.draft = [format(v, '.9g') for v in issue.values] if issue else []
        self.problem = ''

    def needs_refresh(self, context):
        if self.dirty:
            self.refresh_rows()
            return True
        return False

    def finish(self):
        handlers = bpy.app.handlers.depsgraph_update_post
        if self.changed in handlers:
            handlers.remove(self.changed)
        super().finish()

    def select(self, issue):
        ctx = bpy.context
        obj = issue.obj
        if obj.name not in ctx.view_layer.objects or obj.hide_select:
            self.problem = 'Enable this object for selection in the current view layer.'
            return
        for previous in ctx.selected_objects:
            previous.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        ctx.view_layer.objects.active = obj
        self.set_selected(issue)

    def accept(self):
        previous = self.selected
        self.refresh_rows()
        if not previous or self.selected != previous:
            self.problem = 'The part changed. Review its current scale.'
            return
        try:
            values = tuple(float(text) for text in self.draft)
            export_scale.apply_values(previous, values, bpy.context)
        except (ValueError, RuntimeError, ReferenceError, KeyError, OverflowError) as exc:
            self.problem = str(exc)
            return
        bpy.ops.ed.undo_push(message='Apply NMS part scale')
        self.problem = ''
        self.refresh_rows()

    def status_banner(self, root):
        count = len(self.rows)
        if count:
            summary = '1 part has uneven scale' if count == 1 else f'{count} parts have uneven scale'
            headline = f'EXPORT WARNING · {summary}'
            copy = ('Uneven scale can distort parts in No Man’s Sky.',
                    'Select a part below. Set X, Y and Z to the same value, then click ✓.')
        else:
            headline = 'SCALE CHECK PASSED'
            copy = ('All part scales are uniform. Click EXPORT to continue.',)

        # Measure at the actual viewport font scale so the instructions also fit
        # when the user narrows the viewport or increases Blender’s UI scale.
        width = (self.width - 56) * self.scale
        lines = []
        blf.size(0, 13 * self.scale)
        for paragraph in copy:
            line = ''
            for word in paragraph.split():
                candidate = f'{line} {word}' if line else word
                if line and blf.dimensions(0, candidate)[0] > width:
                    lines.append(line)
                    line = word
                else:
                    line = candidate
            lines.append(line)
        height = 34 + 17 * len(lines)
        root.label(text=headline, banner=lines, warning=bool(count), height=height)
        return height

    def body(self, context, root, ceiling):
        banner_height = self.status_banner(root)
        if self.problem:
            root.label(text=self.problem, notice=True)
        if self.rows:
            def draw(i):
                issue = self.rows[i]
                name = f'{issue.obj.name} / {issue.child}' if issue.child else issue.obj.name
                return action(root, name, partial(self.select, issue), issue=issue, height=54)
            self.list_rows(root, 'parts', range(len(self.rows)), max(1, int((ceiling-263-banner_height)//59)), draw)
            label = (self.selected.child or self.selected.obj.name) if self.selected else 'Select a part'
            root.label(text=f'World scale  ·  {label}', section=True)
            fields = root.row(gap=5)
            for axis, letter in enumerate('XYZ'):
                value = self.draft[axis] if self.selected else '—'
                if self.selected and value == format(self.selected.values[axis], '.9g'):
                    value = format(self.selected.values[axis], '.7g')
                field = action(fields, value, None, field=axis, axis_label=letter, width=120)
                field.enabled = self.selected is not None
            accept = action(fields, '', self.accept, outline='check', width=29, center=True,
                            accept=True, secondary=True, tip='Apply X, Y and Z to the selected part')
            accept.enabled = self.selected is not None
        root.separator()
        bar = root.row(equal=True)
        action(bar, 'Export anyway' if self.rows else 'EXPORT', self.apply, center=True,
               primary=not self.rows, secondary=bool(self.rows), accent=(.12,.57,.29,1),
               outline=None if self.rows else 'check', proceed=True,
               identifier=self.modal_owner.route, props=SimpleNamespace())
        action(bar, 'Cancel', self.finish, center=True, secondary=True)

    def paint_node(self, node, rect):
        issue = node.options.get('issue')
        if 'banner' in node.options:
            x,y,w,h = rect
            s = self.scale
            warning = node.options['warning']
            bg = (.13,.052,.014,1) if warning else (.025,.091,.055,1)
            accent = (1,.66,.22,1) if warning else (.47,.94,.64,1)
            paint.rounded(self.shader,x,y,w,h,7*s,bg)
            paint.rounded(self.shader,x,y+5*s,4*s,h-10*s,2*s,accent)
            left, top = x+16*s, y+h
            if warning:
                cy = top-20*s
                paint.polygon(self.shader,[(left,cy-7*s),(left+17*s,cy-7*s),(left+8.5*s,cy+8*s)],accent)
                paint.text('!',left+8.5*s,cy-5*s,13*s,bg,'CENTER')
            else:
                ui.draw_image(ui.outline_icon('check'),left,top-28*s,17*s,17*s,tint=accent)
            headline = node.options['text']
            blf.size(0,14*s)
            title_width = blf.dimensions(0,headline)[0]
            title_size = 14*s * min(1, (w-48*s)/max(1,title_width))
            paint.text(headline,left+24*s,top-24*s,title_size,accent)
            for index, line in enumerate(node.options['banner']):
                paint.text(line,left,top-(44+17*index)*s,13*s,(1,1,1,1))
        elif self.edit and self.edit['node'] is node:
            x,y,w,h = rect
            paint.rounded(self.shader,x,y,w,h,5*self.scale,ui.SURFACE)
            string_field.draw(self.edit,self.shader,self.scale,*rect)
        elif 'field' in node.options:
            x,y,w,h = rect
            s = self.scale
            enabled = node.can_click
            background = ui.HOVER if enabled and node is self.hover else ui.SURFACE
            paint.rounded(self.shader,x,y,w,h,5*s,background)
            baseline = y+h/2-4*s
            paint.text(node.options['axis_label'],x+6*s,baseline,12*s,ui.MUTED)
            value = ui.trim(node.options['text'],w-23*s,13*s)
            paint.text(value,x+18*s,baseline,13*s,ui.TEXT if enabled else ui.MUTED)
        elif issue:
            x,y,w,h = rect
            s = self.scale
            hot = node is self.hover or issue == self.selected
            paint.rounded(self.shader,x,y,w,h,6*s,ui.HOVER if hot else ui.SURFACE)
            previews = icons.get_asset_icons_pcoll()
            thumb = previews.get(issue.pid) if previews is not None else None
            if thumb:
                ui.draw_image(thumb.icon_id,x+5*s,y+2*s,40*s,40*s,preview=thumb)
            else:
                ui.draw_image(ui.outline_icon('box'),x+10*s,y+7*s,30*s,30*s)
            width = w-58*s
            paint.text(ui.trim(node.options['text'],width,14*s),x+51*s,y+35*s,14*s,ui.TEXT)
            paint.text(ui.trim(issue.pid,width,12*s),x+51*s,y+20*s,12*s,ui.MUTED)
            for i,(axis,value) in enumerate(zip('XYZ',issue.values)):
                paint.text(ui.trim(f'{axis}  {value:.7g}',width/3-2*s,12*s),
                           x+51*s+i*width/3,y+5*s,12*s,ui.TEXT)
        elif node.options.get('accept'):
            x,y,w,h = rect
            s = self.scale
            size = min(w-4*s,h-4*s,24*s)
            left,bottom = x+(w-size)/2,y+(h-size)/2
            paint.rounded(self.shader,left,bottom,size,size,4*s,ui.ACCENT if node.can_click else ui.EDGE)
            paint.rounded(self.shader,left+s,bottom+s,size-2*s,size-2*s,3*s,ui.SURFACE)
            ui.draw_image(ui.outline_icon('check'),left+3*s,bottom+3*s,size-6*s,size-6*s,
                          tint=ui.TEXT if node.can_click else ui.MUTED)
        else:
            super().paint_node(node,rect)

    def activate(self, node, context):
        field = node.options.get('field')
        if field is not None and node.can_click:
            value = self.draft[field]
            self.edit = dict(node=node, text=value, anchor=0, caret=len(value))
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        return super().activate(node, context)

    def edit_event(self, context, event):
        if event.value == 'PRESS':
            edit = self.edit
            if event.type == 'ESC':
                self.edit = None
            elif event.type in {'RET','NUMPAD_ENTER','TAB','LEFTMOUSE'}:
                axis = edit['node'].options['field']
                self.draft[axis] = edit['text'].strip()
                self.edit = None
                self.rebuild(context)
                if event.type == 'LEFTMOUSE':
                    return None
                if event.type == 'TAB':
                    following = (axis + (-1 if event.shift else 1)) % 3
                    target = next(n for n, _ in self.leaves if n.options.get('field') == following)
                    self.activate(target, context)
            else:
                string_field.handle_key(edit,context,event)
            self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def apply(self):
        op = self.modal_owner
        if self.destination(bpy.context) != self.target:
            self.problem = 'The save destination changed. Cancel and reopen export.'
            return
        fresh = list(export_scale.iter_issues(self.scene))
        if fresh != self.rows:
            self.refresh_rows()
            return
        kwargs = {'scale_reviewed': True}
        if op.route == 'bbe.optimizer_export':
            kwargs['pinned'] = op.pinned
        if op.route == 'bbe.corvette_export':
            kwargs['optimized'] = op.optimized
        resume = ui.operation(op.route)
        self.finish()
        result = resume('INVOKE_DEFAULT', **kwargs)
        self.result = {'CANCELLED'} if 'CANCELLED' in result else {'FINISHED'}


class BBE_OT_review_export_scale(bpy.types.Operator):
    bl_idname = 'bbe.review_export_scale'
    bl_label = 'Review part scale'
    bl_options = {'INTERNAL'}
    route: bpy.props.EnumProperty(items=[(k,k,'') for k in
        ('object.nms_export_base_to_save','bbe.corvette_export','bbe.optimizer_export')])
    pinned: bpy.props.BoolProperty()
    optimized: bpy.props.BoolProperty()

    def invoke(self, context, event):
        self._editor = ScaleReview(self, context)
        result = self._editor.invoke(context,event)
        if 'RUNNING_MODAL' in result:
            bpy.app.handlers.depsgraph_update_post.append(self._editor.changed)
        return result

    def modal(self, context, event):
        return self._editor.modal(context,event)

    def cancel(self, context):
        if not self._editor.closed:
            self._editor.finish()

