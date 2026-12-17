"""Curve Studio workflow over BBE's existing followers and Blender transforms."""
from . import curve_links
from . import i18n, curve_distribution as distribution
from array import array
import math
import bpy
from bpy.app.handlers import persistent
from mathutils import Vector, Matrix, Quaternion
from .utils import curve, curve_utils

# Keep the baseline with Blender's undo state, including named custom orientations.
# Save handlers temporarily remove the override so files open with the user's settings.
_TRANSFORM_SESSION = 'bbe_curve_transform_session'
_save_resume = {}
_history_pending = False


_GIZMO_FLAGS = ('show_gizmo', 'show_gizmo_tool', 'show_gizmo_object_translate',
                'show_gizmo_object_rotate', 'show_gizmo_object_scale')


def preferences(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def use_blender_tools(context):
    return getattr(preferences(context), 'curve_use_blender_tools', False)


def native_settings(context):
    area = context.area if context.area and context.area.type == 'VIEW_3D' else next(
        (a for a in context.screen.areas if a.type == 'VIEW_3D'), None)
    tool = context.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
    return dict(tool=tool.idname if tool else '', area=str(area.as_pointer()) if area else '',
                gizmos={key: getattr(area.spaces.active, key) for key in _GIZMO_FLAGS} if area else {})


def restore_native_settings(session):
    # Resolve saved identities each time: never retain RNA objects over Undo/load.
    window = next((w for w in bpy.context.window_manager.windows
                   if str(w.as_pointer()) == session.get('window')), None)
    if window is None: return
    workspace = next((w for w in bpy.data.workspaces if w.session_uid == session.get('workspace')), None)
    if workspace is None: return
    area = next((a for a in window.screen.areas if str(a.as_pointer()) == session.get('area')
                 and a.type == 'VIEW_3D'), None)
    if area:
        for key, value in session.get('gizmos', {}).items():
            setattr(area.spaces.active, key, value)
    tool = session.get('tool', '')
    if not tool or workspace != window.workspace: return
    area = area or next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    if area is None: return
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if region is None: return
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.wm.tool_set_by_id(name=tool)
    except (RuntimeError, TypeError):
        pass  # The user may have unregistered a third-party tool.


def transform_settings(scene):
    return scene.transform_orientation_slots[0].type, scene.tool_settings.transform_pivot_point


def set_transform_settings(scene, orientation, pivot):
    slot = scene.transform_orientation_slots[0]
    try:
        slot.type = orientation
    except TypeError:
        # The user may have removed the custom orientation during the edit.
        slot.type = 'GLOBAL'
    scene.tool_settings.transform_pivot_point = pivot


def end_transform_session(scene):
    session = scene.get(_TRANSFORM_SESSION)
    if session is not None:
        orientation, pivot = session['orientation'], session['pivot']
        restore_native_settings(session)
        del scene[_TRANSFORM_SESSION]
        set_transform_settings(scene, orientation, pivot)


def session_visible(scene, session):
    window = next((w for w in bpy.context.window_manager.windows
                   if str(w.as_pointer()) == session['window']), None)
    if (window is None or window.scene != scene or window.workspace.session_uid != session['workspace']
            or not getattr(scene, 'bbe_curve_helper', False)):
        return False
    from .curve_tools import selected_guide, viewport_session_matches
    if not viewport_session_matches(window, session['guide']):
        return False
    layer = window.view_layer
    obj = layer.objects.active
    if obj is None or obj.mode != 'OBJECT':
        return False
    guide = selected_guide(obj, scene, layer)
    return guide is not None and guide.session_uid == session['guide']



def restore_if_left(scene):
    """Restore a finished session. Return True while Studio owns the controls."""
    session = scene.get(_TRANSFORM_SESSION)
    if session is None:
        return False
    if session_visible(scene, session):
        return True
    end_transform_session(scene)
    return False


def watch_transforms():
    global _history_pending
    from . import undo_guard
    if not undo_guard.history_ready():
        return .1
    watching = False
    for scene in bpy.data.scenes:
        if _TRANSFORM_SESSION in scene and restore_if_left(scene):
            session = scene[_TRANSFORM_SESSION]
            if _history_pending:
                scene.tool_settings.transform_pivot_point = session['studio_pivot']
            elif session['studio_pivot'] != scene.tool_settings.transform_pivot_point:
                session['studio_pivot'] = scene.tool_settings.transform_pivot_point
            watching = True
    _history_pending = False
    return .1 if watching else None


@persistent
def start_transform_watch(*_):
    if not bpy.app.timers.is_registered(watch_transforms):
        bpy.app.timers.register(watch_transforms, first_interval=.05)


def begin_transform_session(context, guide):
    scene = context.scene
    record = scene.get(_TRANSFORM_SESSION)
    if record is not None:
        if (record['guide'] == guide.session_uid and record['window'] == str(context.window.as_pointer())
                and record['workspace'] == context.workspace.session_uid):
            return False
        end_transform_session(scene)
    from . import bubble_preview
    bubble_preview.release_joint_pivot(scene)
    orientation, pivot = transform_settings(scene)
    scene[_TRANSFORM_SESSION] = dict(orientation=orientation, pivot=pivot, guide=guide.session_uid,
                                     studio_pivot=pivot, window=str(context.window.as_pointer()),
                                     workspace=context.workspace.session_uid, **native_settings(context))
    start_transform_watch()
    return True


@persistent
def suspend_for_save(*_):
    _save_resume.clear()
    for scene in bpy.data.scenes:
        session = scene.get(_TRANSFORM_SESSION)
        if session is not None:
            if session_visible(scene, session):
                _save_resume[scene.session_uid] = (session.to_dict(), transform_settings(scene), native_settings(bpy.context))
            end_transform_session(scene)


@persistent
def resume_after_save(*_):
    for scene in bpy.data.scenes:
        saved = _save_resume.get(scene.session_uid)
        if saved and session_visible(scene, saved[0]):
            scene[_TRANSFORM_SESSION] = saved[0]
            set_transform_settings(scene, *saved[1])
            restore_native_settings(dict(saved[0], **saved[2]))
            start_transform_watch()
    _save_resume.clear()


def prepare_frame(obj):
    """Keep planar paths in local XY, so path-up is their face normal."""
    if not obj.get('bbe_easy_curve'):return False
    if obj.bbe_curve.kind!='FREE':
        obj.data.twist_mode='MINIMUM' if obj.bbe_curve.kind=='HELIX' else 'Z_UP'
        return True
    points=[p.co.copy() for s in obj.data.splines for p in s.bezier_points]
    if len(points)<3:return False
    origin=points[0];axis=max((p-origin for p in points),key=lambda v:v.length)
    normal=max((axis.cross(p-origin) for p in points),key=lambda v:v.length)
    if normal.length<1e-7:return False
    normal.normalize()
    extent=max((p-origin).length for p in points)
    if max(abs((p-origin).dot(normal)) for p in points)>max(1e-4,extent*1e-4):
        obj.data.twist_mode='MINIMUM';return False
    component=max(range(3),key=lambda i:abs(normal[i]))
    if normal[component]<0:normal.negate()
    rotation=Vector((0,0,1)).rotation_difference(normal).to_matrix().to_4x4()
    from .curve_tools import own_data
    own_data(obj)
    # Rebase coordinates only. No points or handles move in world space.
    obj.data.transform(rotation.inverted())
    obj.matrix_world=obj.matrix_world@rotation
    obj.data.twist_mode='Z_UP'
    for key in ('val_data','total_length'):
        if key in obj:del obj[key]
    return True

def child_mode(context,obj):
    from .curve_tools import selected_guide
    active = context.active_object
    return bool(obj and active != obj and active and selected_guide(active, context.scene, context.view_layer) == obj)


def choose(context,objects):
    for item in context.selected_objects:item.select_set(False)
    for item in objects:item.hide_select=False;item.select_set(True)
    if objects:context.view_layer.objects.active=objects[0]

def activate_parent(obj):
    children=curve.get_all_curve_children(obj) or []
    for child in children:
        curve.calculate_base_scale(obj,child)
        child.hide_select=False
    obj['parent_selected']=True

def select_parent(context,obj):
    from .workspace_controls import reveal_curve_type
    reveal_curve_type(context)
    activate_parent(obj)
    choose(context,[obj])
    context.scene.nms_properties.set_active_obect(obj)

def select_children(context,obj):
    children=curve.select_children_of_curve(obj) or []
    choose(context,children)
    if children:context.scene.nms_properties.set_active_obect(children[0])
    if children:
        from .curve_tools import open_viewport_controls
        open_viewport_controls(context, obj)
        entered = begin_transform_session(context, obj)
        if use_blender_tools(context): return
        if entered:
            set_transform_settings(context.scene, 'LOCAL', 'INDIVIDUAL_ORIGINS')
            context.scene[_TRANSFORM_SESSION]['studio_pivot'] = 'INDIVIDUAL_ORIGINS'
        set_native_tool(context,obj,obj.get('bbe_studio_tool','MOVE'))

def set_native_tool(context,obj,kind):
    begin_transform_session(context, obj)
    obj['bbe_studio_tool']=kind
    area=context.area if context.area and context.area.type=='VIEW_3D' else next(
        (a for a in context.screen.areas if a.type=='VIEW_3D'),None)
    if area is None:return
    region=next((r for r in area.regions if r.type=='WINDOW'),None)
    if region is None:return
    space=area.spaces.active
    space.show_gizmo=True;space.show_gizmo_tool=True
    # The active tool supplies the gizmo; don't superimpose the context gizmos.
    space.show_gizmo_object_translate=False;space.show_gizmo_object_rotate=False;space.show_gizmo_object_scale=False
    with context.temp_override(area=area,region=region):
        bpy.ops.wm.tool_set_by_id(name={'MOVE':'builtin.move','ROTATE':'builtin.rotate','SCALE':'builtin.scale'}[kind])

def active_native_tool(context):
    tool=context.workspace.tools.from_space_view3d_mode('OBJECT',create=False)
    return {'builtin.move':'MOVE','builtin.rotate':'ROTATE','builtin.scale':'SCALE'}.get(tool.idname if tool else '')

_length_cache = None


def length(obj):
    """Reuse the last local path length while drawing spacing controls."""
    global _length_cache
    spline = obj.data.splines[0]
    bezier = spline.type == 'BEZIER'
    points = spline.bezier_points if bezier else spline.points
    # Use geometry values, never RNA references or pointer identities. Native
    # edits, Undo and file changes can all bypass the Studio refresh function.
    # Only the first spline's geometry affects build_curve_eval_data's length.
    buf = array('f', [0.]) * (len(points) * (3 if bezier else 4))
    fields = ('co', 'handle_left', 'handle_right') if bezier else ('co',)
    key = [spline.type, spline.use_cyclic_u]
    for field in fields:
        points.foreach_get(field, buf)
        key.append(buf.tobytes())
    if _length_cache is None or _length_cache[0] != key:
        _length_cache = key, curve_utils.build_curve_eval_data(obj, 32)[1]
    return _length_cache[1] * abs(obj.matrix_world.to_scale().x)

def spacing(obj):
    if distribution.KEY in obj:return distribution.pitch(obj)
    if 'bbe_edge_anchor' in obj:return float(obj['bbe_curve_spacing'])
    n=int(obj.get('objects_count',1))
    if n<2:return 0
    interval=n if obj.data.splines[0].use_cyclic_u else n-1
    return min(float(obj.get('bbe_curve_spacing',1e30)),length(obj)/interval)

def set_spacing(obj,value):
    from . import duplication_tools
    if duplication_tools.open_edge(obj):
        duplication_tools.adjust_edge(obj,'spacing',value);return
    n=int(obj.get('objects_count',1))
    if n<2:return
    interval=n if obj.data.splines[0].use_cyclic_u else n-1
    if distribution.KEY in obj:
        distribution.set_pitch(obj,min(value,distribution.max_pitch(obj,length(obj),n,obj.bbe_curve)))
    else:obj['bbe_curve_spacing']=max(.001,min(value,length(obj)/interval))
    curve.update_curve_children(obj)

def apply_transform(context,kind,value,axis='Z'):
    """Transform evaluated follower poses using the selected axes and center.

    Path constraints offset the object origin; raw transform operators can use
    the offset origin rather than the visible one. Work from evaluated matrices
    and convert back through the existing path frame, keeping the same followers.
    """
    context.view_layer.update()
    objects=[o for o in context.selected_objects if curve_links.parent_name(o)]
    if not objects:return {'CANCELLED'}
    worlds=[o.matrix_world.copy() for o in objects]
    frames=[w@o.matrix_basis.inverted_safe() for o,w in zip(objects,worlds)]
    local=context.scene.transform_orientation_slots[0].type=='LOCAL'
    each=context.scene.tool_settings.transform_pivot_point=='INDIVIDUAL_ORIGINS'
    center=sum((w.translation for w in worlds),Vector())/len(worlds)
    active=context.active_object.matrix_world.to_quaternion().to_matrix()
    if kind == 'MOVE':
        guide = objects[0].parent.parent if objects[0].parent and objects[0].parent.get('bbe_curve_transform_frame') else None
        if (guide and len(objects) == guide.get('objects_count')
                and all(o.parent == objects[0].parent for o in objects)):
            offsets = [(world.to_quaternion() @ Vector(value) if each else active @ Vector(value))
                       if local else Vector(value) for world in worlds]
            if all((step - offsets[0]).length_squared < 1e-12 for step in offsets):
                moved = guide.matrix_world.copy()
                moved.translation += offsets[0]
                guide.matrix_world = moved
                context.view_layer.update()
                return {'FINISHED'}
    positions = []
    for obj,world,frame in zip(objects,worlds,frames):
        orientation=(world.to_quaternion().to_matrix() if each else active) if local else Matrix.Identity(3)
        if kind=='MOVE':
            desired=world.copy();desired.translation+=orientation@Vector(value)
        else:
            linear=Matrix.Rotation(value,3,axis) if kind=='ROTATE' else Matrix.Diagonal(Vector(value))
            linear=(orientation@linear@orientation.inverted()).to_4x4()
            pivot=world.translation if each else center
            desired=Matrix.Translation(pivot)@linear@Matrix.Translation(-pivot)@world
        obj.matrix_basis=frame.inverted_safe()@desired
        positions.append(desired.translation.copy())
    context.view_layer.update()
    if kind != 'MOVE':
        # Path evaluation can introduce a small positional error when Blender
        # decomposes the new basis. Keep the chosen rotation/scale pivot exact.
        corrected = False
        for obj, frame, position in zip(objects, frames, positions):
            error = position - obj.matrix_world.translation
            if error.length_squared > 1e-10:
                obj.location += frame.to_3x3().inverted_safe() @ error
                corrected = True
        if corrected:
            context.view_layer.update()
    for obj in objects:
        parent=context.scene.objects.get(curve_links.parent_name(obj))
        if parent:curve.calculate_base_scale(parent,obj)
    return {'FINISHED'}

class BBE_OT_studio_drag(bpy.types.Operator):
    bl_idname='bbe.studio_drag';bl_label='Adjust Curve Objects';bl_options={'REGISTER','UNDO','BLOCKING'}
    bl_description='Drag left/right to adjust this axis. Shift: fine adjustment; Escape: restore'
    axis:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", items=[(a,a,a) for a in 'XYZ'],default='X')
    def invoke(self,context,event):
        from .curve_tools import active_curve,press_position
        self.obj=active_curve(context)
        if not child_mode(context,self.obj):return {'CANCELLED'}
        self.kind=self.obj.get('bbe_studio_tool','MOVE')
        self.records=[(o,o.matrix_basis.copy()) for o in context.selected_objects if curve_links.parent_name(o)==self.obj.name]
        self.guide_world = self.obj.matrix_world.copy()
        self.start=press_position(context,event).mouse_region_x
        context.window_manager.modal_handler_add(self)
        context.area.header_text_set(self.kind.title()+' '+self.axis+' | Drag left/right | Shift: fine | Esc: cancel')
        return {'RUNNING_MODAL'}
    def restore(self,context):
        self.obj.matrix_world = self.guide_world
        for obj,matrix in self.records:obj.matrix_basis=matrix
        context.view_layer.update()
        for obj,_ in self.records:curve.calculate_base_scale(self.obj,obj)
    def modal(self,context,event):
        if event.type in {'ESC','RIGHTMOUSE'}:
            self.restore(context);context.area.header_text_set(None);return {'CANCELLED'}
        if event.type in {'MOUSEMOVE','INBETWEEN_MOUSEMOVE','LEFTMOUSE'}:
            self.restore(context)
            amount=(event.mouse_region_x-self.start)*(.001 if event.shift else .01)
            index='XYZ'.index(self.axis)
            if self.kind=='ROTATE':value=amount
            else:
                value=[1,1,1] if self.kind=='SCALE' else [0,0,0]
                value[index]=max(.001,1+amount) if self.kind=='SCALE' else amount
            apply_transform(context,self.kind,value,self.axis)
        if event.type=='LEFTMOUSE' and event.value=='RELEASE':
            context.area.header_text_set(None);return {'FINISHED'}
        return {'RUNNING_MODAL'}

def can_center_on_path(guide):
    from .utils import curve_pivot
    return (curve_links.has_followers(guide) and not guide.get(curve_pivot.GUIDE_CENTERED)
            and curve_pivot.eligible(guide))


def add_opposite_strand(context, source):
    """Create a fresh guide on the opposite side of the same corkscrew."""
    from . import curve_tools

    data = source.data.copy()
    strand = bpy.data.objects.new(source.name + " · Opposite strand", data)
    try:
        (source.users_collection[0] if source.users_collection else context.collection).objects.link(strand)
        strand.parent = source.parent
        strand.matrix_parent_inverse = source.matrix_parent_inverse.copy()
        strand.matrix_world = source.matrix_world @ Matrix.Translation(curve_tools.corkscrew_bend_axis_origin(source))
        strand.color = source.color
        strand.show_in_front = source.show_in_front
        strand.hide_render = source.hide_render
        props = strand.bbe_curve
        for key in ('kind', 'radius', 'radius_taper', 'height', 'turns', 'points',
                    'bend_enabled', 'bend_start', 'bend_radius', 'bend_angle', 'keep_side_outward', 'linked_handles'):
            setattr(props, key, getattr(source.bbe_curve, key))
        phase = (source.bbe_curve.strand_phase + 180) % 360
        props.strand_phase = phase if phase <= 180 else phase - 360
        # Preserve hand-edited knots and handles relative to the procedural
        # baseline. Distribution caches and follower ownership belong to the source.
        for key in ('bbe_curve_baseline', 'bbe_curve_handle_baseline', 'bbe_curve_reflected_z', curve_tools.curve_winding.TILT_KEY):
            if key in source:
                strand[key] = source[key]
        strand['bbe_easy_curve'] = True
        curve_tools.rebuild(strand)
    except Exception:
        bpy.data.objects.remove(strand, do_unlink=True)
        if data.users == 0:
            bpy.data.curves.remove(data)
        raise
    choose(context, [strand])
    curve_tools.open_viewport_controls(context, strand)
    context.scene.nms_properties.set_active_obect(strand)
    return strand


class BBE_OT_studio_action(bpy.types.Operator):
    bl_idname='bbe.studio_action';bl_label='Curve Studio';bl_options={'REGISTER','UNDO'}
    action:bpy.props.StringProperty()
    @classmethod
    def description(cls,context,props):
        return {'CHILDREN':'Show and edit this row even if its collection is hidden. Click one part afterward to adjust it alone',
          'NATIVE':'Keep your Blender tool and gizmos instead of switching to simplified Move, Rotate or Scale controls',
          'PARENT':'Return to shaping the curve', 'ALL':'Select all objects on this curve',
          'CENTER_ON_PATH':'Place the visible centers of existing copies on their path stations and rotate around those centers',
          'WINDING_ROLL':'Keep the initial face pointing outward around the corkscrew and through its bend',
          'OPPOSITE_STRAND':'Create a separate guide half a turn around the same hook for a second stripe',
          'DUPLICATE':'Repeat the selected parts together along the curve',
          'WORLD':'World axes: use the same scene directions for every object',
          'LOCAL':'Local axes: use the objects own directions',
          'EACH':'Individual origins: rotate or scale every selected object about itself',
          'AXES':'Toggle between Local axes and Global axes',
          'PIVOT':'Toggle between Individual origins and the selection Median point',
          'TOGETHER':'Group center: rotate or scale the selection around its shared center',
          'FILL':'Spread the current number of copies over the whole curve',
          'FACE':'Align an older drawn curve to its plane, keeping its shape and the first object orientation',
          'MOVE':'Use Blender\'s Move gizmo; drag an arrow or press G and type a value',
          'ROTATE':'Use Blender\'s Rotate gizmo; drag a ring or press R and type a value',
          'SCALE':'Use Blender\'s Scale gizmo; drag a handle or press S and type a value',
          'DETACH':'Make these copies independent of their guide, keeping their visible transforms'
        }.get(props.action,'Curve Studio control')
    def execute(self,context):
        from .curve_tools import active_curve,refresh
        obj=active_curve(context)
        if obj is None:
            if self.action=='DUPLICATE':curve.show_duplicate_selection_help(context)
            return {'CANCELLED'}
        a=self.action
        if a in {'WORLD','LOCAL','EACH','TOGETHER','AXES','PIVOT'}:
            begin_transform_session(context, obj)
        if a=='NATIVE':
            prefs = preferences(context)
            if prefs is not None:
                prefs.curve_use_blender_tools = not use_blender_tools(context)
                try: bpy.ops.wm.save_userpref()
                except RuntimeError: pass
            if use_blender_tools(context): end_transform_session(context.scene)
            else: select_children(context, obj)
        elif a=='PARENT':select_parent(context,obj)
        elif a in {'CHILDREN','ALL'}:select_children(context,obj)
        elif a == 'CENTER_ON_PATH':
            if not can_center_on_path(obj):
                return {'CANCELLED'}
            from .utils import curve_pivot
            meshes = {}
            children = curve.get_all_curve_children(obj) or []
            centered = [child for child in children if curve_pivot.center_follower(child, meshes)]
            if centered:
                from .cable_connections import rebind_centered_devices
                rebind_centered_devices(centered)
            if children and 'GroupID' in children[0]:
                from .group import Group
                obj[curve.Curve.PROP_GROUP_CHILD_CACHE] = children[0][Group.PROP_CHILD_CACHE]
            obj[curve_pivot.GUIDE_CENTERED] = True
            context.view_layer.update()
        elif a == 'WINDING_ROLL' and obj.bbe_curve.kind == 'HELIX':
            obj.bbe_curve.keep_side_outward = not obj.bbe_curve.keep_side_outward
        elif a == 'OPPOSITE_STRAND':
            if obj.bbe_curve.kind != 'HELIX':
                return {'CANCELLED'}
            add_opposite_strand(context, obj)
        elif a=='DUPLICATE':
            if context.scene.nms_build_tool.duplicate_along_curve(10, 1) == {'CANCELLED'}:
                return {'CANCELLED'}
            select_children(context,context.active_object)
        elif a in {'WORLD','LOCAL'}:context.scene.transform_orientation_slots[0].type='GLOBAL' if a=='WORLD' else 'LOCAL'
        elif a in {'EACH','TOGETHER'}:context.scene.tool_settings.transform_pivot_point='INDIVIDUAL_ORIGINS' if a=='EACH' else 'MEDIAN_POINT'
        elif a=='AXES':context.scene.transform_orientation_slots[0].type='GLOBAL' if context.scene.transform_orientation_slots[0].type=='LOCAL' else 'LOCAL'
        elif a=='PIVOT':context.scene.tool_settings.transform_pivot_point='MEDIAN_POINT' if context.scene.tool_settings.transform_pivot_point=='INDIVIDUAL_ORIGINS' else 'INDIVIDUAL_ORIGINS'
        elif a in {'MOVE','ROTATE','SCALE'}:
            set_native_tool(context,obj,a)
        elif a=='FILL':
            if 'bbe_edge_anchor' in obj:
                from . import duplication_tools
                duplication_tools.fill_edge(obj)
            else:
                distribution.fill(obj,length(obj),int(obj.get('objects_count',1)),obj.bbe_curve)
                if 'bbe_curve_spacing' in obj:del obj['bbe_curve_spacing']
                refresh(obj)
        elif a=='FACE':
            children=curve.get_all_curve_children(obj) or []
            context.view_layer.update()
            seed=children[0] if children else None
            matrix=seed.matrix_world.copy() if seed else None
            if not prepare_frame(obj):
                self.report({'INFO'},'This curve is not planar; using minimum twist for its 3D bends.')
            if seed:
                probe=bpy.data.objects.new('Curve Studio orientation',None)
                context.collection.objects.link(probe);probe.matrix_world=matrix
                try:
                    alignment=curve.get_source_curve_alignment(obj,probe)
                    curve.set_source_curve_alignment(obj,alignment)
                    for child in children:
                        child.rotation_euler=Quaternion(alignment[0]).to_euler('XYZ')
                finally:bpy.data.objects.remove(probe,do_unlink=True)
            refresh(obj)
        elif a=='DETACH':
            # The operator accepts a follower directly. A hidden guide cannot
            # become the active selection, so keep the user's current copy.
            return bpy.ops.object.nms_curve_break_apart()
        if a in {'EACH','TOGETHER','PIVOT'}:
            context.scene[_TRANSFORM_SESSION]['studio_pivot'] = context.scene.tool_settings.transform_pivot_point
        context.area.tag_redraw() if context.area else None
        return {'FINISHED'}

class BBE_OT_studio_transform(bpy.types.Operator):
    bl_idname='bbe.studio_transform';bl_label='Adjust Selected Objects';bl_options={'REGISTER','UNDO'}
    kind:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", items=[('MOVE','Position','Move the selected objects'),('ROTATE','Rotation','Rotate the selected objects'),('SCALE','Size','Resize the selected objects')])
    move:bpy.props.FloatVectorProperty(name='Move by',subtype='TRANSLATION',unit='LENGTH')
    angle:bpy.props.FloatProperty(name='Rotate by',subtype='ANGLE')
    axis:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Axis',items=[(a,a,a) for a in 'XYZ'],default='Z')
    size:bpy.props.FloatVectorProperty(name='Multiply size',default=(1,1,1),min=.001,subtype='XYZ')
    axes:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Axes',items=[('GLOBAL','World axes','Same directions for all objects'),('LOCAL','Object axes','The objects own directions')])
    center:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Center',items=[('INDIVIDUAL_ORIGINS','Each center','Rotate or scale each object in place'),('MEDIAN_POINT','Group center','Transform around the shared center')])
    def invoke(self,context,event):
        self.axes='LOCAL' if context.scene.transform_orientation_slots[0].type=='LOCAL' else 'GLOBAL'
        self.center='INDIVIDUAL_ORIGINS' if context.scene.tool_settings.transform_pivot_point=='INDIVIDUAL_ORIGINS' else 'MEDIAN_POINT'
        return context.window_manager.invoke_props_dialog(self,width=340)
    def draw(self,context):
        l=i18n.localized_layout(self.layout)
        l.prop(self,'kind',expand=True)
        l.prop(self,'axes',expand=True)
        l.prop(self,'center',expand=True)
        if self.kind=='MOVE':l.prop(self,'move')
        elif self.kind=='ROTATE':l.prop(self,'axis',expand=True);l.prop(self,'angle')
        else:l.prop(self,'size')
        l.label(text='Applies to the selected curve objects only.',icon='INFO')
    def execute(self,context):
        from .curve_tools import active_curve
        obj=active_curve(context)
        if not child_mode(context,obj):return {'CANCELLED'}
        if self.properties.is_property_set('axes') or self.properties.is_property_set('center'):
            begin_transform_session(context, obj)
        if self.properties.is_property_set('axes'):context.scene.transform_orientation_slots[0].type=self.axes
        if self.properties.is_property_set('center'):
            context.scene.tool_settings.transform_pivot_point=self.center
            context.scene[_TRANSFORM_SESSION]['studio_pivot'] = self.center
        apply_transform(context,self.kind,self.move if self.kind=='MOVE' else self.angle if self.kind=='ROTATE' else self.size,self.axis)
        context.view_layer.update()
        for child in context.selected_objects:
            if curve_links.parent_name(child)==obj.name:curve.calculate_base_scale(obj,child)
        return {'FINISHED'}

CLASSES=(BBE_OT_studio_action,BBE_OT_studio_transform,BBE_OT_studio_drag)
@persistent
def before_history(*_):
    # Blender keeps the live pivot across memfile undo even when it restores
    # the orientation and scene properties. Leave the baseline for ordinary edits.
    for scene in bpy.data.scenes:
        session = scene.get(_TRANSFORM_SESSION)
        if session is not None:
            scene.tool_settings.transform_pivot_point = session['pivot']
            restore_native_settings(session)


@persistent
def after_history(*_):
    global _history_pending
    _history_pending = True
    start_transform_watch()


_handlers = (
    (bpy.app.handlers.undo_pre, before_history),
    (bpy.app.handlers.redo_pre, before_history),
    (bpy.app.handlers.undo_post, after_history),
    (bpy.app.handlers.redo_post, after_history),
    (bpy.app.handlers.load_post, start_transform_watch),
    (bpy.app.handlers.save_pre, suspend_for_save),
    (bpy.app.handlers.save_post, resume_after_save),
    (bpy.app.handlers.save_post_fail, resume_after_save),
)


def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    for handlers, callback in _handlers:
        handlers.append(callback)


def unregister():
    global _length_cache
    _length_cache = None
    for handlers, callback in _handlers:
        handlers.remove(callback)
    if bpy.app.timers.is_registered(watch_transforms):
        bpy.app.timers.unregister(watch_transforms)
    for scene in bpy.data.scenes:
        end_transform_session(scene)
    _save_resume.clear()
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
