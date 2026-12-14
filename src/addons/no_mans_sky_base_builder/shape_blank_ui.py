"""Selection-driven Studio card for making a shell before its first fill."""
import math

import bpy
from mathutils import Matrix, Vector
from . import curve_tools, curve_widgets as widgets, shape_bend_ui, shape_blanks as blanks, shape_layout

def editing(context, obj):
    return (context.mode == 'OBJECT' and obj.bbe_shape.studio_tab in {'SHAPE', 'DEFORM'}
            and len(blanks.selected(context)) == 1)


def rect(context,available=None):
    if context.mode=='SCULPT':
        if available is None:
            available = blanks.visible(context)
        height = 161 if len(available)>1 else 125
    elif len(blanks.selected(context))>1:
        height = 162
    else:
        obj = blanks.active(context)
        height = 371 if obj and obj[blanks.BLANK]=='MERGED' else 336
    return shape_bend_ui.panel(context,height)


class BBE_OT_blank_move_card(bpy.types.Operator):
    bl_idname = 'bbe.blank_move_card'
    bl_label = 'Move Shape Studio'
    bl_options = {'INTERNAL','BLOCKING'}

    def invoke(self,context,event):
        x,y,w,h,s = rect(context)
        self.anchor = Vector((x,y+h))
        p = curve_tools.press_position(context,event)
        self.press = Vector((p.mouse_region_x,p.mouse_region_y))
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,context,event):
        key = context.area.as_pointer()
        if event.type in {'ESC','RIGHTMOUSE'}:
            shape_bend_ui._anchors[key] = self.anchor
            context.area.tag_redraw()
            return {'CANCELLED'}
        shape_bend_ui._anchors[key] = self.anchor + Vector((event.mouse_region_x,event.mouse_region_y))-self.press
        context.area.tag_redraw()
        return {'FINISHED'} if event.type=='LEFTMOUSE' and event.value=='RELEASE' else {'RUNNING_MODAL'}


class BBE_OT_blank_count(bpy.types.Operator):
    bl_idname = 'bbe.blank_count'
    bl_label = 'Target pieces'
    bl_description = 'Drag to adjust detail, or click the value to enter an approximate part count'
    bl_options = {'INTERNAL','UNDO','BLOCKING'}
    value:bpy.props.IntProperty(name='Target pieces',min=32,max=shape_layout.MAX_PARTS)
    track_y:bpy.props.FloatProperty(options={'HIDDEN','SKIP_SAVE'})

    def invoke(self,context,event):
        obj = blanks.active(context)
        if not obj:
            return {'CANCELLED'}
        x,y,w,h,s = rect(context)
        p = curve_tools.press_position(context,event)
        self.value = obj.bbe_shape.sculpt_count
        if p.mouse_region_y > self.track_y+20*s:
            return context.window_manager.invoke_props_dialog(self,width=240)
        self.obj = obj
        self.start = x+16*s
        self.span = w-32*s
        self.adjust(p.mouse_region_x)
        if event.type=='LEFTMOUSE' and event.value=='RELEASE':
            return {'FINISHED'}
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def execute(self,context):
        obj = blanks.active(context)
        if not obj:
            return {'CANCELLED'}
        obj.bbe_shape.sculpt_count = self.value
        return {'FINISHED'}

    def adjust(self,x):
        fraction = min(1.,max(0.,(x-self.start)/self.span))
        self.obj.bbe_shape.sculpt_count = round(32*(shape_layout.MAX_PARTS/32)**fraction)

    def modal(self,context,event):
        if event.type in {'ESC','RIGHTMOUSE'}:
            self.obj.bbe_shape.sculpt_count = self.value
            return {'CANCELLED'}
        if event.type=='MOUSEMOVE':
            self.adjust(event.mouse_region_x)
            context.area.tag_redraw()
        return {'FINISHED'} if event.type=='LEFTMOUSE' and event.value=='RELEASE' else {'RUNNING_MODAL'}


