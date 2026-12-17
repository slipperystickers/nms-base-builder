"""Selection-driven Shape Studio. Idle viewports do no layout or deformation work."""
import math
import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.view3d_utils import (location_3d_to_region_2d, region_2d_to_location_3d,
                                   region_2d_to_vector_3d)
from mathutils.geometry import intersect_line_line
from mathutils import Matrix, Vector

from . import shape_blanks, shape_blank_edit, shape_blank_ui, shape_depopulate
from . import shape_repair_copies, shape_faces, shape_layers, shape_match, shape_pieces, shape_profile, shape_sculpt, shape_surface
from . import i18n, curve_tools, curve_widgets as widgets, shape_deform, shape_layout, shapes

_anchors={}
FACE_ROW_HEIGHT=44
LABELS={'layer_gap':'Layer gap','width':'Width','depth':'Depth','height':'Height','twist':'Twist','bend':'Bend',
        'pinch':'Pinch','bend_plane':'Bend plane','tip_offset':'Tip','size':'Piece scale','parent_size':'Overall scale',
        'sculpt_radius':'Brush radius','sculpt_strength':'Strength','sculpt_count':'Target pieces','edge_quality':'Edge detail','part_limit':'Part limit'}
for effect in ('pinch', 'bend', 'twist'):
    LABELS[effect + '_center'] = effect.title() + ' center'
for axis in 'xyz':
    LABELS['offset_'+axis]='Move '+axis.upper()
    LABELS['turn_'+axis]='Rotate '+axis.upper()


def cone_tip(root):
    s=root.bbe_shape
    return (s.dimension=='D3' and s.shell=='CONE' and
            not root.get('bbe_shape_mesh_tiles') and not root.get('bbe_shape_sculpt'))


def point_keys(s):
    return ['twist','bend','pinch', *('point_'+str(i) for i in range(len(s.deform_points)))]


def individual_controls(s):
    return bool(len(s.deform_points) or any(s.get('lock_'+k) for k in ('pinch','bend','twist')))


def point_for(s,key):
    return s.deform_points[int(key.split('_')[1])]


def point_label(s,key):
    if key=='depth' and s.dimension=='D2':return 'Height'
    if not key.startswith('point_'):
        return LABELS[key]
    point = point_for(s,key)
    index = int(key.split('_')[1])
    number = 2 + sum(p.effect == point.effect for p in list(s.deform_points)[:index])
    return f'{point.effect.title()} {number}' + (' center' if key.endswith('_center') else ' plane' if key.endswith('_plane') else '')


def locked(s,key):
    key = key.removesuffix('_center').removesuffix('_plane').removesuffix('_axis')
    return point_for(s,key).locked if key.startswith('point_') else s.get('lock_'+key,False)


def plane_label(s,key):
    effect = point_for(s,key).effect if key.startswith('point_') else key
    if effect=='pinch':
        return ('Both','XZ','YZ')[get(s,key+'_axis')]
    if effect=='bend':
        angle = get(s,key+'_plane')
        if abs(angle)<.001:return 'XZ'
        if abs(angle-90)<.001:return 'YZ'
        return f'{angle:.1f}°'
    return ''


def get(s,key):
    if key=='tip_offset':return Vector(s.tip_offset)
    if key.startswith('point_'):
        point = point_for(s,key)
        if key.endswith('_center'):return point.center
        if key.endswith('_axis'):return point.pinch_axis
        if key.endswith('_plane'):return math.degrees(point.plane)
        return math.degrees(point.strength) if point.effect=='bend' else point.strength*100
    if key.startswith(('turn_','offset_')):
        field,axis=key.split('_')
        value=getattr(s,field)['xyz'.index(axis)]
    else:
        value=getattr(s,key)
    if key.startswith('turn_') or key in {'twist','bend','bend_plane'}:return math.degrees(value)
    if key=='pinch':return value*100
    return value


def set_value(s,key,value):
    if key.startswith('point_'):
        point = point_for(s,key)
        if key.endswith('_center'):point.center = value
        elif key.endswith('_axis'):point.pinch_axis = int(value)
        elif key.endswith('_plane'):point.plane = math.radians(max(-180,min(180,value)))
        else:
            lo, hi = limits(s,key)
            value = max(lo,min(hi,value))
            point.strength = math.radians(value) if point.effect=='bend' else value/100
        return
    if key=='bend_plane':value=max(-180,min(180,value))
    if key.startswith('turn_') or key in {'twist','bend','bend_plane'}:value=math.radians(value)
    if key=='pinch':value/=100
    if key in {'part_limit','sculpt_count'}:value=round(value)
    if key.startswith(('turn_','offset_')):
        field,axis=key.split('_')
        getattr(s,field)['xyz'.index(axis)]=value
    else:
        setattr(s,key,value)


def limits(s,key):
    if key=='sculpt_count':return 32,4096
    if key=='sculpt_strength':return .01,1
    if key=='sculpt_radius':return .05,max(s.width,s.height,s.depth,s.sculpt_radius*1.25)
    if key=='layer_gap':return .05,20.
    if key=='edge_quality':return 0,100
    if key=='part_limit':return 1,shape_layout.MAX_PARTS
    if key.endswith('_center'):return 1,99
    if key.endswith('_plane'):return -180,180
    if key.startswith('point_'):key = point_for(s,key).effect
    if key=='bend':return -170,170
    if key=='twist' or key.startswith('turn_'):return -180,180
    if key=='pinch':return -100,90
    if key in {'parent_size','size'}:return .02,max(3,get(s,key)*1.5)
    if key.startswith('offset_'):
        span=max(2,s.width/2,abs(get(s,key))*1.5)
        return -span,span
    return .05,max(24,get(s,key)*1.65)


def difference(a,b):
    return (a-b).length if isinstance(a,Vector) else abs(a-b)


class Gesture:
    """Keep rest cells and hand edits fixed until release; update existing pieces in place."""
    def __init__(self,root,key):
        self.root=root
        self.key=key
        if locked(root.bbe_shape,key):
            raise ValueError('Unlock this point before editing it.')
        self.start=get(root.bbe_shape,key)
        self.final_frames=None
        self.blank = bool(root.get(shape_blanks.BLANK))
        if self.blank:
            if key == 'parent_size':
                self.initial_scale = root.scale.copy()
                if not self.start:
                    raise ValueError('Restore a nonzero Y scale before scaling this blank.')
            else:
                if not (key in {'width','height','depth','tip_offset'} or
                        key.startswith(('bend','twist','pinch','point_'))):
                    raise ValueError('This setting only applies to populated shapes.')
                self.mesh_edit = shape_blank_edit.MeshEdit(root)
            return
        if key.startswith('sculpt_'):return
        self.reposition=key!='parent_size' or shape_match.KEY in root or shape_layers.KEY in root
        if not self.reposition or key in {'edge_quality','part_limit'}:return
        import numpy as np
        self.pieces=shapes.shape_parts(root)
        if not self.pieces and root.get('bbe_shape_count')==0:return
        if not self.pieces:raise ValueError('This shape has no pieces.')
        s=root.bbe_shape
        planar='bbe_shape_planar_face' in root
        if planar:
            footprint=root['bbe_shape_planar_size']
            correction=shapes.decode(root['bbe_shape_planar_face'])
        else:footprint,correction=shapes.part_face(self.pieces[0],s.face,with_depth=True)
        self.surface=shape_deform.surface(root,s,footprint,correction,planar=planar)
        self.before=[p.matrix_basis.copy() for p in self.pieces]
        if len(self.surface.slots)!=len(self.pieces) or any(shapes.FRAME not in p for p in self.pieces):
            if s.dimension=='D3':
                raise ValueError('Pieces or layout changed. Choose Repopulate shape to restore missing pieces.')
            raise ValueError('Pieces or layout changed. Use Layout to refit this shape first.')
        self.deltas=np.array([np.asarray(shapes.decode(p[shapes.FRAME]).inverted_safe() @ old)
                              for p,old in zip(self.pieces,self.before)])
        if np.max(np.abs(self.deltas-np.eye(4)))<1e-6:self.deltas=None

    def preview(self,value):
        if self.blank:
            if self.key == 'parent_size':
                self.root.scale = self.initial_scale * (max(.001, value) / self.start)
                return
            try:
                set_value(self.root.bbe_shape,self.key,value)
                self.mesh_edit.preview()
            except (ValueError, RuntimeError):
                self.cancel()
                raise
            return
        set_value(self.root.bbe_shape,self.key,value)
        if self.key.startswith('sculpt_'):return
        if not self.reposition or self.key in {'edge_quality','part_limit'} or not self.pieces:return
        try:frames=self.surface.matrices(self.root.bbe_shape)
        except ValueError:
            self.cancel()
            raise
        display=frames if self.deltas is None else frames @ self.deltas
        for piece,matrix in zip(self.pieces,display.tolist()):
            piece.matrix_basis=Matrix(matrix)
        self.final_frames=frames

    def commit(self):
        if self.blank:
            if self.key != 'parent_size':
                try:self.mesh_edit.commit()
                except (ValueError, RuntimeError):
                    self.cancel()
                    raise
            return
        s=self.root.bbe_shape
        if self.key.startswith('sculpt_'):return
        if self.key in {'edge_quality','part_limit'}:
            if get(s,self.key)!=self.start:
                try:shapes.build(bpy.context,owner=self.root,reflow=True)
                except (ValueError,RuntimeError):
                    self.cancel()
                    raise
            return
        refit_size=self.key=='size' and s.fill_gaps and s.fit
        refit_bounds=self.key in {'width','depth','height'} and self.pieces and (
            self.surface.protected or 'bbe_shape_planar_face' in self.root or shape_layout.custom_ellipse(s))
        refit_turn=self.key=='turn_z' and shape_layout.pending_turn(self.root)
        refit_cone=(s.fill_gaps and s.fit and cone_tip(self.root) and
                    (self.key in {'tip_offset','width','depth','height'} or
                     self.key.startswith(('point_','twist','bend','pinch'))))
        if refit_turn or ((refit_size or refit_bounds or refit_cone) and difference(get(s,self.key),self.start)>1e-6):
            target=get(s,self.key)
            self.cancel()
            set_value(s,self.key,target)
            try:shapes.build(bpy.context,owner=self.root,reflow=True)
            except (ValueError,RuntimeError):
                set_value(s,self.key,self.start)
                raise
            return
        if self.final_frames is None:return
        for p,flat in zip(self.pieces,self.final_frames.reshape(-1,16).tolist()):
            p[shapes.FRAME]=flat
        self.root['bbe_shape_rest_dims']=self.surface.dims.tolist()

    def cancel(self):
        if self.blank and self.key == 'parent_size':
            self.root.scale = self.initial_scale
            return
        set_value(self.root.bbe_shape,self.key,self.start)
        if self.blank:
            self.mesh_edit.cancel()
            return
        if self.final_frames is not None:
            for piece,matrix in zip(self.pieces,self.before):piece.matrix_basis=matrix


