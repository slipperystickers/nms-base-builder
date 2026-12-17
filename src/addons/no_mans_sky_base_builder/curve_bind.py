"""Fit an editable 3D guide to existing rigid game parts at their current poses."""
import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import curve_assembly

BOUND = 'bbe_bound_parts'


def _placement(parts):
    # Use the displayed geometry: many NMS parts have off-centre native pivots.
    boxes = np.array([[tuple(obj.matrix_world @ Vector(co)) for co in obj.bound_box]
                      for obj in parts])
    centers = boxes.mean(axis=1)
    origin = centers.mean(axis=0)
    offsets = (boxes - origin).reshape((-1, 3))
    axis = np.linalg.eigh(offsets.T @ offsets)[1][:, -1]
    major = np.argmax(np.abs(axis))
    if axis[major] < 0:
        axis = -axis
    limits = offsets @ axis
    start, end = limits.min(), limits.max()
    stations = (centers - origin) @ axis
    if end - start < 1e-5 or np.ptp(stations) < 1e-5:
        raise ValueError('Select parts at different positions along the length you want to bend.')
    return Vector(origin), Vector(axis * start), Vector(axis * end), (stations - start) / (end - start)


def _guide(context, origin, start, end):
    data = bpy.data.curves.new('Bend Guide', 'CURVE')
    data.dimensions = '3D'
    data.resolution_u = 32
    data.twist_mode = 'MINIMUM'
    data.use_path = True
    data.use_path_follow = True
    data.bevel_depth = .018
    spline = data.splines.new('BEZIER')
    spline.bezier_points.add(4)
    # Blender seeds the minimum-twist frame against local Z. Keep vertical
    # ribbons away from that singularity by drawing the guide along local Y.
    direction = (end - start).normalized()
    start_y, end_y = start.dot(direction), end.dot(direction)
    for i, point in enumerate(spline.bezier_points):
        point.co = (0, start_y + (end_y - start_y) * i / 4, 0)
        point.handle_left_type = point.handle_right_type = 'AUTO'
    guide = bpy.data.objects.new('Bend Guide', data)
    context.collection.objects.link(guide)
    guide.rotation_mode = 'QUATERNION'
    guide.rotation_quaternion = direction.to_track_quat('Y', 'Z')
    guide.location = origin
    guide.show_in_front = True
    guide.hide_render = True
    guide.color = (.15, .8, 1, 1)
    guide.bbe_curve.kind = 'FREE'
    guide.bbe_curve.points = len(spline.bezier_points)
    guide['bbe_easy_curve'] = True
    guide[BOUND] = True
    return guide


def _remove_guide(guide):
    curve_assembly.remove_frame(guide)
    data = guide.data
    bpy.data.objects.remove(guide, do_unlink=True)
    if data.users == 0:
        bpy.data.curves.remove(data)


def bind(context, objects):
    """Add a path constraint per part without changing its evaluated pose."""
    parts = list(dict.fromkeys(objects))
    if len(parts) < 2:
        raise ValueError('Select at least two separate game parts along the length you want to bend.')
    for obj in parts:
        if obj.type != 'MESH' or not (obj.get('ObjectID') or obj.get('GroupID')) or obj.library:
            raise ValueError(f'Select editable game parts only. {obj.name} is not a loose game part.')
        path = next((c for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target), None)
        if path:
            action = 'Release parts' if path.target.get(BOUND) else 'Builder > Ungroup'
            raise ValueError(f'{obj.name} already follows {path.target.name}. Select that guide and choose {action} first.')
        if obj.parent or obj.constraints or obj.animation_data:
            raise ValueError(f'{obj.name} already has a parent, animation or constraints. Select loose parts to bend.')
    context.view_layer.update()
    if any(abs(obj.matrix_world.to_3x3().determinant()) < 1e-15 for obj in parts):
        raise ValueError('Each selected part needs a nonzero scale on all three axes.')
    origin, start, end, factors = _placement(parts)
    poses = [obj.matrix_world.copy() for obj in parts]
    guide = _guide(context, origin, start, end)
    added = []
    try:
        curve_assembly.attach(guide, parts)
        for obj, factor in zip(parts, factors):
            path = obj.constraints.new('FOLLOW_PATH')
            added.append((obj, path))
            path.name = 'Bend along guide'
            path.target = guide
            path.use_fixed_location = True
            path.use_curve_follow = True
            path.use_curve_radius = False
            path.offset_factor = float(factor)
        context.view_layer.update()
        # Recover each native path frame, preserving all offsets across the width
        # of a ribbon and each part's rotation, scale and original mesh.
        for obj in parts:
            frame = obj.matrix_world @ obj.matrix_basis.inverted()
            obj.matrix_parent_inverse = frame.inverted()
        context.view_layer.update()
    except Exception:
        for obj, path in added:
            obj.constraints.remove(path)
        for obj, pose in zip(parts, poses):
            obj.parent = None
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_world = pose
        _remove_guide(guide)
        raise
    return guide


def detach(context, guide):
    """Release bound parts in their current poses and remove their bend guide."""
    if not guide or not guide.get(BOUND):
        raise ValueError('Select a bend guide first.')
    context.view_layer.update()
    frame = curve_assembly.frame_for(guide)
    followers = [(obj, c) for obj in bpy.data.objects
                 for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target == guide]
    parts = [obj for obj, _ in followers]
    poses = curve_assembly.evaluated_poses(guide, parts)
    for (obj, path), pose in zip(followers, poses):
        obj.constraints.remove(path)
        if frame and obj.parent == frame:
            obj.parent = None
            obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_world = pose
    _remove_guide(guide)
    context.view_layer.update()
    return parts