class BBE_OT_blank_part(bpy.types.Operator):
    bl_idname = 'bbe.blank_part'
    bl_label = 'Choose shell part'
    bl_description = 'Choose a native part for the exterior'
    bl_options = {'INTERNAL'}

    def invoke(self,context,event):
        x,y,w,h,s = rect(context)
        r = context.region
        return bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_blank_part',
                                       anchor_x=round(r.x+x+w+8*s),anchor_y=round(r.y+y+h))


class VIEW3D_PT_bbe_blank_part(bpy.types.Panel):
    bl_label = 'Choose shell part'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_ui_units_x = 19

    def draw(self,context):
        obj = blanks.active(context)
        if not obj:
            return
        col = self.layout.column(align=True)
        col.prop(obj.bbe_shape,'part_id',text='Object ID')
        col.separator()
        col.operator_context = 'INVOKE_DEFAULT'
        col.operator('bbe.shape_assets',text='Browse parts',icon='ASSET_MANAGER').blank = True
        for key,label in (('CUBEFLOOR','Cuboid room floor'),('BUILDFLATPANEL','Flat panel'),('STORAGEPANEL','Storage panel')):
            op = col.operator('bbe.apply_shape_pick',text=label)
            op.owner,op.part,op.prefab = obj.name,key,False


class BBE_OT_blank_merge_menu(bpy.types.Operator):
    bl_idname = 'bbe.blank_merge_menu'
    bl_label = 'Merge blanks'
    bl_description = 'Choose the blanks to combine into one sculptable shell'

    def invoke(self,context,event):
        bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_blank_merge',
                                anchor_x=event.mouse_x,anchor_y=event.mouse_y)
        return {'FINISHED'}

    def execute(self,context):
        return bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_blank_merge')


class VIEW3D_PT_bbe_blank_merge(bpy.types.Panel):
    bl_label = 'Merge blanks'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_ui_units_x = 22

    def draw(self,context):
        col = self.layout.column()
        selected = len(blanks.selected(context))
        total = len(blanks.visible(context))
        if total<2:
            col.label(text='You need at least two visible blanks.')
            col.operator_context = 'INVOKE_DEFAULT'
            col.operator('bbe.blank_menu',text='Add blank…',icon='ADD')
            return
        col.label(text='Overlap the blanks to make one sculptable surface.')
        if selected>1:
            col.operator('bbe.merge_blanks',text=f'Merge {selected} selected blanks',icon='AUTOMERGE_ON')
        if selected<total:
            col.operator('bbe.merge_blanks',text=f'Merge all visible blanks ({total})',icon='AUTOMERGE_ON').all_visible = True
        col.label(text='For a smaller set, Shift-click each blank first.')
        col.label(text='Restore inputs brings back the original blanks.')