def valid_root(context, *, parts_only=False, blank_home=False):
    from . import undo_guard
    if undo_guard.restoring or context.mode!='OBJECT':return None
    from . import shape_placement
    if shape_placement.busy(context.area):return None
    if not parts_only:
        obj = shape_blanks.active(context)
        if obj and (shape_blank_ui.editing(context, obj) or (blank_home and len(shape_blanks.selected(context)) == 1)):
            return obj
    return shapes.selected_root(context)


def fields(s):
    if s.studio_tab=='PROFILE':return ()
    if s.studio_tab=="SCULPT":return () if s.id_data.get('bbe_sculpt_pending') or not s.id_data.get(shape_surface.DRAFT) else ("sculpt_radius","sculpt_strength","sculpt_count")
    if s.studio_tab=='HOME':
        if s.dimension=='D2' and s.filled_2d and s.fit:
            return ('size','edge_quality','layer_gap') if shape_layers.KEY in s.id_data else ('size','edge_quality')
        return ('size',)
    if s.studio_tab=='DEFORM':
        if s.dimension=='D3' and s.plane_mode:return ()
        if individual_controls(s):
            key=s.active_point
            if locked(s,key):return ()
            if s.move_centers:return (key+'_center',)
            return (key,)
        if s.move_centers:return ('twist_center','bend_center','pinch_center')
        return ('twist','bend','pinch')
    if s.studio_tab=='PARTS':
        if shapes.native_pieces(bpy.context,s.id_data):return ()
        mode=s.piece_axes
        return ('size',)+tuple(mode+'_'+axis for axis in 'xyz')
    return ('width','depth')+(('height',) if s.dimension=='D3' else ())+('parent_size',)


def can_merge(root):
    s=root.bbe_shape
    return (s.dimension=='D2' and s.filled_2d and shape_layers.KEY not in root and shape_match.KEY not in root)


# Keep the original clip range per viewport. Only adjust it on explicit request.
_clip_ends = {}


def clip_action(context, root):
    if shape_layers.KEY not in root or not isinstance(context.space_data, bpy.types.SpaceView3D):
        return None
    space = context.space_data
    key = (context.screen.session_uid, space.as_pointer())
    if key in _clip_ends and space.clip_end == 1000.:
        return 'Restore Clip End'
    view = context.region_data or space.region_3d
    if (view.view_perspective == 'ORTHO' and space.clip_end > 4000.
            and space.clip_start < 1000. and view.view_distance < 500.):
        return 'Reduce flicker'
    return None


class BBE_OT_shape_depth_view(bpy.types.Operator):
    bl_idname='bbe.shape_depth_view'
    bl_label='Layer visibility'
    bl_description='Toggle Clip End between 1,000 m and its previous value in this viewport to reduce flicker on thin layers. Distant objects may be clipped'

    def execute(self,context):
        root=valid_root(context)
        if root is None or not clip_action(context,root):
            return {'CANCELLED'}
        space=context.space_data
        key=(context.screen.session_uid,space.as_pointer())
        if key in _clip_ends and space.clip_end==1000.:
            space.clip_end=_clip_ends.pop(key)
        else:
            _clip_ends[key]=space.clip_end
            space.clip_end=1000.
        context.area.tag_redraw()
        return {'FINISHED'}


def rect(context,root):
    s=context.preferences.system.ui_scale
    n=len(fields(root.bbe_shape))
    # Keep the complete editor in smaller viewports by scaling its contents together.
    settings=root.bbe_shape
    tab='SHAPE' if settings.studio_tab=='LAYOUT' else settings.studio_tab
    if tab=='PROFILE':n=1
    rows={'PROFILE':3,'HOME':6,'SCULPT':3,'SHAPE':2,'DEFORM':3 + int(individual_controls(settings)),'PARTS':3 if shapes.native_pieces(context,root) else 4}[tab]
    if tab=='DEFORM' and settings.dimension=='D3' and settings.plane_mode:rows+=2
    if tab=='SHAPE':rows+=len(dimension_options(settings))
    if tab=='HOME' and (settings.dimension=='D2' or settings.shell in shape_layout.FACETED):rows+=1
    if tab=='HOME' and settings.dimension=='D3':rows+=2
    if tab=='HOME' and shape_repair_copies.needs_repair(root):rows+=1
    if tab=='HOME' and (can_merge(root) or shape_profile.ellipse_layers(root) or clip_action(context,root)):rows+=1
    if tab=='PROFILE' and len(shape_profile.ellipse_layers(root))>1:rows+=1
    height=76+29*rows+43*n+((55-25)+(FACE_ROW_HEIGHT-25) if tab=='HOME' else 0)
    if root.get(shape_blanks.BLANK):
        from . import shape_bend_ui
        return shape_bend_ui.panel(context,height)
    region=context.region
    shelf=next((r for r in context.area.regions if r.type=='TOOLS' and r.width>1),None)
    margin=max(8,(shelf.x+shelf.width-region.x+8) if shelf else 8)
    ceiling=region.height-8
    for other in context.area.regions:
        if other.type in {'HEADER','TOOL_HEADER'} and other.height>1 and other.y>region.y+region.height/2:
            ceiling=min(ceiling,other.y-region.y-6)
    s=max(.25,min(s,(ceiling-6)/height,(region.width-margin-8)/308))
    w,h=308*s,height*s
    x,top=_anchors.get(context.area.as_pointer(),(margin+10*s,ceiling-45*s))
    left=max(margin,min(x,region.width-w-4))
    top=max(h+5,min(top,ceiling))
    return left,top-h,w,h,s


class BBE_OT_shape_card_move(bpy.types.Operator):
    bl_idname='bbe.shape_card_move'
    bl_label='Move Shape Studio'
    bl_options={'INTERNAL','BLOCKING'}
    def invoke(self,context,event):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        from . import shape_bend_ui
        self.anchors = shape_bend_ui._anchors if root.get(shape_blanks.BLANK) else _anchors
        x,y,w,h,s=rect(context,root)
        p=curve_tools.press_position(context,event)
        self.start=(x,y+h);self.press=(p.mouse_region_x,p.mouse_region_y)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}
    def modal(self,context,event):
        key=context.area.as_pointer()
        if event.type in {'ESC','RIGHTMOUSE'}:
            self.anchors[key]=self.start;context.area.tag_redraw();return {'CANCELLED'}
        self.anchors[key]=(self.start[0]+event.mouse_region_x-self.press[0],
                       self.start[1]+event.mouse_region_y-self.press[1])
        context.area.tag_redraw()
        return {'FINISHED'} if event.type=='LEFTMOUSE' and event.value=='RELEASE' else {'RUNNING_MODAL'}


