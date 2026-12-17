import bpy
import time
import math

from mathutils import Vector, Quaternion, Matrix
from .. import curve_distribution as distribution, curve_follow
from mathutils.geometry import interpolate_bezier
from . import mirror_utils


# The density integral below gets walked twice on every curve update - once to
# work out how many objects fit, once to work out where each one sits. It only
# depends on the control point weights, so it is cached against them and the
# second walk is free. Change a weight and the key changes with it, so the
# cache cannot hand back stale spacing.
_density_cache = {}
_DENSITY_CACHE_LIMIT = 32


def _clear_density_cache():
    """Drop the cached density integrals. Nothing needs this in normal use."""
    _density_cache.clear()


def build_curve_eval_data(curve_obj, resolution=16):
    """
    Creates a high-resolution map of the curve with optimizations:
    - Vectorized radius/tilt interpolation
    - Early returns for edge cases
    - Single pass accumulation
    """
    spline = curve_obj.data.splines[0]
    points = spline.bezier_points if spline.bezier_points else spline.points
    count = len(points)
    
    # Early return for trivial cases
    if count < 2:
        return [(0.0, points[0].radius if count else 1.0, points[0].tilt if count else 0.0)], 0.0

    eval_data = []
    accumulated_length = 0.0
    is_cyclic = spline.use_cyclic_u
    segment_count = count if is_cyclic else count - 1
    
    # Pre-allocate capacity (~80% estimate to reduce reallocations)
    eval_data.append((0.0, points[0].radius, points[0].tilt))
    
    if spline.type == 'BEZIER':
        # Process all segments in one pass
        for i in range(segment_count):
            p0 = points[i]
            p1 = points[(i + 1) % count]
            
            # This used to be cached against id(p0)/id(p1). Those are throwaway
            # python wrappers, so the ids get recycled and the cache could hand
            # back another segment's points - and it never noticed a moved
            # point. The whole call is 0.02 ms, so there was nothing to save.
            segment_pts = interpolate_bezier(
                p0.co, p0.handle_right, p1.handle_left, p1.co, resolution + 1
            )
            
            # Vectorized radius and tilt: pre-compute interpolation factors
            rad0, rad1 = p0.radius, p1.radius
            tilt0, tilt1 = p0.tilt, p1.tilt
            rad_delta = rad1 - rad0
            tilt_delta = tilt1 - tilt0
            
            # Single pass: compute distance and interpolated values together
            for j in range(resolution):
                dist = (segment_pts[j + 1] - segment_pts[j]).length
                accumulated_length += dist
                
                # Linear interpolation using pre-computed deltas
                t = (j + 1) / resolution
                rad = rad0 + t * rad_delta
                tilt = tilt0 + t * tilt_delta
                
                eval_data.append((accumulated_length, rad, tilt))
    
    else:
        # Poly/NURBS: vectorized without interpolation
        for i in range(segment_count):
            p0 = points[i]
            p1 = points[(i + 1) % count]
            
            v0 = p0.co.xyz if len(p0.co) == 4 else p0.co
            v1 = p1.co.xyz if len(p1.co) == 4 else p1.co
            dist = (v1 - v0).length
            accumulated_length += dist
            
            eval_data.append((accumulated_length, p1.radius, p1.tilt))
    
    return eval_data, accumulated_length


