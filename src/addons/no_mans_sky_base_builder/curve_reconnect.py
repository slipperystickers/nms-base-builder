"""Restore deleted Duplicate Along Curve guides from surviving game parts.

Keep plain values in memory while editing. Only write a recovery record to
the scene when the user removes a guide. Never retain RNA through deletion.
"""
import json
import uuid

import bpy
from mathutils import Matrix

from . import curve_links, curve_assembly, curve_follow
from .utils import curve

TOKEN = 'bbe_reconnect_row'
DATA = 'bbe_reconnect_data'
_PATH = ('use_curve_follow','use_curve_radius','forward_axis','up_axis','offset_factor')
_DATA = ('dimensions','resolution_u','twist_mode','twist_smooth','bevel_depth',
         'bevel_resolution','use_path','use_path_follow','use_radius')
_SPLINE = ('resolution_u','use_cyclic_u','order_u','use_endpoint_u','use_bezier_u',
           'radius_interpolation','tilt_interpolation')
_POINT = ('co','radius','tilt','weight_softbody')
_BEZIER = ('handle_left','handle_right','handle_left_type','handle_right_type')


def attrs(obj,fields):
    return {k:getattr(obj,k) for k in fields if hasattr(obj,k)}


def plain(value):
    if hasattr(value,'to_dict'):return value.to_dict()
    if hasattr(value,'to_list'):return value.to_list()
    return list(value)


def snapshot(guide):
    data = guide.data
    if not data.splines or guide.get('bbe_repeat_kind') or not curve_links.has_followers(guide):
        return None
    props = {k:v for k,v in guide.items() if k.startswith(('bbe_', 'dup_', 'dupe_')) or
             k in ('parent_selected','density_step','initial_curve_scale','radius_multiplier',
                   'objects_count','is_initialised','is_group')}
    for key in (TOKEN,DATA,'bbe_hidden_guide','bbe_curve'):
        props.pop(key,None)
    splines = []
    for spline in data.splines:
        bez = spline.type=='BEZIER'
        points = spline.bezier_points if bez else spline.points
        splines.append((spline.type,attrs(spline,_SPLINE),
                        [attrs(p,_POINT+(_BEZIER if bez else ())) for p in points]))
    return json.dumps(dict(name=guide.name,world=guide.matrix_world,color=guide.color,
                           data=attrs(data,_DATA),splines=splines,props=props,
                           settings=dict(getattr(guide,'bbe_curve',{}).items())),default=plain,separators=(',',':'))


def path_changed(previous, current):
    # Initialization of a UI setting such as density_step may coincide with
    # hiding a collection. Only a geometric change should reopen its copies.
    before, after = json.loads(previous), json.loads(current)
    return any(before[key] != after[key] for key in ('world', 'data', 'splines'))


def store(scene,record):
    token = 'bbe_row_'+uuid.uuid4().hex
    scene[token] = record
    return token


def mark(obj,path,token):
    values = {k:obj[k] for k in (curve_links.SLOT,'curve_factor','base_scale','radius','curve_source_scale',
                                  'bbe_curve_roll','bbe_path_station') if k in obj}
    obj[DATA] = json.dumps((attrs(path,_PATH),values,obj.matrix_basis,obj.matrix_parent_inverse,
                            obj.delta_location),default=plain)
    obj[TOKEN] = token


def remember_detach(guide,parts):
    if not parts:return
    record = snapshot(guide)
    if not record:return
    token = store(bpy.context.scene,record)
    guide[TOKEN] = token
    for obj in parts:
        path = next((c for c in obj.constraints if c.type=='FOLLOW_PATH' and c.target==guide),None)
        if path:mark(obj,path,token)


def assign(obj,fields):
    for key,value in fields.items():
        setattr(obj,key,value)


def make_guide(context,record):
    data = bpy.data.curves.new(record['name'],'CURVE')
    assign(data,record['data'])
    for kind,fields,points in record['splines']:
        spline = data.splines.new(kind)
        controls = spline.bezier_points if kind=='BEZIER' else spline.points
        controls.add(len(points)-1)
        assign(spline,fields)
        for control,values in zip(controls,points):
            if kind=='BEZIER':
                control.handle_left_type=control.handle_right_type='FREE'
            assign(control,values)
    guide = bpy.data.objects.new(record['name'],data)
    context.collection.objects.link(guide)
    guide.matrix_world = Matrix(record['world'])
    guide.color = record['color']
    guide.show_in_front = guide.hide_render = True
    for key,value in record['settings'].items():
        guide.bbe_curve[key] = value
    return guide