class BBE_OT_shape_exact(bpy.types.Operator):
    bl_idname='bbe.shape_exact'
    bl_label='Exact Shape Value'
    bl_options={'UNDO'}
    field:StringProperty()
    value:FloatProperty(name='Value',precision=3)
    limit:IntProperty(name='Part limit',description='Maximum number of game parts for this 2D shape',min=1,max=shape_layout.MAX_PARTS)
    detail:FloatProperty(name='Edge detail',min=0,max=100,subtype='PERCENTAGE',precision=1)
    gap:FloatProperty(name='Layer gap (mm)',min=.05,max=20.,precision=2)
    def value_field(self):
        return {'part_limit':'limit','edge_quality':'detail','layer_gap':'gap'}.get(self.field,'value')
    def invoke(self,context,event):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        setattr(self,self.value_field(),get(root.bbe_shape,self.field))
        return context.window_manager.invoke_props_dialog(self,width=245)
    def draw(self,context):
        label=point_label(valid_root(context).bbe_shape,self.field)
        self.layout.prop(self,self.value_field(),text=label+' (mm)' if self.field=='layer_gap' else label)
    def execute(self,context):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        try:
            edit=Gesture(root,self.field);edit.preview(getattr(self,self.value_field()));edit.commit()
        except (ValueError,RuntimeError) as error:
            self.report({'ERROR'},str(error));return {'CANCELLED'}
        return {'FINISHED'}


class TipDrag:
    """Move the tip in its view plane, or along a local axis through the initial tip."""
    def __init__(self,context,root,press):
        import numpy as np
        self.region=context.region
        self.view=context.space_data.region_3d
        self.press=press
        self.axis=None
        s=root.bbe_shape
        local=shape_deform.map_points(np.array([[0.,0.,s.height/2]]),s)[0]
        self.origin=root.matrix_world @ Vector(local)
        self.axes=root.matrix_world.to_3x3()
        self.inverse=self.axes.inverted_safe()
        self.start=self.unproject(press)

    def hint(self,context):
        mode='view plane' if self.axis is None else 'local '+'XYZ'[self.axis]
        context.area.header_text_set(f'Drag Tip · {mode} · X/Y/Z toggle axis · Shift fine · Esc cancel')

    def unproject(self,xy):
        return region_2d_to_location_3d(self.region,self.view,xy,self.origin)

    def offset(self,xy):
        point=self.unproject(xy)
        if self.axis is None:
            return self.inverse @ (point-self.start)
        unit=self.axes.col[self.axis].normalized()
        def along_axis(pixel,position):
            ray=region_2d_to_vector_3d(self.region,self.view,pixel)
            if abs(unit.dot(ray))>.99:return None
            hit=intersect_line_line(self.origin,self.origin+unit,position,position+ray)
            return hit[0] if hit else None
        start=along_axis(self.press,self.start)
        end=along_axis(xy,point)
        if start is None or end is None:
            # Looking straight down the axis, use vertical mouse motion for depth.
            per_pixel=(self.unproject(self.press+Vector((0,1)))-self.start).length
            distance=(xy.y-self.press.y)*per_pixel
        else:
            distance=(end-start).dot(unit)
        delta=Vector()
        delta[self.axis]=distance/max(self.axes.col[self.axis].length,1e-8)
        return delta


class BBE_OT_shape_drag(bpy.types.Operator):
    bl_idname='bbe.shape_drag'
    bl_label='Reshape'
    bl_options={'UNDO','BLOCKING'}
    field:StringProperty()
    track_x:FloatProperty(options={'HIDDEN','SKIP_SAVE'})
    track_y:FloatProperty(options={'HIDDEN','SKIP_SAVE'})
    track_width:FloatProperty(options={'HIDDEN','SKIP_SAVE'})
    grip:BoolProperty(options={'HIDDEN','SKIP_SAVE'})
    @classmethod
    def description(cls,context,props):
        root=valid_root(context)
        if props.field=='tip_offset':
            return 'Drag the tip in the view plane. X, Y or Z constrains to a local axis. Shift for fine control. Esc cancels.'
        if props.field.endswith('_plane'):
            return 'Turn this bend around the shape in degrees. 0° bends toward X and 90° toward Y.'
        if props.field=='layer_gap':
            return 'Minimum gap between colours in millimetres. Increase if layers flicker. Curved edges lift only where needed'
        label='Height' if props.field=='depth' and root and root.bbe_shape.dimension=='D2' else LABELS.get(props.field,'Shape')
        return label+' · Drag to adjust. Shift for fine control. Click the number for exact entry.'
    def invoke(self,context,event):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        s = root.bbe_shape
        point_key = self.field.removesuffix('_center').removesuffix('_plane')
        if point_key.startswith('point_') or point_key in {'pinch','bend','twist'}:
            s.active_point = point_key
            if (s.dimension=='D3' and s.plane_mode and self.grip) or locked(s,point_key):
                context.area.tag_redraw()
                return {'FINISHED'}
        p=curve_tools.press_position(context,event)
        self.press=Vector((p.mouse_region_x,p.mouse_region_y))
        self.tip=None
        if self.field=='tip_offset':
            if not cone_tip(root) or not self.grip:return {'CANCELLED'}
            self.tip=TipDrag(context,root,self.press)
        scale=rect(context,root)[4]
        self.exact=(not self.grip and self.press.x>self.track_x+self.track_width-64*scale
                    and self.press.y>self.track_y+12*scale)
        self.timer=None
        if self.exact and event.type=='LEFTMOUSE' and event.value=='RELEASE':
            self.open_number(context,root)
            return {'CANCELLED'}
        self.edit_owner=root
        if not self.exact:
            try:self.edit=Gesture(root,self.field)
            except (ValueError,RuntimeError) as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            self.bounds=(0.,0.) if self.tip else limits(root.bbe_shape,self.field)
            self.track=not self.grip and abs(self.press.y-self.track_y)<=12*scale
            self.delta=Vector((1,0))
            self.rate=(self.bounds[1]-self.bounds[0])/max(100,self.track_width or 240*scale)
            if self.grip and self.field in ('width','depth','height'):
                axis=('width','depth','height').index(self.field)
                unit=Vector();unit[axis]=.5
                project=lambda co:location_3d_to_region_2d(context.region,context.space_data.region_3d,root.matrix_world @ co)
                a,b=project(Vector()),project(unit)
                if a is not None and b is not None and (b-a).length>1:
                    self.delta=(b-a).normalized();self.rate=1/(b-a).length
            if self.grip and self.field.endswith('_center'):
                s=root.bbe_shape
                axis=2 if s.dimension=='D3' else 1
                unit=Vector();unit[axis]=(s.height if axis==2 else s.depth)/100
                project=lambda co:location_3d_to_region_2d(context.region,context.space_data.region_3d,root.matrix_world @ co)
                a,b=project(Vector()),project(unit)
                self.delta=Vector((0,1))
                if a is not None and b is not None and (b-a).length>.05:
                    self.delta=(b-a).normalized();self.rate=1/(b-a).length
            self.pending=None;self.next_frame=0.
            self.timer=context.window_manager.event_timer_add(.025,window=context.window)
            if self.tip:self.tip.hint(context)
            if self.track:self.queue(event,p.mouse_region_x,p.mouse_region_y)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}
    def open_number(self,context,owner):
        win,area,region=context.window,context.area,context.region
        field=self.field
        def open_exact():
            if win not in tuple(bpy.context.window_manager.windows) or area not in tuple(win.screen.areas):return
            with bpy.context.temp_override(window=win,area=area,region=region):
                if valid_root(bpy.context)==owner:
                    bpy.ops.bbe.shape_exact('INVOKE_DEFAULT',field=field)
        bpy.app.timers.register(open_exact,first_interval=.01)

    def queue(self,event,x,y):
        if self.tip:
            delta=self.tip.offset(Vector((x,y)))
            self.pending=self.edit.start+delta*(.1 if event.shift else 1)
            return
        lo,hi=self.bounds
        if self.track and not event.shift:
            self.pending=lo+(hi-lo)*max(0,min(1,(x-self.track_x)/self.track_width))
        else:
            dx=(Vector((x,y))-self.press).dot(self.delta)
            self.pending=max(lo,min(hi,self.edit.start+dx*self.rate*(.1 if event.shift else 1)))
    def flush(self,force=False):
        if self.pending is None or (not force and time.perf_counter()<self.next_frame):return
        if difference(get(self.edit.root.bbe_shape,self.field),self.pending)<1e-6:
            self.pending=None
            return
        start=time.perf_counter()
        self.edit.preview(self.pending);self.pending=None
        self.next_frame=start+max(1/45,(time.perf_counter()-start)*1.8)
    def release(self,context):
        if self.tip:context.area.header_text_set(None)
        if self.timer:
            context.window_manager.event_timer_remove(self.timer);self.timer=None
        context.area.tag_redraw()
    def cancel(self,context):
        if not self.exact and hasattr(self,'edit'):self.edit.cancel()
        self.release(context)
    def modal(self,context,event):
        if event.type in {'ESC','RIGHTMOUSE'}:
            self.cancel(context);return {'CANCELLED'}
        if not self.exact:
            if self.tip and event.type in {'X','Y','Z'} and event.value=='PRESS' and not event.is_repeat:
                axis='XYZ'.index(event.type)
                self.tip.axis=None if self.tip.axis==axis else axis
                self.tip.hint(context)
                self.queue(event,event.mouse_region_x,event.mouse_region_y)
            elif event.type in {'MOUSEMOVE','INBETWEEN_MOUSEMOVE','LEFTMOUSE'}:
                self.queue(event,event.mouse_region_x,event.mouse_region_y)
            try:self.flush()
            except (ValueError, RuntimeError) as error:
                self.release(context);self.report({'WARNING'},str(error));return {'CANCELLED'}
            if self.tip or self.field=='edge_quality':context.area.tag_redraw()
        if event.type=='LEFTMOUSE' and event.value=='RELEASE':
            if self.exact:
                self.open_number(context,self.edit_owner)
                self.release(context)
                return {'CANCELLED'}
            else:
                try:
                    self.flush(True);self.edit.commit()
                except (ValueError,RuntimeError) as error:
                    self.release(context);self.report({'WARNING'},str(error));return {'CANCELLED'}
            self.release(context);return {'FINISHED'}
        return {'RUNNING_MODAL'}