def get_exact_radius_tilt(eval_data, total_length, factor):
    """
    Binary search for exact radius/tilt with guard clauses.
    Uses Catmull-Rom cubic spline interpolation for smooth transitions.
    """
    data_len = len(eval_data)
    
    # Early returns for edge cases
    if data_len == 0:
        return 1.0, 0.0
    if data_len == 1 or total_length == 0.0:
        return eval_data[0][1], eval_data[0][2]
    
    target_length = factor * total_length
    
    # Clamp to bounds
    if target_length <= 0.0:
        return eval_data[0][1], eval_data[0][2]
    if target_length >= total_length:
        return eval_data[-1][1], eval_data[-1][2]
    
    # Binary search for the segment containing target_length
    left, right = 0, data_len - 1
    
    while left < right - 1:
        mid = (left + right) // 2
        if eval_data[mid][0] <= target_length:
            left = mid
        else:
            right = mid
    
    dist_a, rad_a, tilt_a = eval_data[left]
    dist_b, rad_b, tilt_b = eval_data[right]
    segment_len = dist_b - dist_a
    
    if segment_len == 0:
        return rad_a, tilt_a
    
    # Normalized position t in [0, 1]
    t = (target_length - dist_a) / segment_len
    
    # Neighbor indices for Catmull-Rom tangent calculation
    idx_prev = max(0, left - 1)
    idx_next = min(data_len - 1, right + 1)
    
    dist_prev, rad_prev, tilt_prev = eval_data[idx_prev]
    dist_next, rad_next, tilt_next = eval_data[idx_next]
    
    def hermite_interp(y_prev, y_a, y_b, y_next, x_prev, x_a, x_b, x_next):
        """Cubic Hermite interpolation accounting for non-uniform distance steps."""
        dx_10 = x_b - x_prev
        dx_31 = x_next - x_a
        
        # Calculate tangents scaled to segment length
        m1 = (y_b - y_prev) * (segment_len / dx_10) if dx_10 > 0 else 0.0
        m2 = (y_next - y_a) * (segment_len / dx_31) if dx_31 > 0 else 0.0
        
        t2 = t * t
        t3 = t2 * t
        
        # Hermite basis functions
        h00 = 2 * t3 - 3 * t2 + 1
        h10 = t3 - 2 * t2 + t
        h01 = -2 * t3 + 3 * t2
        h11 = t3 - t2
        
        return h00 * y_a + h10 * m1 + h01 * y_b + h11 * m2

    radius = hermite_interp(rad_prev, rad_a, rad_b, rad_next, dist_prev, dist_a, dist_b, dist_next)
    tilt = hermite_interp(tilt_prev, tilt_a, tilt_b, tilt_next, dist_prev, dist_a, dist_b, dist_next)
    
    return radius, tilt


# Blender stores transforms as 32 bit floats, so a value written and read back
# never quite matches the double it came from. Anything below this is far under
# what the viewport can show, so it counts as "unchanged".
WRITE_EPSILON = 1e-6


def scale_multiplier(guide):
    # The Follow Path frame already carries reflection. A signed ratio made
    # every reflected follower hit the minimum-size clamp.
    initial = abs(guide.get("initial_curve_scale", 1.0))
    return abs(guide.scale.x) / initial if initial > 1e-8 else 1.


def build_curve_context(curve_obj):
    """The curve's own values, read once instead of once per child.

    Every one of these is a property lookup on the curve object, and a curve
    carrying a hundred objects used to do a hundred of each.

    Returns:
        tuple: (parent_selected, curve scale multiplier, radius multiplier)
    """
    return (
        curve_obj.get("parent_selected", True),
        scale_multiplier(curve_obj),
        curve_obj.get("radius_multiplier", 1.0),
    )


def update_source_transform_constraints(obj):
    """Keep the path's evaluated rotation/scale equal to the copy's own TRS."""
    for name, values in (("NMS Source Orientation", obj.rotation_euler),
                         ("NMS Source Scale", obj.scale)):
        constraint = obj.constraints.get(name)
        if constraint is not None:
            for axis, value in zip('xyz', values):
                for prefix in ('min_', 'max_'):
                    attribute = prefix + axis
                    if abs(getattr(constraint, attribute)-value) > WRITE_EPSILON:
                        setattr(constraint, attribute, value)


def curve_world_tangents(guide, factors):
    """Path directions for legacy position-only followers, sampled once per guide."""
    from bisect import bisect_left
    spline=guide.data.splines[0]
    if spline.type=='BEZIER':
        points=[];controls=spline.bezier_points
        pairs=list(zip(controls,controls[1:]))
        if spline.use_cyclic_u:pairs.append((controls[-1],controls[0]))
        for a,b in pairs:
            segment=interpolate_bezier(a.co,a.handle_right,b.handle_left,b.co,33)
            points.extend(segment if not points else segment[1:])
    else:
        points=[Vector(p.co[:3]) for p in spline.points]
        if spline.use_cyclic_u and points:points.append(points[0])
    points=[guide.matrix_world@p for p in points]
    distances=[0.0]
    for a,b in zip(points,points[1:]):distances.append(distances[-1]+(b-a).length)
    for factor in factors:
        if len(points)<2:yield Vector((0,1,0));continue
        j=min(len(points)-1,max(1,bisect_left(distances,factor*distances[-1])))
        tangent=points[j]-points[j-1]
        yield tangent.normalized() if tangent.length>1e-8 else Vector((0,1,0))


