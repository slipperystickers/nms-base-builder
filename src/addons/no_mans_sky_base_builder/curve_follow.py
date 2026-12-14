"""Keep a manually placed copy at its own path distance and local offset."""
import bpy
from mathutils import Vector
from mathutils.geometry import interpolate_bezier

from . import curve_links

STATION = 'bbe_path_station'
_pending = {}
_last = {}
_busy = False


def clear():
    _pending.clear()
    _last.clear()
    if bpy.app.timers.is_registered(flush):
        bpy.app.timers.unregister(flush)


def seed(obj):
    _last[obj.session_uid] = obj.location.copy()


def forget(uid):
    """Stop tracking the location of a deleted or detached follower."""
    _last.pop(uid, None)
    _pending.pop(uid, None)


def observe(obj, guide):
    if _busy or not guide or guide.get('bbe_repeat_kind') or obj.library:
        return
    uid = obj.session_uid
    location = obj.location.copy()
    old = _last.get(uid)
    _last[uid] = location
    if old is None or (old-location).length_squared < 1e-12:
        return
    ctx = bpy.context
    if (getattr(ctx,'active_object',None)!=obj or ctx.mode!='OBJECT'
            or len(getattr(ctx,'selected_objects',()))!=1 or guide.get('objects_count',0)<2):
        return
    # Wait until native Move stops rewriting the original location. Keep IDs
    # and values only, as a user can undo or close a file during the drag.
    start = _pending.get(uid,(None,None,old))[2]
    _pending[uid] = (obj.name,guide.session_uid,start)
    if not bpy.app.timers.is_registered(flush):
        bpy.app.timers.register(flush,first_interval=.04)


def nearest(guide,world):
    spline = guide.data.splines[0]
    if spline.type=='BEZIER':
        controls = list(spline.bezier_points)
        if spline.use_cyclic_u:controls.append(controls[0])
        points = []
        for a,b in zip(controls,controls[1:]):
            points.extend(interpolate_bezier(a.co,a.handle_right,b.handle_left,b.co,
                                              max(12,spline.resolution_u)+1))
    else:
        points = [Vector(p.co[:3]) for p in spline.points]
        if spline.use_cyclic_u:points.append(points[0])
    distance = best = 0.
    error = float('inf')
    # Blender's fixed path factor measures length in curve-local space.
    local = guide.matrix_world.inverted_safe() @ world
    for a,b in zip(points,points[1:]):
        edge = b-a
        if edge.length_squared < 1e-15:continue
        t = min(1.,max(0.,(local-a).dot(edge)/edge.length_squared))
        d = (local-a-t*edge).length_squared
        if d<error:
            best,error = distance+t*edge.length,d
        distance += edge.length
    return best/distance if distance>1e-7 else None


def anchor(layer,obj,guide,path):
    world = obj.matrix_world.copy()
    station = nearest(guide,world.translation)
    if station is None:
        return
    obj[STATION] = station
    obj['curve_factor'] = station
    if abs(station-path.offset_factor)<1e-6:
        return
    path.offset_factor = station
    layer.update()
    # Evaluate Blender's real frame, including tilt, cyclic paths, centered
    # pivots and parent compensation. Retain the dragged pose in that frame.
    frame = obj.matrix_world @ obj.matrix_basis.inverted_safe()
    obj.matrix_basis = frame.inverted_safe() @ world
    _last[obj.session_uid] = obj.location.copy()
    layer.update()


def flush():
    global _busy
    ctx = bpy.context
    if _busy or not _pending:return None
    if any(op.bl_idname.startswith('TRANSFORM_OT_') or op.bl_idname=='BBE_OT_studio_drag'
           for window in ctx.window_manager.windows for op in getattr(window,'modal_operators',())):
        return .06
    _busy = True
    try:
        while _pending:
            uid,(name,gid,start) = _pending.popitem()
            obj = ctx.view_layer.objects.get(name)
            if obj is None or obj.session_uid!=uid or (obj.location-start).length_squared<1e-12:
                continue
            path = next((c for c in obj.constraints if c.type=='FOLLOW_PATH' and c.target
                         and c.target.session_uid==gid and c.target.name==curve_links.parent_name(obj)),None)
            if path and path.target.data.splines:
                anchor(ctx.view_layer,obj,path.target,path)
    finally:
        _busy = False
    return None