class BBE_OT_shape_action(bpy.types.Operator):
    bl_idname='bbe.shape_action'
    bl_label='Shape Studio'
    bl_options={'UNDO'}
    action:StringProperty()
    @classmethod
    def description(cls,context,props):
        if props.action=='RESTORE_PIECES':
            return 'Restore all deleted pieces on this shape using its current part and layout. Omitted faces stay open'
        return cls.bl_label

    def execute(self,context):
        root=valid_root(context, blank_home=self.action in {'SHAPE','DEFORM'})
        if not root:return {'CANCELLED'}
        if root.get(shape_blanks.BLANK) and self.action not in {
                'SHAPE','DEFORM','HOME','MOVE','ROTATE','SCALE','RESET_TIP',
                'ADD_PINCH','ADD_BEND','PREVIOUS_POINT','NEXT_POINT','LOCK_POINT','REMOVE_POINT',
                'PICK_BEND','PICK_PINCH','PLANE_X','PLANE_Y','PLANE_BOTH','CENTERS','STRENGTH','PLANES'}:
            return {'CANCELLED'}
        s=root.bbe_shape
        if self.action=='PRESETS':
            bpy.ops.bbe.open_menu('INVOKE_DEFAULT',menu='NEW_SHAPE')
        elif self.action=='RESET_TIP':
            if not cone_tip(root):return {'CANCELLED'}
            try:
                edit=Gesture(root,'tip_offset')
                edit.preview(Vector())
                edit.commit()
            except (ValueError,RuntimeError) as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
        elif self.action in {'ADD_PINCH','ADD_BEND'}:
            effect = self.action[4:].lower()
            centers = sorted([0, 100, getattr(s,effect+'_center'),
                              *(p.center for p in s.deform_points if p.effect==effect)])
            lo,hi = max(zip(centers,centers[1:]),key=lambda pair:pair[1]-pair[0])
            point = s.deform_points.add()
            point.effect, point.center = effect, (lo+hi)/2
            s.active_point = 'point_'+str(len(s.deform_points)-1)
            s.move_centers = True
            s.plane_mode = False
        elif self.action in {'PREVIOUS_POINT','NEXT_POINT'}:
            keys = point_keys(s)
            step = 1 if self.action=='NEXT_POINT' else -1
            s.active_point = keys[(keys.index(s.active_point)+step)%len(keys)]
        elif self.action=='LOCK_POINT':
            key = s.active_point
            if key.startswith('point_'):point_for(s,key).locked = not locked(s,key)
            else:s['lock_'+key] = not locked(s,key)
        elif self.action=='REMOVE_POINT':
            key = s.active_point
            if not key.startswith('point_') or locked(s,key):return {'CANCELLED'}
            if get(s,key):
                try:
                    edit = Gesture(root,key)
                    edit.preview(0)
                    edit.commit()
                except (ValueError,RuntimeError) as error:
                    self.report({'WARNING'},str(error));return {'CANCELLED'}
            effect = point_for(s,key).effect
            s.deform_points.remove(int(key.split('_')[1]))
            s.active_point = effect
        elif self.action in {'PICK_BEND','PICK_PINCH'}:
            s.active_point=self.action[5:].lower()
        elif self.action.startswith('PLANE_'):
            key = s.active_point
            effect = point_for(s,key).effect if key.startswith('point_') else key
            if effect not in {'bend','pinch'} or locked(s,key):return {'CANCELLED'}
            field = key+('_plane' if effect=='bend' else '_axis')
            value = {'PLANE_X':0 if effect=='bend' else 1,'PLANE_Y':90 if effect=='bend' else 2,'PLANE_BOTH':0}[self.action]
            try:
                edit = Gesture(root,field)
                edit.preview(value)
                edit.commit()
            except (ValueError, RuntimeError) as error:
                self.report({'WARNING'},str(error))
                return {'CANCELLED'}
        elif self.action in {'CENTERS','STRENGTH','PLANES'}:
            s.plane_mode = self.action=='PLANES'
            if s.plane_mode and s.active_point=='twist':
                s.active_point='bend'
            s.move_centers = self.action == 'CENTERS'
        elif self.action.startswith('BRUSH_'):
            s.sculpt_brush=self.action[6:]
        elif self.action in {'MORE','FEWER'}:
            s.sculpt_detail=self.action
        elif self.action in {'PROFILE','SCULPT','HOME','SHAPE','DEFORM','PARTS','LAYOUT'}:
            if self.action=='SCULPT':
                try:shape_surface.begin(context,root)
                except (ValueError,RuntimeError) as error:
                    self.report({'WARNING'},str(error));return {'CANCELLED'}
            elif root.get(shape_surface.DRAFT):
                self.report({'INFO'},'Apply the tile preview or cancel sculpting before leaving this surface.')
                return {'CANCELLED'}
            was_native=shapes.native_pieces(context,root)
            s.studio_tab='SHAPE' if self.action=='LAYOUT' else self.action
            if was_native or shapes.native_pieces(context,root):shapes.choose(context,[root])
        elif self.action=='NATIVE':
            prefs=context.preferences.addons[__package__].preferences
            prefs.shape_use_blender_tools=not prefs.shape_use_blender_tools
            shapes.choose(context,[root])
            try:
                saved=bpy.ops.wm.save_userpref()
            except RuntimeError:
                saved={'CANCELLED'}
            if 'FINISHED' not in saved:
                self.report({'WARNING'},'Tool choice applied for this session. Blender could not save preferences.')
        elif self.action=='SEPARATE_COPIES':
            try:
                owners=shape_repair_copies.repair(root,context.active_object)
            except ValueError as error:
                self.report({'WARNING'},str(error))
                return {'CANCELLED'}
            shapes.choose(context,[owners[0]])
            self.report({'INFO'},f'Separated {len(owners)} shapes. Each can now be edited independently.')
            return {'FINISHED'}
        elif self.action=='ALL_PARTS':shapes.choose(context,[root])
        elif self.action=='WHOLE':shapes.choose(context,[root,*shapes.shape_parts(root)])
        elif self.action=='RESTORE_PIECES':
            if s.dimension=='D3' or root.get(shape_pieces.KEY):
                try:
                    added=shapes.repopulate(context,root)
                except (ValueError,RuntimeError) as error:
                    self.report({'WARNING'},str(error))
                    return {'CANCELLED'}
                total=root['bbe_shape_count']
                self.report({'INFO'},f'Repopulated shape · {added} added · {total} pieces total' if added
                            else f'Shape complete · {total} pieces')
        elif self.action in {'offset','turn'}:s.piece_axes=self.action
        elif self.action=='DONE':shapes.choose(context,[])
        elif self.action in {'MOVE','ROTATE','SCALE'}:
            shapes.choose(context,[root])
            op={'MOVE':bpy.ops.transform.translate,'ROTATE':bpy.ops.transform.rotate,
                'SCALE':bpy.ops.transform.resize}[self.action]
            op('INVOKE_DEFAULT')
        if context.area:context.area.tag_redraw()
        return {'FINISHED'}