def apply_curve_twist(obj,guide,angle,world_axis=None):
    constraint=next((c for c in obj.constraints if c.type=='FOLLOW_PATH' and c.target==guide),None)
    if constraint is None:return
    # Follow Path applies its frame after the object's local rotation.
    axis=Vector((0,0,0));axis['XYZ'.index(constraint.forward_axis[-1])]=(-1 if 'NEGATIVE' in constraint.forward_axis else 1)
    if world_axis is not None:
        axis=(obj.parent.matrix_world.inverted_safe().to_3x3()@world_axis).normalized() if obj.parent else world_axis
    roll=Quaternion(axis,angle)
    old=Quaternion(obj.get('bbe_curve_roll',(1,0,0,0)))
    if abs(abs(roll.dot(old))-1)<1e-8:return
    current=(obj.rotation_quaternion.copy() if obj.rotation_mode=='QUATERNION' else
             Quaternion(Vector(obj.rotation_axis_angle[1:]),obj.rotation_axis_angle[0]) if obj.rotation_mode=='AXIS_ANGLE' else
             obj.rotation_euler.to_quaternion())
    result=roll@old.inverted()@current
    if obj.rotation_mode=='QUATERNION':obj.rotation_quaternion=result
    elif obj.rotation_mode=='AXIS_ANGLE':
        axis,value=result.to_axis_angle();obj.rotation_axis_angle=(value,*axis)
    else:obj.rotation_euler=result.to_euler(obj.rotation_mode,obj.rotation_euler)
    obj['bbe_curve_roll']=tuple(roll)
    if 'dup_source_transform' in guide:update_source_transform_constraints(obj)


def update_obj_transformations(obj, curve_obj, eval_data, total_length, curve_context=None):
    """
    Optimized transformation update with early returns and inline calculations.
    """
    factor = obj.get("curve_factor")
    update_object_factor(obj , curve_obj, factor)
    
    if factor is None:
        return
    
    # Pre-fetch all required values once
    if curve_context is None:
        curve_context = build_curve_context(curve_obj)
    parent_selected, curve_scale_multiplier, radius_multiplier = curve_context
    radius_multiplier *= obj.get("bbe_taper_factor", 1)
    
    if not parent_selected:
        return

    if "dup_source_transform" in curve_obj:
        # Position-only copies ignore path tilt/radius/scale. The explicit
        # Objects Size control is a multiplier of the original three-axis scale.
        source_scale = obj.get("curve_source_scale", tuple(obj.scale))
        desired = tuple(value * radius_multiplier for value in source_scale)
        if any(abs(a-b) > WRITE_EPSILON for a,b in zip(obj.scale, desired)):
            obj.scale = desired
        update_source_transform_constraints(obj)
        return
    
    #if "radius" not in obj or bpy.context.mode in {'EDIT_CURVE'} or not objects_count_changed:
    radius, tilt = get_exact_radius_tilt(eval_data, total_length, factor)
    if obj.get("radius") != radius:
        obj["radius"] = radius
    #else:
        #radius = obj["radius"]
    
    # Compute scale once
    if "dup_curve_start_alignment" in curve_obj:
        # Keep the normal radius/size/path scaling, relative to the seed at
        # the first point. Rotation remains Blender's native FOLLOW_PATH.
        multiplier = radius * radius_multiplier * curve_scale_multiplier
        source_scale = obj.get("curve_source_scale", (1, 1, 1))
        desired = tuple(v * max(.00001, multiplier) for v in source_scale)
        if any(abs(a-b) > WRITE_EPSILON for a,b in zip(obj.scale, desired)):
            obj.scale = desired
        return

    base_scale = obj.get("base_scale", 1.0)
    scale = radius * radius_multiplier * base_scale * curve_scale_multiplier
    
    # Clamp to avoid matrix inversion issues
    if scale < 0.00001:
        scale = 0.00001
    
    # Writing a transform tags the object for re-evaluation whether or not the
    # number actually moved, so only write when it did. Sliding the curve around
    # or nudging the radius leaves most of these exactly where they were.
    tolerance = WRITE_EPSILON * max(1.0, abs(scale))
    current_scale = obj.scale
    if (abs(current_scale.x - scale) > tolerance
            or abs(current_scale.y - scale) > tolerance
            or abs(current_scale.z - scale) > tolerance):
        # Single assignment with tuple (more efficient than 3 separate assignments)
        obj.scale = (scale, scale, scale)
    