class BBE_GGT_blank_studio(bpy.types.GizmoGroup):
    bl_idname = 'BBE_GGT_blank_studio'
    bl_label = 'Blank Shape Studio'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT','SHOW_MODAL_ALL'}
    button = curve_tools.BBE_GGT_curve_controls.button

    @classmethod
    def poll(cls,context):
        if context.mode not in {'OBJECT','SCULPT'} or shape_bend_ui.picking(context.area):
            return False
        obj = blanks.active(context)
        return obj is not None and not editing(context, obj)

    def setup(self,context):
        self.card = self.gizmos.new('BBE_GT_curve_widget')
        self.card.style = 'STUDIO_CARD'
        self.card.hide_select = True
        self.buttons = []
        self.button_ops = {}

    def draw_prepare(self,context):
        obj = blanks.active(context)
        if not obj:
            return
        widgets.update_theme(context)
        available = blanks.visible(context)
        x,y,w,h,s = rect(context,available)
        self.scale = s
        self.used_buttons = set()
        self.card.width,self.card.height,self.card.scale = w,h,s
        self.card.matrix_basis = Matrix.Translation((x,y,0))
        def widget(label,op,left,down,width,height=26,style='BUTTON',**props):
            return self.button(len(self.used_buttons),label,op,x+left*s,y+h-down*s,width*s,
                               props,style=style,height=height)

        total = len(available)
        header = widget('SHAPE STUDIO','bbe.blank_move_card',8,47,292,39,'SHAPE_HEADER')
        name = obj.name.removeprefix('Blank | ')[:28]
        if context.mode=='SCULPT':
            number = f' · {available.index(obj)+1} of {total}' if total>1 and obj in available else ''
            header.subtitle = f'Sculpting · {name}{number}'
            widget('Return to BBE','bbe.blank_sculpt_control',10,82,288,30,'PRIMARY',action='RETURN')
            if total>1:
                widget('‹ Previous blank','bbe.blank_sculpt_control',10,114,142,action='PREVIOUS')
                widget('Next blank ›','bbe.blank_sculpt_control',156,114,142,action='NEXT')
                hint = 'The brush edits the active blank only.'
                footer = 'Return to BBE to merge and sculpt them together.'
            else:
                hint = 'Use the brushes to shape this blank.'
                footer = 'Return to BBE keeps your sculpt edits.'
        else:
            count = len(blanks.selected(context))
            header.subtitle = f'Blanks · {count} of {total} selected · 0 parts' if count>1 else f'Blank · {name} · 0 parts'
            widget('+ Add blank','bbe.blank_menu',10,80,142)
            if count>1:
                widget('Merge & Sculpt','bbe.merge_blanks',156,80,142,sculpt=True,all_visible=False)
                widget(f'Merge {count} blanks','bbe.merge_blanks',10,116,142,30,'PRIMARY',sculpt=False,all_visible=False)
                hint = 'Overlap joints to make a continuous surface.'
                footer = 'Shift-click to add or remove a blank.'
            else:
                widget('Sculpt blank','bbe.sculpt_blank',156,80,142)
                widget('Merge blanks…','bbe.blank_merge_menu',10,116,142 if total>1 else 288,30,'PRIMARY')
                widget('Dimensions','bbe.shape_action',10,148,142,26,'STUDIO_LINK',action='SHAPE')
                widget('Deform','bbe.shape_action',156,148,142,26,'STUDIO_LINK',action='DEFORM')
                chosen = obj.bbe_shape
                widget(chosen.part_id,'bbe.blank_part',10,211,55,55,'ASSET_PREVIEW')
                widget(chosen.part_id,'bbe.blank_part',69,211,229,55,'STUDIO_PART')
                target = widget('Target pieces','bbe.blank_count',10,258,288,40,'SLIDER',track_y=y+h-258*s)
                target.value = f'{chosen.sculpt_count:,}'
                target.fraction = math.log(chosen.sculpt_count/32)/math.log(shape_layout.MAX_PARTS/32)
                if obj[blanks.BLANK]=='MERGED':
                    widget('Restore inputs','bbe.unmerge_blanks',10,293,124,28,'STUDIO_LINK')
                    widget('Populate shell','bbe.populate_blank',138,293,160,28,'PRIMARY')
                    widget('Smooth seams','bbe.blank_smooth_seams',10,328,288,28,'PRIMARY')
                else:
                    widget('Populate shell','bbe.populate_blank',10,293,288,28,'PRIMARY')
                hint = 'Shift-click blanks to merge a smaller set.' if total>1 else 'Add a blank to build a larger shape.'
                if obj[blanks.BLANK]=='MERGED':
                    hint = 'Smooth seams rebuilds the current sculpt.'
                footer = 'G move · R rotate · S scale · Shift+D copy'
            if total>1:
                widget(f'Select all {total} blanks','bbe.select_blanks',156,116,142,30)
        for i,g in enumerate(self.buttons):
            g.hide = i not in self.used_buttons
        self.card.children = tuple(self.buttons)
        self.card.lines = ((12*s,25*s,hint,widgets.TEXT),(12*s,10*s,footer,widgets.MUTED))


CLASSES = (BBE_OT_blank_move_card,BBE_OT_blank_count,BBE_OT_blank_part,
           VIEW3D_PT_bbe_blank_part,BBE_OT_blank_merge_menu,VIEW3D_PT_bbe_blank_merge,BBE_GGT_blank_studio)