class BBE_OT_shape_part_id(bpy.types.Operator):
    bl_idname='bbe.shape_part_id'
    bl_label='Choose shape part'
    bl_options={'UNDO'}
    part:StringProperty(name='Object ID',options={'SKIP_SAVE'})
    def invoke(self,context,event):
        root=valid_root(context,parts_only=True)
        if not root:return {'CANCELLED'}
        # The update callback ignores the ID already applied to this shape.
        context.window_manager.bbe_shape_part_input='' if root.bbe_shape.tile_source else root.bbe_shape.part_id
        x,y,width,height,scale=rect(context,root)
        region=context.region
        right=x+width+8*scale
        picker_width=310*max(.65,context.preferences.system.ui_scale*.88)
        sidebar=next((p for p in context.area.regions if p.type=='UI' and p.width>1),None)
        if right+picker_width>(sidebar.x-region.x if sidebar else region.width) and x>=picker_width:
            right=x-picker_width-8*scale
        bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_shape_part_picker',
                                anchor_x=round(region.x+right),anchor_y=round(region.y+y+height))
        return {'FINISHED'}
    def execute(self,context):
        root=valid_root(context,parts_only=True)
        if not root:return {'CANCELLED'}
        part=self.part if self.properties.is_property_set('part') else context.window_manager.bbe_shape_part_input
        try:shapes.replace_part(context,root,part)
        except (RuntimeError,ValueError) as exc:
            self.report({'WARNING'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class VIEW3D_PT_bbe_shape_part_picker(bpy.types.Panel):
    bl_label='Choose shape part'
    bl_space_type='VIEW_3D'
    bl_region_type='WINDOW'
    bl_ui_units_x=19
    def draw(self,context):
        col=self.layout.column(align=True)
        col.prop(context.window_manager,'bbe_shape_part_input',text='Object ID')
        col.separator()
        col.operator_context='INVOKE_DEFAULT'
        col.operator('bbe.shape_dropper',text='Pick part, group or prefab in viewport',icon='EYEDROPPER')
        col.operator('bbe.shape_assets',text='Browse parts and prefabs',icon='EYEDROPPER')


class BBE_OT_shape_layout(bpy.types.Operator):
    bl_idname='bbe.shape_layout'
    bl_label='Piece Layout'
    bl_description='Change the number, fit or facing of pieces'
    bl_options={'UNDO'}
    detail:IntProperty(name='Detail',min=1,max=16)
    sides:IntProperty(name='Sides',min=3,max=128)
    fit:BoolProperty(name='Fitted scaling')
    flat:BoolProperty(name='Lay border flat')
    tube_ratio:FloatProperty(name='Tube radius',min=.05,max=.48)
    pole_taper:FloatProperty(name='Pole taper',min=0,max=1,subtype='FACTOR')
    face:EnumProperty(name='Outside face',items=[(k,k.title(),'') for k in ('AUTO','+X','-X','+Y','-Y','+Z','-Z')])
    def keys(self,s):
        if s.id_data.get(shape_blanks.BLANK):return shape_blank_edit.options(s)
        kind=s.outline if s.dimension=='D2' else s.shell
        keys=['detail','fit']
        if s.dimension=='D2' and not s.filled_2d:keys.append('flat')
        if kind in {'POLYGON','PRISM'}:keys.insert(0,'sides')
        if kind=='TORUS':keys.append('tube_ratio')
        if kind in shape_layout.POLAR:keys.append('pole_taper')
        return keys
    def invoke(self,context,event):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        for k in self.keys(root.bbe_shape):setattr(self,k,getattr(root.bbe_shape,k))
        return context.window_manager.invoke_props_dialog(self,width=280)
    def draw(self,context):
        root=valid_root(context)
        if root:
            for k in self.keys(root.bbe_shape):
                if k!='detail':self.layout.prop(self,k)
    def execute(self,context):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        s=root.bbe_shape
        if root.get(shape_blanks.BLANK):
            for key in self.keys(s):
                if self.properties.is_property_set(key):
                    try:shape_blank_edit.change_option(root,key,getattr(self,key))
                    except (ValueError,RuntimeError) as error:
                        self.report({'WARNING'},str(error));return {'CANCELLED'}
            return {'FINISHED'}
        original={k:getattr(s,k) for k in self.keys(s)}
        for k in original:
            if self.properties.is_property_set(k):setattr(s,k,getattr(self,k))
        try:shapes.build(context,owner=root,reflow=True)
        except (RuntimeError,ValueError) as exc:
            for k,v in original.items():setattr(s,k,v)
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


LAYOUT_LABELS={'sides':'Sides','detail':'Detail','flat':'Flat border','fit':'Fitted scaling',
               'face':'Outside face','tube_ratio':'Tube radius','pole_taper':'Pole taper'}


def layout_rows(s):
    kind=s.outline if s.dimension=='D2' else s.shell
    keys=['detail','fit','face']
    if s.dimension=='D2' and not s.filled_2d:keys.append('flat')
    if kind in {'POLYGON','PRISM'}:keys.insert(0,'sides')
    if kind=='TORUS':keys.append('tube_ratio')
    if s.fit and kind in shape_layout.POLAR:keys.append('pole_taper')
    return keys


def needs_first_fill(root):
    # A saved pre-fill shape may already have its individual pieces shrunk.
    s=root.bbe_shape
    return shape_layout.pending_turn(root) or shape_deform.needs_cone_fill(root) or (
        s.fill_gaps and s.fit and 'bbe_shape_fill_scale' not in root and abs(s.size-1)>.00001)


def dimension_options(s):
    if s.id_data.get(shape_blanks.BLANK):return shape_blank_edit.options(s)
    return [key for key in layout_rows(s) if key not in {'detail','face'} and not (key=='fit' and s.fill_gaps and s.fit)]


class BBE_OT_shape_option(bpy.types.Operator):
    bl_idname='bbe.shape_option'
    bl_label='Change Piece Layout'
    bl_options={'UNDO'}
    field:StringProperty()
    step:IntProperty(options={'SKIP_SAVE'})
    @classmethod
    def description(cls,context,props):
        if props.field=='face':return 'Previous outside face' if props.step<0 else 'Next outside face'
        if props.field=='filled_2d':return 'Build the perimeter or cover the whole plane with the selected part'
        if props.field=='preserve_edges':return 'Fit parts inside the shell edges. Switch off for the overlapping layout'
        if props.field=='fill_gaps':
            root=valid_root(context)
            if root and shape_deform.needs_cone_fill(root):
                return 'Apply the current bends and refill the cone wall'
            if root and cone_tip(root):
                return 'Refit the walls on release after bending, dragging the tip, or changing piece size or rotation'
            if root and shape_layout.pending_turn(root):
                return 'Refill this shape using the current piece rotation'
            return 'Refill on release after resizing pieces or rotating them around local Z on a 3D shell. Switch off to keep the current layout'
        return cls.bl_label
    def invoke(self,context,event):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        if self.field=='face' and self.step==0:
            bpy.ops.bbe.shape_faces('INVOKE_DEFAULT',part_face=True)
            return {'FINISHED'}
        if self.step==0:
            bpy.ops.bbe.shape_layout('INVOKE_DEFAULT')
            return {'FINISHED'}
        return self.execute(context)
    def execute(self,context):
        root=valid_root(context)
        if not root:return {'CANCELLED'}
        s=root.bbe_shape;k=self.field
        if root.get(shape_blanks.BLANK):
            if k not in shape_blank_edit.options(s):return {'CANCELLED'}
            value = getattr(s,k) + self.step * (1 if k=='sides' else .05)
            try:shape_blank_edit.change_option(root,k,value)
            except (ValueError,RuntimeError) as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            return {'FINISHED'}
        if k in {'filled_2d','preserve_edges'}:
            if k=='filled_2d' and s.dimension!='D2' or k=='preserve_edges' and (s.dimension!='D3' or s.shell not in shape_layout.FACETED):
                return {'CANCELLED'}
            old,old_fit=getattr(s,k),s.fit
            value=self.step>0 if k=='filled_2d' else not (old and s.fit)
            if k=='preserve_edges' and value:s.fit=True
            if value==old and s.fit==old_fit:return {'FINISHED'}
            setattr(s,k,value)
            try:shapes.build(context,owner=root,reflow=True)
            except (ValueError,RuntimeError) as error:
                setattr(s,k,old);s.fit=old_fit
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            return {'FINISHED'}
        if k=='fill_gaps':
            old_fill,old_fit=s.fill_gaps,s.fit
            s.fill_gaps=needs_first_fill(root) or not (old_fill and old_fit)
            if s.fill_gaps:s.fit=True
            try:shapes.build(context,owner=root,reflow=True)
            except (ValueError,RuntimeError) as error:
                s.fill_gaps,s.fit=old_fill,old_fit
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            return {'FINISHED'}
        if k not in layout_rows(s):return {'CANCELLED'}
        old=getattr(s,k)
        if k=='face':
            index=shapes.PART_FACES.index(shapes.resolved_part_face(root))
            face=shapes.PART_FACES[(index+self.step)%6]
            try:shapes.apply_part_face(context,root,face)
            except (ValueError,RuntimeError) as exc:
                self.report({'WARNING'},str(exc));return {'CANCELLED'}
            return {'FINISHED'}
        elif k in {'flat','fit'}:value=not old
        else:value=old+self.step*(1 if k in {'sides','detail'} else .05)
        setattr(s,k,value)
        if getattr(s,k)==old:return {'FINISHED'}
        try:shapes.build(context,owner=root,reflow=k in {'detail','fit'})
        except (ValueError,RuntimeError) as error:
            setattr(s,k,old);self.report({'WARNING'},str(error));return {'CANCELLED'}
        return {'FINISHED'}


class BBE_GT_shape_grip(bpy.types.Gizmo):
    bl_idname='BBE_GT_shape_grip'
    __slots__=('label','scale','shader','tip')
    def setup(self):
        import gpu
        self.shader=gpu.shader.from_builtin('UNIFORM_COLOR')
        self.scale=1.;self.label='';self.tip=False
    def draw(self,context):
        x,y=self.matrix_basis.translation[:2];s=self.scale
        accent=(1.,.70,.22,1.) if self.tip else widgets.CYAN
        color=widgets.TEXT if self.is_highlight or self.is_modal else accent
        with widgets.canvas(context):
            radius=(9 if self.tip else 6)*s
            widgets.disc(self.shader,x,y,radius+2*s,widgets.INK)
            widgets.disc(self.shader,x,y,radius,color)
            widgets.disc(self.shader,x,y,radius*.5,widgets.HEADER)
            import blf
            blf.size(0,11*s)
            width=blf.dimensions(0,self.label)[0]+10*s
            left=x+radius+3*s
            widgets.rounded(self.shader,left,y-9*s,width,18*s,5*s,widgets.INK)
            widgets.text(i18n.interface(self.label),left+5*s,y-4*s,11*s,widgets.TEXT)
    def draw_select(self,context,select_id):pass
    def test_select(self,context,location):
        return 0 if (Vector(location)-self.matrix_basis.translation.xy).length<(14 if self.tip else 11)*self.scale else -1


class BBE_GGT_shape_studio(bpy.types.GizmoGroup):
    bl_idname='BBE_GGT_shape_studio'
    bl_label='Shape Studio'
    bl_space_type='VIEW_3D'
    bl_region_type='WINDOW'
    bl_options={'PERSISTENT','SHOW_MODAL_ALL'}
    # Share the widget pool and binding logic with Curve Studio.
    button=curve_tools.BBE_GGT_curve_controls.button
    @classmethod
    def poll(cls,context):
        from . import shape_bend_ui
        return not shape_bend_ui.picking(context.area) and valid_root(context) is not None
    def setup(self,context):
        self.brush=self.gizmos.new('BBE_GT_shape_brush')
        self.brush.target_set_operator('bbe.shape_stroke')
        self.card=self.gizmos.new('BBE_GT_curve_widget')
        self.card.style='STUDIO_CARD';self.card.hide_select=True
        self.buttons=[];self.button_ops={};self.grips=[]
        for _ in range(3):
            g=self.gizmos.new('BBE_GT_shape_grip')
            op=g.target_set_operator('bbe.shape_drag');op.grip=True
            self.grips.append((g,op))
    def draw_prepare(self,context):
        root=valid_root(context)
        if not root:return
        s=root.bbe_shape
        widgets.update_theme(context)
        x,y,w,h,scale=rect(context,root);self.scale=scale
        self.used_buttons=set()
        self.card.matrix_basis=Matrix.Translation((x,y,0))
        self.card.width=w;self.card.height=h;self.card.scale=scale
        idx=0;top=y+h-8*scale
        def row(items,height=25,widths=None):
            nonlocal idx,top
            top-=height*scale
            gap=4*scale;left=x+10*scale;size=(w-20*scale-gap*(len(items)-1))/len(items)
            result=[]
            for i,(label,op,props,style) in enumerate(items):
                cell=widths[i]*scale if widths else size
                g=self.button(idx,label,op,left,top,cell,props,style=style,height=height)
                result.append(g);idx+=1;left+=cell+gap
            top-=4*scale
            return result
        def action(label,key,selected=False):
            return label,'bbe.shape_action',{'action':key},'STUDIO_ACTIVE' if selected or key=='DONE' else 'STUDIO_LINK'
        tab='SHAPE' if s.studio_tab=='LAYOUT' else s.studio_tab
        native=shapes.native_pieces(context,root)
        header=row([('SHAPE STUDIO','bbe.shape_card_move',{},'SHAPE_HEADER')],39)[0]
        from_blank = bool(root.get(shape_blanks.SOURCES) and root.get(shape_surface.KEY))
        title='Sculpted shell' if from_blank else shape_layout.LABELS.get(root.get('bbe_shape_kind'),root.name)
        if root.get(shape_blanks.BLANK):title=root.name.removeprefix('Blank | ')[:28]
        pending=root.get('bbe_sculpt_pending')
        self.brush.hide=tab!='SCULPT' or bool(pending) or not root.get(shape_surface.DRAFT)
        page={'PROFILE':'Edit outline','SCULPT':'Sculpt','HOME':'','SHAPE':'Dimensions','DEFORM':'Deform','PARTS':'Pieces','LAYOUT':'Dimensions'}[tab]
        header.subtitle=' · '.join(filter(None,(i18n.interface(page), i18n.interface(title), i18n.interface("{count} parts").format(count=root.get("bbe_shape_count", 0)*(s.tile_source.get('part_count',1) if s.tile_source else 1)))))
        if tab=='HOME' and shape_layers.KEY in root:
            header.subtitle+=' · '+i18n.interface('Merged')
        if tab=='HOME' and shape_match.KEY in root:
            header.subtitle+=' · '+i18n.interface('Matched')
        if tab=='SCULPT':
            import json
            header.subtitle=(f'Tile preview · {json.loads(pending)["count"]} pieces' if pending else 'Sculpt surface · tiles generated on preview')
        if tab=='HOME':
            part=(s.tile_source['bbe_tile_label'] if s.tile_source else s.part_id,'bbe.shape_part_id',{},'STUDIO_PART')
            thumb=((s.tile_source['bbe_tile_kind'],'bbe.shape_part_id',{},'BUTTON') if s.tile_source
                   else (s.part_id,'bbe.shape_part_id',{},'ASSET_PREVIEW'))
            if s.dimension=='D3' and not from_blank:
                tile=row([thumb,part,('Populate shell faces','bbe.shape_faces',{'part_face':False},'FACE_PREVIEW')],55,(55,107,118))[2]
                tile.subtitle=s.shell
            else:row([thumb,part],55,(55,229))
            previous,picker,following=row([
                ('Previous outside face','bbe.shape_option',{'field':'face','step':-1},'FACE_STEP'),
                ('Pick outside face','bbe.shape_faces',{'part_face':True},'PART_FACE'),
                ('Next outside face','bbe.shape_option',{'field':'face','step':1},'FACE_STEP'),
            ],FACE_ROW_HEIGHT,(48,184,48))
            previous.value='LEFT'
            following.value='RIGHT'
            picker.value=i18n.interface('Part orientation')+'   '+shapes.resolved_part_face(root)
            if s.dimension=='D2':
                mode=[(label,'bbe.shape_option',{'field':'filled_2d','step':step},
                      'STUDIO_ACTIVE' if s.filled_2d==(step>0) else 'STUDIO_LINK')
                     for label,step in (('Outline',-1),('Fill',1))]
                budget=(i18n.interface('Part limit')+f'   {s.part_limit}','bbe.shape_exact',{'field':'part_limit'},'PRIMARY')
                if shape_layers.KEY in root:row([budget])
                else:row([*mode,budget],widths=(80,75,125))
            elif s.shell in shape_layout.FACETED:
                switch=row([('Preserve edges','bbe.shape_option',{'field':'preserve_edges','step':1},'SWITCH')])[0]
                switch.enabled=s.preserve_edges and s.fit
                switch.value='On' if switch.enabled else 'Off'
        if tab=='SCULPT':
            if not root.get(shape_surface.DRAFT):
                row([('Start surface sculpt','bbe.sculpt_surface',{'action':'BEGIN'},'PRIMARY')])
            elif not pending:
                for keys in (('GRAB','PINCH','SMOOTH'),('EXPAND','SHRINK')):
                    row([action(k.title(),'BRUSH_'+k,s.sculpt_brush==k) for k in keys])
            else:
                row([('Keep sculpting','bbe.sculpt_surface',{'action':'RESUME'},'STUDIO_LINK')])
        if tab=='PROFILE':
            shape_profile.controls(row,root)
        if tab=='DEFORM':
            key = s.active_point
            controls=[('+ Pinch','bbe.shape_action',{'action':'ADD_PINCH'},'BUTTON'),
                      ('+ Bend','bbe.shape_action',{'action':'ADD_BEND'},'BUTTON')]
            if key.startswith('point_') and not locked(s,key):
                controls.append(action('Remove point','REMOVE_POINT'))
            row(controls)
            if individual_controls(s):
                lock_label = ('Unlock ' if locked(s,key) else 'Lock ') + point_label(s,key)
                row([action('Previous','PREVIOUS_POINT'),action(lock_label,'LOCK_POINT',locked(s,key)),
                     action('Next','NEXT_POINT')],widths=(70,134,76))
            planes = s.dimension=='D3' and s.plane_mode
            modes = [action('Strength','STRENGTH',not planes and not s.move_centers),
                     action('Centers','CENTERS',s.move_centers)]
            if s.dimension=='D3':modes.append(action('Planes','PLANES',planes))
            row(modes)
            if planes:
                effect = point_for(s,key).effect if key.startswith('point_') else key
                if not individual_controls(s):
                    row([action('Bend','PICK_BEND',effect=='bend'),
                         action('Pinch','PICK_PINCH',effect=='pinch')])
                label = plane_label(s,key)
                if label and not locked(s,key):
                    choices = [action('XZ','PLANE_X',label=='XZ'),action('YZ','PLANE_Y',label=='YZ')]
                    choices.append(action('Both','PLANE_BOTH',label=='Both') if effect=='pinch' else
                                   (f'{get(s,key+"_plane"):.1f}°','bbe.shape_exact',{'field':key+'_plane'},'BUTTON'))
                    row(choices)
        if tab=='PARTS':
            switch=row([('Use Blender Tools','bbe.shape_action',{'action':'NATIVE'},'SWITCH')])[0]
            switch.enabled=native;switch.value='On' if native else 'Off'
            if native:row([action('Select all pieces','ALL_PARTS')])
            else:row([action('Move pieces','offset',s.piece_axes=='offset'),action('Rotate pieces','turn',s.piece_axes=='turn')])
        for field in fields(s):
            value=get(s,field);lo,hi=limits(s,field)
            top-=40*scale;left=x+12*scale;ww=w-24*scale
            g=self.button(idx,point_label(s,field),'bbe.shape_drag',left,top,ww,
                {'field':field,'track_x':left+6*scale,'track_width':ww-12*scale,'track_y':top+10*scale,'grip':False},
                style='SLIDER',height=40)
            # Gizmos otherwise inherit the last invocation's unset default after a grip drag.
            self.button_ops[idx][1].grip=False
            unit_field = point_for(s,field).effect if field.startswith('point_') and not field.endswith('_center') else field
            g.value=(f'{value:.2f} mm' if field=='layer_gap' else f'{value:.0f}' if field=='sculpt_count' else f'{value:.1f}°' if unit_field in {'twist','bend','bend_plane'} or field.startswith('turn_')
                     else f'{value:.0f}%' if unit_field=='pinch' or field.endswith('_center') else f'{value:.1f}%' if field=='edge_quality' else f'{value:.2f}')
            g.fraction=max(0,min(1,(value-lo)/(hi-lo)))
            idx+=1;top-=3*scale
        if tab=='SHAPE':
            for key in dimension_options(s):
                label=LAYOUT_LABELS[key]
                value=getattr(s,key)
                def option(text,step,style='BUTTON'):
                    return text,'bbe.shape_option',{'field':key,'step':step},style
                if key in {'flat','fit'}:
                    row([option(i18n.interface(label)+'   '+i18n.interface('On' if value else 'Off'),1,'PRIMARY' if value else 'BUTTON')])
                else:
                    number=str(value) if key in {'sides','detail'} else f'{value:.0%}'
                    row([option('−',-1),option(i18n.interface(label)+'  '+number,0),option('+',1)])
        if tab in {'HOME','PARTS'} and not native:
            filled=s.fill_gaps and s.fit
            switch=row([('Fill gaps','bbe.shape_option',{'field':'fill_gaps','step':1},'SWITCH')])[0]
            pending=needs_first_fill(root)
            switch.enabled=filled and not pending
            switch.value='Apply' if pending else 'On' if filled else 'Off'
        openings=bool(root.get(shape_pieces.KEY))
        depopulate=('Depopulate…','bbe.depopulate_shape',{},'BUTTON')
        repopulate=('Repopulate shape','bbe.shape_action',{'action':'RESTORE_PIECES'},'PRIMARY' if openings else 'BUTTON')
        if tab=='HOME':
            selection=[action('Select whole shape','WHOLE')]
            if s.dimension=='D2' and openings:selection.append(action('Restore pieces','RESTORE_PIECES'))
            if s.dimension=='D2' and shape_match.KEY in root:
                selection.append(('Flatten','bbe.match_curve',{'flatten':True},'STUDIO_LINK'))
            if shape_repair_copies.needs_repair(root):
                row([('Separate Copies','bbe.shape_action',{'action':'SEPARATE_COPIES'},'PRIMARY')])
            row(selection)
            if s.dimension=='D3':
                row([depopulate,repopulate])
                row([('Surface Grid','bbe.bend_existing_parts',{},'PRIMARY'),
                     ('Add blank…','bbe.blank_menu',{},'BUTTON')])
            if s.dimension=='D2':
                tools=[]
                if shape_profile.ellipse_layers(root):
                    tools.append(('Edit Outline','bbe.shape_action',{'action':'PROFILE'},'BUTTON'))
                if can_merge(root):
                    tools.append(('Merge Shapes','bbe.merge_shapes',{},'BUTTON'))
                clip=clip_action(context,root)
                if clip:tools.append((clip,'bbe.shape_depth_view',{},'BUTTON'))
                if tools:row(tools)
            row([action('Dimensions','SHAPE'),action('Deform','DEFORM'),action('Pieces','PARTS')])
            bottom=[action('New shape…','PRESETS')]
            if s.dimension=='D3':bottom.append(action('Sculpt','SCULPT'))
            else:bottom.append(('Match Curve','bbe.match_curve',{'flatten':False},'PRIMARY'))
            row([*bottom,action('Done','DONE')],widths=(108,99,73) if s.dimension=='D2' else None)
        else:
            if tab=='SHAPE':
                scale_button=(('Scale','bbe.shape_exact',{'field':'parent_size'},'STUDIO_LINK')
                              if shape_match.KEY in root else action('Scale','SCALE'))
                row([action('Move shape','MOVE'),action('Rotate','ROTATE'),scale_button],widths=(112,86,82))
            back=[action('‹  Home','HOME')]
            if tab=='PARTS' and s.dimension=='D3':
                back.extend((depopulate,('Repopulate', *repopulate[1:])))
            if tab=='DEFORM' and cone_tip(root) and any(s.tip_offset):back.append(action('Reset tip','RESET_TIP'))
            if tab=='SCULPT' and root.get(shape_surface.DRAFT):
                back=[('Cancel','bbe.sculpt_surface',{'action':'CANCEL'},'STUDIO_LINK'),
                      ('Apply tiles' if pending else 'Preview tiles','bbe.sculpt_surface',{'action':'APPLY' if pending else 'PREVIEW'},'PRIMARY')]
            elif tab=='SHAPE' and (root.get(shape_sculpt.KEY) or root.get(shape_surface.KEY)):
                back.insert(0,('Reset sculpt…','bbe.shape_sculpt_reset',{},'STUDIO_LINK'))
            row(back)
        for i,g in enumerate(self.buttons):
            hidden=i not in self.used_buttons
            if g.hide!=hidden:g.hide=hidden
        self.card.children=tuple(self.buttons)
        hint=('Select pieces and use your Blender transform tool' if native else 'Release to refill · Click a value to type' if tab in {'HOME','PARTS'} and s.fill_gaps and s.fit
              else 'Click a value to type' if tab!='LAYOUT' else 'Settings for this shape')
        if tab=='HOME' and shape_match.KEY in root:hint='Match again after moving the shape'
        if tab=='PROFILE':hint='Drag a corner · Shift for fine control'
        if tab=='DEFORM' and s.dimension=='D3' and s.plane_mode:
            hint='Pick a bend or pinch · Planes use local axes'
        elif tab=='DEFORM':hint=('Drag a handle along the shape or type a percentage' if s.move_centers else 'Click a point to select it. Drag to adjust strength.')
        if tab in {'HOME','DEFORM'} and cone_tip(root) and not (tab=='DEFORM' and s.plane_mode):
            hint='Drag Tip to bend · X/Y/Z constrain · Esc cancels'
        if tab in {'HOME','PARTS'} and s.dimension=='D3' and openings:
            hint='Repopulate restores all deleted pieces'
        if tab=='SCULPT':
            hint='Review tiles · Apply or keep sculpting' if pending else 'Drag surface · Esc cancels stroke'
        if tab=='SCULPT' and not pending and s.sculpt_brush=='GRAB':hint='Drag to grab · Ctrl-drag for depth'
        self.card.lines=((12*scale,10*scale,hint,widgets.MUTED),)
        self.draw_grips(context,root,x,y,w,h,scale)
    def draw_grips(self,context,root,x,y,w,h,scale):
        s=root.bbe_shape
        if s.studio_tab in {'HOME','PARTS','SCULPT','PROFILE'}:
            handles=[]
        elif s.studio_tab in {'SHAPE','LAYOUT'}:
            handles=[('width',(s.width/2,0,0)),('depth',(0,s.depth/2,0))]
            if s.dimension=='D3':handles.append(('height',(0,0,s.height/2)))
        else:
            high=s.height/2 if s.dimension=='D3' else s.depth/2
            handles=[]
            for key in point_keys(s):
                effect = point_for(s,key).effect if key.startswith('point_') else key
                across = {'pinch':.5,'bend':-.5,'twist':.22}[effect]
                height=high*(get(s,key+'_center')/50.-1)
                if s.dimension=='D3':
                    angle = 0.
                    if effect=='bend':
                        angle = math.radians(get(s,key+'_plane'))
                    elif effect=='pinch' and get(s,key+'_axis')==2:
                        angle = math.pi/2
                    point=(across*s.width*math.cos(angle),across*s.depth*math.sin(angle),height)
                else:
                    point=(across*s.width,height,0)
                handles.append((key+'_center' if s.move_centers else key,point))
        if s.studio_tab in {'HOME','DEFORM'} and cone_tip(root):
            handles.insert(0,('tip_offset',(0,0,s.height/2)))
        if handles and (shape_deform.is_deformed(s) or shape_match.KEY in root):
            import numpy as np
            labels,points=zip(*handles)
            points=shape_deform.map_points(np.array(points,dtype=float),s)
            if shape_match.KEY in root:
                points,_=shape_match.transport(points,shape_match.curvature_at_scale(root[shape_match.KEY],s))
            handles=list(zip(labels,points))
        while len(self.grips)<len(handles):
            g=self.gizmos.new('BBE_GT_shape_grip')
            op=g.target_set_operator('bbe.shape_drag')
            op.grip=True
            self.grips.append((g,op))
        for i,(g,op) in enumerate(self.grips):
            pos=None
            if i<len(handles):
                field,local=handles[i]
                pos=location_3d_to_region_2d(context.region,context.space_data.region_3d,root.matrix_world @ Vector(local))
            hidden=(pos is None or (x<=pos.x<=x+w and y<=pos.y<=y+h))
            if g.hide!=hidden:g.hide=hidden
            if not hidden:
                g.scale=scale
                g.tip=field=='tip_offset'
                key=field.removesuffix('_center')
                prefix = '> ' if individual_controls(s) and key==s.active_point else ''
                plane = plane_label(s,key) if s.studio_tab=='DEFORM' and s.dimension=='D3' and key!='tip_offset' else ''
                g.label=prefix+point_label(s,field)+(' · '+plane if plane else '')+(' (locked)' if locked(s,key) else '')
                op.field=field
                g.matrix_basis=Matrix.Translation((pos.x,pos.y,0))


class VIEW3D_PT_bbe_blank_shapes(bpy.types.Panel):
    bl_label = 'Build with blanks'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_ui_units_x = 22

    def draw(self,context):
        ui = i18n.localized_layout(self.layout)
        ui.label(text='Add an empty form at the cursor',icon='PIVOT_CURSOR')
        grid = ui.grid_flow(row_major=True,columns=3,even_columns=True,even_rows=True,align=True)
        grid.scale_y = 1.5
        grid.operator_context = 'EXEC_DEFAULT'
        for kind,label in shape_blanks.KINDS:
            op = grid.operator('bbe.add_blank',text='Wedge' if kind=='WEDGE' else label.replace(' spheroid',''),icon_value=shapes.preview_icon(kind))
            op.kind = kind
        ui.label(text='Move and sculpt first. Merge before populating.')


class BBE_OT_blank_menu(bpy.types.Operator):
    bl_idname = 'bbe.blank_menu'
    bl_label = 'Add blank'
    bl_description = 'Build and merge editable 3D forms before adding any game parts'

    def invoke(self,context,event):
        bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_blank_shapes',
                                 anchor_x=event.mouse_x,anchor_y=event.mouse_y)
        return {'FINISHED'}

    def execute(self,context):
        return bpy.ops.bbe.custom_menu('INVOKE_DEFAULT',menu='PANEL:VIEW3D_PT_bbe_blank_shapes')


CLASSES=(*shape_blanks.CLASSES,shape_depopulate.BBE_OT_depopulate_shape,VIEW3D_PT_bbe_blank_shapes,BBE_OT_blank_menu,*shape_blank_ui.CLASSES,BBE_OT_shape_depth_view,shape_layers.BBE_OT_merge_shapes,shape_match.BBE_OT_match_curve,*shape_sculpt.CLASSES,VIEW3D_PT_bbe_shape_part_picker,shape_faces.BBE_OT_shape_faces,BBE_OT_shape_card_move,BBE_OT_shape_exact,BBE_OT_shape_drag,BBE_OT_shape_action,
         BBE_OT_shape_part_id,BBE_OT_shape_layout,BBE_OT_shape_option,BBE_GT_shape_grip,*shape_profile.CLASSES,BBE_GGT_shape_studio)

def apply_typed_part(wm,context):
    root=valid_root(context,parts_only=True)
    part=wm.bbe_shape_part_input.strip().upper().lstrip('^')
    if not root or not part or (not root.bbe_shape.tile_source and part==root.bbe_shape.part_id):return
    window,area=context.window,context.area
    if not area or area.type!='VIEW_3D':return
    def apply():
        if window not in tuple(bpy.context.window_manager.windows) or area not in tuple(window.screen.areas):return
        region=next((r for r in area.regions if r.type=='WINDOW'),None)
        if region:
            with bpy.context.temp_override(window=window,area=area,region=region):
                if valid_root(bpy.context)==root:
                    from . import menu_surface
                    picker=menu_surface._sessions.get(area.as_pointer())
                    result=bpy.ops.bbe.shape_part_id('EXEC_DEFAULT',True,part=part)
                    if picker and picker.menu=='PANEL:VIEW3D_PT_bbe_shape_part_picker':
                        if 'FINISHED' in result:picker.finish()
                        else:picker.message='Could not apply this Object ID. Check the ID or pick a part.'
                        area.tag_redraw()
    bpy.app.timers.register(apply,first_interval=.01)


def register():
    from . import shape_bend_ui
    shape_bend_ui.register()
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.WindowManager.bbe_shape_part_input=StringProperty(name='Object ID',description='Type an NMS Object ID and press Enter to use it',options={'SKIP_SAVE'},update=apply_typed_part)
    bpy.app.handlers.load_pre.append(shape_faces.close_all)
    bpy.app.handlers.load_pre.append(shapes.stop_viewport_picks)
    bpy.app.handlers.depsgraph_update_post.append(shapes.shape_selection_changed)

def unregister():
    from . import shape_bend_ui
    shape_bend_ui.unregister()
    bpy.app.handlers.depsgraph_update_post.remove(shapes.shape_selection_changed)
    if bpy.app.timers.is_registered(shapes.select_clicked_shape):bpy.app.timers.unregister(shapes.select_clicked_shape)
    bpy.app.handlers.load_pre.remove(shapes.stop_viewport_picks)
    shapes.stop_viewport_picks()
    bpy.app.handlers.load_pre.remove(shape_faces.close_all)
    shape_faces.close_all()
    del bpy.types.WindowManager.bbe_shape_part_input
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
    _anchors.clear()
    _clip_ends.clear()