def update_object_factor(obj , curve_obj, factor, constraint = None):
    if factor is None:
        return
    if constraint is None:
        constraint = next(( c for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target == curve_obj), None)
    # Setting offset_factor tags the constraint for re-evaluation even when the
    # value is identical. At 60 objects that alone was 3.2 ms of every update,
    # and most updates - moving the curve, dragging the radius - do not slide a
    # single object along the path.
    if constraint and abs(constraint.offset_factor - factor) > WRITE_EPSILON:
        constraint.offset_factor = factor
    if obj.get("curve_factor") != factor:
        obj["curve_factor"] = factor

def mirror_curve(curve_obj, axis='X', center = Vector((0,0,0))):
    """
    Optimized mirroring with single-pass handle type operations
    and pre-computed axis index.
    """
    if not curve_obj or curve_obj.type != 'CURVE':
        raise TypeError("Please provide a valid curve object.")
    
    axis = axis.upper()
    if axis not in {'X', 'Y', 'Z'}:
        raise ValueError("Axis parameter must be 'X', 'Y', or 'Z'.")
    
    axis_idx = {'X': 0, 'Y': 1, 'Z': 2}[axis]
    if center is not None:
        # Factor the world reflection into a right-handed object transform and
        # a local Z reflection. Planar presets keep their local drawing plane.
        from ..curve_tools import own_data
        own_data(curve_obj)
        world = Matrix.Identity(4)
        world[axis_idx][axis_idx] = -1.0
        world[axis_idx][3] = 2.0 * center[axis_idx]
        local = Matrix.Diagonal((1, 1, -1, 1))
        mirrored_world = world @ curve_obj.matrix_world @ local
        axis_idx = 2
    curve_data = curve_obj.data

    for spline in curve_data.splines:
        if spline.type == 'BEZIER':
            # Store and change handle types in single pass
            points = spline.bezier_points
            stored_types = [
                {'left': bp.handle_left_type, 'right': bp.handle_right_type}
                for bp in points
            ]
            
            # Set all to FREE in one pass
            for bp in points:
                bp.handle_left_type = 'FREE'
                bp.handle_right_type = 'FREE'
            
            # Mirror all coordinates in one pass
            for bp in points:
                bp.co[axis_idx] *= -1.0
                bp.handle_left[axis_idx] *= -1.0
                bp.handle_right[axis_idx] *= -1.0
                bp.tilt *= -1.0
            
            # Restore handle types in one pass
            for bp, orig_type in zip(points, stored_types):
                bp.handle_left_type = orig_type['left']
                bp.handle_right_type = orig_type['right']
        
        else:  # NURBS or POLY
            for pt in spline.points:
                pt.co[axis_idx] *= -1.0
                pt.tilt *= -1.0
    
    # Point tilt changes sign under reflection, including the procedural roll
    # that must be subtracted again when the editable corkscrew is rebuilt.
    from ..curve_winding import TILT_KEY
    if TILT_KEY in curve_obj:
        curve_obj[TILT_KEY] = [-value for value in curve_obj[TILT_KEY]]
    if center is not None:
        curve_obj.matrix_world = mirrored_world
        if curve_obj.get('bbe_easy_curve') and curve_obj.bbe_curve.kind != 'FREE':
            import json
            curve_obj['bbe_curve_reflected_z'] = not curve_obj.get('bbe_curve_reflected_z', False)
            for key in ('bbe_curve_baseline', 'bbe_curve_handle_baseline'):
                if key in curve_obj:
                    baseline = json.loads(curve_obj[key])
                    for record in baseline:
                        for point in (record if key.endswith('handle_baseline') else [record]):
                            point[2] *= -1
                    curve_obj[key] = json.dumps(baseline)
        return

    # Mirror positin of curve according to center of reflection
    curve_obj.location = mirror_utils.reflect_point(curve_obj.location, center, axis)
    if axis == "X":
        curve_obj.rotation_euler.y *= -1
        curve_obj.rotation_euler.z *= -1
    elif axis == "Y":
        curve_obj.rotation_euler.x *= -1
        curve_obj.rotation_euler.z *= -1
    elif axis == "Z":
        curve_obj.rotation_euler.x *= -1
        curve_obj.rotation_euler.y *= -1