def reconnect(context,part):
    from . import curve_studio,curve_tools
    scene = context.scene
    token = part.get(TOKEN)
    if not token or not token.startswith('bbe_row_') or token not in scene:
        raise ValueError('Select a part with a saved guide.')
    record = json.loads(scene[token])
    parts = [o for o in scene.objects if o.get(TOKEN)==token and DATA in o]
    if not parts or any(o.parent or o.constraints or o.library or o.name not in context.view_layer.objects for o in parts):
        raise ValueError('These parts must still be loose and available in this view layer.')
    context.view_layer.update()
    poses = curve_assembly.evaluated_poses(None, parts)
    settings = [json.loads(o[DATA]) for o in parts]
    guide = next((o for o in scene.objects if o.type=='CURVE' and o.get(TOKEN)==token
                  and not curve_links.has_followers(o)),None)
    made = guide is None
    if made:guide = make_guide(context,record)
    try:
        for key,value in record['props'].items():
            guide[key] = value
        guide[curve_links.GUIDE] = str(uuid.uuid4())
        guide[curve_links.LINKED] = True
        guide['objects_count'] = len(parts)
        guide['parent_selected'] = False
        curve_assembly.attach(guide,parts)
        for obj,(path_values,props,basis,inverse,delta) in zip(parts,settings):
            for key,value in props.items():obj[key]=value
            # A missing sibling must not redistribute the rest on the next edit.
            if len(parts) != record['props'].get('objects_count',len(parts)):
                obj[curve_follow.STATION] = path_values['offset_factor']
            obj.matrix_parent_inverse = Matrix(inverse)
            obj.delta_location = delta
            obj.matrix_basis = Matrix(basis)
            path = obj.constraints.new('FOLLOW_PATH')
            path.target = guide
            path.use_fixed_location = True
            assign(path,path_values)
            if curve.Curve.PROP_SOURCE_TRANSFORM in guide:
                curve.lock_source_transform(obj)
            curve_links.link_follower(obj,guide)
        curve_assembly.route_followers(parts, linked=True)
        evaluated = curve_assembly.evaluated_poses(guide, parts)
        # A loose part may have moved since deletion. Keep that change local.
        for obj,pose,current in zip(parts,poses,evaluated):
            if any(abs(a-b)>1e-5 for r,s in zip(current,pose) for a,b in zip(r,s)):
                frame = current @ obj.matrix_basis.inverted_safe()
                obj.matrix_basis = frame.inverted_safe() @ pose
        context.view_layer.update()
    except Exception:
        for obj,pose in zip(parts,poses):
            curve.detach_follower(obj,guide,pose)
        curve_assembly.route_followers(parts, linked=False)
        curve_assembly.remove_frame(guide)
        if made:bpy.data.objects.remove(guide,do_unlink=True)
        raise
    for obj in parts:
        obj.pop(TOKEN,None)
        obj.pop(DATA,None)
    guide.pop(TOKEN,None)
    del scene[token]
    if scene.get('bbe_guides_hidden'):bpy.ops.bbe.curve_visibility()
    curve_studio.select_parent(context,guide)
    curve_tools.open_viewport_controls(context,guide)
    return guide


class BBE_OT_reconnect_curve(bpy.types.Operator):
    bl_idname = 'bbe.reconnect_curve'
    bl_label = 'Reconnect Curve'
    bl_description = 'Restore the saved guide and reconnect its surviving copies at their current positions'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls,context):
        obj = context.active_object
        return bool(obj and obj.select_get() and DATA in obj and obj.get(TOKEN,'') in context.scene)

    def execute(self,context):
        try:
            reconnect(context,context.active_object)
        except (ValueError,RuntimeError,KeyError,TypeError) as error:
            self.report({'WARNING'},str(error))
            return {'CANCELLED'}
        return {'FINISHED'}