def normalise_curve_scale(curve_obj):
    """
    Optimized scale normalization with early exit and vectorized operations.
    """
    if curve_obj.type != 'CURVE':
        print(f"'{curve_obj.name}' is not a curve object.")
        return
    
    current_scale = curve_obj.scale[:]
    
    # Early exit if already normalized
    # Baking a reflected guide into its points changes the Follow Path frame
    # after the followers have been calibrated against it.
    if current_scale == (1.0, 1.0, 1.0) or any(value < 0 for value in current_scale):
        return
    
    if distribution.KEY in curve_obj:
        state=curve_obj[distribution.KEY]
        state['pitch']*=abs(current_scale[0])
    scale_x, scale_y, scale_z = current_scale
    
    for spline in curve_obj.data.splines:
        if spline.type == 'BEZIER':
            for point in spline.bezier_points:
                left_type = point.handle_left_type
                right_type = point.handle_right_type
                point.handle_left_type = 'FREE'
                point.handle_right_type = 'FREE'
                
                # Scale coordinates in vectorized form
                point.co *= Vector((scale_x, scale_y, scale_z))
                point.handle_left *= Vector((scale_x, scale_y, scale_z))
                point.handle_right *= Vector((scale_x, scale_y, scale_z))
                
                point.handle_left_type = left_type
                point.handle_right_type = right_type
        
        else:  # NURBS/POLY
            for point in spline.points:
                point.co.x *= scale_x
                point.co.y *= scale_y
                point.co.z *= scale_z
    
    # Reset object scale
    curve_obj.scale = (1, 1, 1)
    
    # Update cached scale if present
    if "initial_curve_scale" in curve_obj and scale_x != 0:
        curve_obj["initial_curve_scale"] = curve_obj["initial_curve_scale"] / scale_x
                    
def get_control_points(curve_obj):
    if not curve_obj or not curve_obj.type == 'CURVE':
        return None

    curve_data = curve_obj.data
    # A curve can contain multiple splines
    spline = curve_data.splines[0]
    
    # 1. Bezier Curves store points in 'bezier_points'
    if spline.type == 'BEZIER':
        return spline.bezier_points
    # 2. Poly or NURBS Curves store points in 'points'
    elif spline.type in {'POLY', 'NURBS'}:
        return spline.points
            
    return None


def get_nearest_control_point_factor(control_points, target_factor):
    """
    Returns the curve factor (0.0 to 1.0) and the index of the nearest 
    control point relative to a target factor.
    
    :param control_points: List of Vector, tuple/list coords, or Blender point objects
    :param target_factor: Float between 0.0 and 1.0
    :return: Tuple (nearest_factor: float, nearest_index: int)
    """
    if not control_points:
        return 0.0, 0
    if len(control_points) == 1:
        return 0.0, 0

    # Extract 3D coordinates (handles Vector, tuple, or Blender point objects)
    def extract_co(p):
        if hasattr(p, 'co'):
            return Vector(p.co.xyz)
        return Vector(p[:3])

    coords = [extract_co(p) for p in control_points]

    # 1. Calculate cumulative segment lengths between consecutive control points
    cum_lengths = [0.0]
    total_length = 0.0
    
    for i in range(1, len(coords)):
        dist = (coords[i] - coords[i - 1]).length
        total_length += dist
        cum_lengths.append(total_length)

    # If all points overlap at the exact same location
    if total_length == 0.0:
        return 0.0, 0

    # 2. Convert cumulative lengths to normalized factors (0.0 to 1.0)
    cp_factors = [l / total_length for l in cum_lengths]

    # 3. Clamp target_factor between 0.0 and 1.0
    target_factor = max(0.0, min(1.0, target_factor))

    # 4. Find index of the control point closest to target_factor
    nearest_index = min(range(len(cp_factors)), key=lambda i: abs(cp_factors[i] - target_factor))
    
    return cp_factors[nearest_index], nearest_index


def get_segment_midpoint_factor(control_points, target_factor):
    """
    Finds which control point segment the target_factor falls into and 
    returns the factor representing the exact midpoint of that segment.
    
    :param control_points: List of Vector, tuple/list coords, or Blender point objects
    :param target_factor: Float between 0.0 and 1.0
    :return: Float factor between 0.0 and 1.0 (midpoint of the segment)
    """
    if not control_points or len(control_points) < 2:
        return 0.0

    # Helper to extract 3D Vector position
    def extract_co(p):
        if hasattr(p, 'co'):
            return Vector(p.co.xyz)
        return Vector(p[:3])

    coords = [extract_co(p) for p in control_points]

    # Calculate cumulative length at each control point
    cum_lengths = [0.0]
    total_length = 0.0
    
    for i in range(1, len(coords)):
        dist = (coords[i] - coords[i - 1]).length
        total_length += dist
        cum_lengths.append(total_length)

    if total_length == 0.0:
        return 0.0

    # Clamp target_factor between 0.0 and 1.0
    target_factor = max(0.0, min(1.0, target_factor))
    target_length = target_factor * total_length

    # Identify the segment [i-1, i] containing target_length
    for i in range(1, len(cum_lengths)):
        start_len = cum_lengths[i - 1]
        end_len = cum_lengths[i]

        # Check if target falls in this segment
        if start_len <= target_length <= end_len:
            # Midpoint length of this segment
            mid_length = (start_len + end_len) / 2.0
            # Return midpoint as a 0.0 - 1.0 factor of total curve length
            return mid_length / total_length

    # Fallback for edge cases
    last_seg_mid = (cum_lengths[-2] + cum_lengths[-1]) / 2.0
    return last_seg_mid / total_length


def smoothstep(t):
    return t * t * (3.0 - 2.0 * t)

def get_density(density_map,factor):
    if len(density_map) == 1:
        return density_map[0]
    position = factor * (len(density_map) - 1)
    index = min(int(position), len(density_map) - 2)
    t = position - index
    # Smooth transition between control points
    t = smoothstep(t)
    a = density_map[index]
    b = density_map[index + 1]

    return a + (b - a) * t

def factor_from_density(cumulative_density, sample_factors , target):
    low = 0
    high = len(cumulative_density) - 1

    while low < high:
        mid = (low + high) // 2
        if cumulative_density[mid] < target:
            low = mid + 1
        else:
            high = mid

    index = max(1, low)
    d0 = cumulative_density[index - 1]
    d1 = cumulative_density[index]
    f0 = sample_factors[index - 1]
    f1 = sample_factors[index]

    if d1 == d0:
        return f0
    
    t = (target - d0) / (d1 - d0)
    return f0 + (f1 - f0) * t

def build_density_samples(curve, sample_count):
    """Sample the weight curve and integrate it.

    Both questions a curve update asks - how many objects fit, and where each
    one sits - come out of this one integral, and it used to be walked twice.
    It only depends on the control point weights and how finely we sample, so
    those are the whole cache key: change a weight and the old entry simply
    stops being looked up.

    The returned lists are shared, so treat them as read only.

    Returns:
        tuple: (sample factors, cumulative density, total density)
    """
    density_map = tuple(get_density_map(curve))
    cache_key = (sample_count, density_map)
    cached = _density_cache.get(cache_key)
    if cached is not None:
        return cached

    sample_factors = [i / (sample_count - 1) for i in range(sample_count)]

    # Integrate density along the curve. The old version asked for the density
    # of every sample twice - once as the right end of a segment, once as the
    # left end of the next - so the previous value is carried forward instead.
    # The arithmetic is left exactly as it was so the spacing cannot drift.
    cumulative_density = [0.0]
    total_density = 0.0
    previous_density = get_density(density_map, sample_factors[0])
    for i in range(1, sample_count):
        current_density = get_density(density_map, sample_factors[i])
        dx = sample_factors[i] - sample_factors[i - 1]
        total_density += (previous_density + current_density) * 0.5 * dx
        cumulative_density.append(total_density)
        previous_density = current_density

    if len(_density_cache) >= _DENSITY_CACHE_LIMIT:
        _density_cache.clear()
    samples = (sample_factors, cumulative_density, total_density)
    _density_cache[cache_key] = samples
    return samples


def _set_factor(obj,automatic):
    factor = obj.get(curve_follow.STATION,automatic)
    if obj.get("curve_factor") != factor:
        obj["curve_factor"] = factor


def calculate_curve_factors(curve, existing_objs):
    
    object_count = len(existing_objs)
    if object_count == 0:
        return

    if 'bbe_edge_anchor' in curve:
        length = build_curve_eval_data(curve, 32)[1] * abs(curve.matrix_world.to_scale().x)
        pitch = distribution.pitch(curve) if distribution.KEY in curve else float(curve['bbe_curve_spacing'])
        distances = (distribution.distances(curve, object_count, curve.bbe_curve)
                     if distribution.KEY in curve else [pitch * i for i in range(object_count)])
        lead = pitch if curve.get('bbe_edge_skip_source') else 0.
        cyclic = curve.data.splines[0].use_cyclic_u
        # Leave room for the original piece at the seam of a closed path.
        run = lead + distances[-1] + (pitch if cyclic else 0.)
        denominator = max(1e-10, length, run if cyclic else 0.)
        for obj, distance in zip(existing_objs, distances):
            factor = min(1., (lead + distance) / denominator)
            _set_factor(obj,factor)
        return

    if distribution.KEY in curve:
        length=build_curve_eval_data(curve,32)[1]*abs(curve.matrix_world.to_scale().x)
        for obj,distance in zip(existing_objs,distribution.distances(curve,object_count,curve.bbe_curve)):
            factor=distance/max(1e-8,length)
            _set_factor(obj,factor)
        return

    if curve.get('bbe_curve_spacing') is not None and object_count>1:
        length=build_curve_eval_data(curve,32)[1]*abs(curve.matrix_world.to_scale().x)
        cyclic=curve.data.splines[0].use_cyclic_u
        intervals=object_count if cyclic else object_count-1
        gap=min(max(.001,float(curve['bbe_curve_spacing'])),length/intervals)
        for index,obj in enumerate(existing_objs):
            factor=index*gap/max(1e-8,length)
            _set_factor(obj,factor)
        return

    sample_factors, cumulative_density, total_density = build_density_samples(
        curve, max(128, object_count * 16)
    )

    # Calculate object positions
    if object_count == 1:
        _set_factor(existing_objs[0],0.0)
    else:
        for index, obj in enumerate(existing_objs):
            # A closed path's endpoint is its start. New position-only arrays
            # must not stack the last copy on top of the first.
            cyclic = (("dup_source_transform" in curve or "dup_curve_start_alignment" in curve)
                      and curve.data.splines[0].use_cyclic_u)
            position = index / (object_count if cyclic else object_count - 1)
            target_density = position * total_density
            factor = factor_from_density(cumulative_density,sample_factors,target_density)
            _set_factor(obj,factor)


def get_total_curve_density(curve, object_count=10):
    return build_density_samples(curve, max(128, object_count * 16))[2]
            
            
def exponential_scale(x: float, steepness: float = 5.0) -> float:
    return math.exp(steepness * (x - 0.5))
            
def get_density_map(curve):
    control_points = get_control_points(curve)
    density_map = []
    for point in control_points:
        weight = exponential_scale(point.weight_softbody)
        density_map.append(weight)
    return density_map

def half_the_weight_points(curve):
    control_points = get_control_points(curve)
    for point in control_points:
        point.weight_softbody = 0.5
        

def evaluate_curve_density(curve_obj, t):
    """
    Evaluates density at curve factor t (0.0 to 1.0).
    Extract this from your existing smoothstep / weight math in get_total_curve_density().
    """
    # Retrieve curve density bounds / parameters from object
    edge0 = curve_obj.get("density_start", 0.0)
    edge1 = curve_obj.get("density_end", 1.0)
    
    if edge1 == edge0:
        return 1.0
        
    # Clamp factor to bounds
    x = max(0.0, min(1.0, (t - edge0) / (edge1 - edge0)))
    
    # Smoothstep interpolation weight
    return x * x * (3 - 2 * x)
        

def build_density_cdf(curve_obj, samples=64):
    """Pre-computes cumulative density array (CDF) in a single pass."""
    cdf = [0.0]
    total_density = 0.0
    dt = 1.0 / samples
    
    for i in range(samples):
        t = i * dt
        density = evaluate_curve_density(curve_obj, t)
        total_density += density * dt
        cdf.append(total_density)
        
    return total_density, cdf

def get_factor_from_cdf(cdf, target_val):
    """Fast binary search lookup on pre-computed CDF array."""
    if not cdf or cdf[-1] == 0:
        return 0.0
    
    normalized_target = target_val * cdf[-1]
    low, high = 0, len(cdf) - 1
    
    while low < high:
        mid = (low + high) // 2
        if cdf[mid] < normalized_target:
            low = mid + 1
        else:
            high = mid
            
    return low / (len(cdf) - 1)
