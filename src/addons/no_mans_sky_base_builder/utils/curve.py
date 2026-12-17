from .. import curve_assembly
from .. import curve_links
from .. import i18n
import json
import math
import os
import uuid
import random

import bpy
from mathutils import Matrix, Quaternion, Vector

from .. import builder, builder_v2, part
from . import (blend_utils, collection_utils, curve_utils, material,
               materials_v2, mirror_utils, curve_pivot)
from . import dictionary
from ..group import Group
from ..part import Part

BUILDER = builder.get_builder()

nice_name_dictionary = dictionary.get_nice_names_diictionary()


def is_guide_object(obj):
    """Prefab handles and display helpers can also be Blender curves."""
    return (obj is not None and obj.type == 'CURVE'
            and not any(key in obj for key in
                        ('PresetID', 'ObjectID', 'GroupID', 'furby_supply_ghost',
                         'bbeplus_part_json', 'bbeplus_easy_curve')))


def duplication_selection(objects):
    guides = [obj for obj in objects if is_guide_object(obj) and is_bezier_or_nurbs_path(obj)]
    if len(guides) != 1:
        return None, []
    guide = guides[0]
    seeds = [obj for obj in objects if obj != guide]
    if any(obj.type != 'MESH' or curve_links.parent_name(obj) or
           not (obj.get('ObjectID') or obj.get('GroupID')) for obj in seeds):
        return guide, []
    return guide, seeds


def show_duplicate_selection_help(context):
    """Explain the required selection at either curve duplication entry point."""
    def draw(self, _context):
        i18n.localized_layout(self.layout).label(text="Select one curve and the parts to repeat, or one existing group.")
        i18n.localized_layout(self.layout).label(text="Multiple parts will be grouped automatically.")
        i18n.localized_layout(self.layout).label(text="Then click Duplicate Along Curve.")
    context.window_manager.popup_menu(draw, title="Select Parts and a Curve", icon='INFO')


class Curve:
    
    """Curve property names."""
    PROP_HAS_LINKED_OBJECTS = "has_linked_objects"
    PROP_RADIUS_MULTIPLIER = "radius_multiplier"
    PROP_INITIAL_CURVE_SCALE = "initial_curve_scale"
    PROP_OBJECTS_COUNT = "objects_count"
    PROP_CURVE_ID = "CurveID"
    PROP_PARENT_SELECTED = "parent_selected"
    PROP_CURVE_PARENT = "curve_parent"
    PROP_BASE_SCALE = "base_scale"
    PROP_CURVE_FACTOR = "base_scale"
    PROP_IS_INITIALISED = "is_initialised"
    PROP_DENSITY_STEP = "density_step"
    PROP_RADIUS = "radius"
    # Only newly seeded curves opt in; saved legacy curves keep their layout.
    PROP_SOURCE_TRANSFORM = "dup_source_transform"
    PROP_SOURCE_SCALE = "curve_source_scale"
    ROTATION_CONSTRAINT = "NMS Source Orientation"
    SCALE_CONSTRAINT = "NMS Source Scale"
    PROP_START_ALIGNMENT = "dup_curve_start_alignment"
    PROP_START_SCALE = "dup_curve_start_scale"

    # Duplicated object data
    PROP_DUP_OBJECT_ID = f"dup_{Part.PROP_OBJECT_ID}"
    PROP_DUP_USER_DATA = f"dup_{Part.PROP_USER_DATA}"
    # Duplicated group data
    PROP_DUP_GROUP_ID = f"dup_{Group.PROP_GROUP_ID}"
    PROP_DUP_IS_GROUP = "is_group"
    PROP_GROUP_CHILD_CACHE = f"dup_{Group.PROP_CHILD_CACHE}"
    PROP_DISPLAY_PIVOT_CACHE = f"dup_{Group.PROP_DISPLAY_PIVOT_CACHE}"
    PROP_ORIGIN_MATRIX = f"dupe_{Group.PROP_ORIGIN_MATRIX}"
    
    def __init__(self):
        """Initialize the Curve manager."""
        pass


def ensure_group_display_cache(curve):
    if curve.get(Curve.PROP_DISPLAY_PIVOT_CACHE):
        return
    raw = curve.get(Curve.PROP_GROUP_CHILD_CACHE)
    if not raw:
        return
    records = Group.display_child_cache(json.loads(raw))
    curve[Curve.PROP_GROUP_CHILD_CACHE] = json.dumps(records)
    curve[Curve.PROP_DISPLAY_PIVOT_CACHE] = True


def get_follower_objects():
    """Tagged candidates in this scene, including rows moved into custom collections.

    Scene membership deduplicates multi-linked parts. Check key presence before
    reading any values or constraints on the many unrelated objects in a base.
    Shift-D adoption still needs candidates with the original guide's name.
    """
    return [obj for obj in bpy.context.scene.objects
            if (curve_links.PARENT in obj or 'curve_parent' in obj) and obj.constraints]


def _path_order(parts):
    """Collection order can reverse on a mirror or change on a move to collection."""
    if len(parts) < 2:
        return parts
    if all(curve_links.SLOT in obj for obj in parts):
        parts.sort(key=lambda obj: obj[curve_links.SLOT])
        return parts
    # Older rows lack slot numbers. A manually moved copy can cross its
    # neighbour, so infer direction from automatic stations only.
    automatic = [obj for obj in parts if curve_follow.STATION not in obj]
    factors = [obj.get('curve_factor', 0.) for obj in automatic]
    if factors != sorted(factors):
        if factors == sorted(factors, reverse=True):
            parts.reverse()
        else:
            ordered = iter(sorted(automatic, key=lambda obj: obj.get('curve_factor', 0.)))
            parts[:] = [obj if curve_follow.STATION in obj else next(ordered) for obj in parts]
    return parts


def get_curve_children_map(objects=None):
    """Group every curve follower by the curve it belongs to, in ONE pass.

    update_curve_children otherwise scans once per curve. Building this map costs
    a single pass no matter how many curves are being rebuilt.

    Args:
        objects (iterable): Objects to scan. Defaults to tagged objects in the current scene.

    Returns:
        dict: {curve name: [child objects]}
    """
    objects = objects if objects is not None else get_follower_objects()

    children_by_curve = {}
    for obj in objects:
        parent_name = curve_links.parent_name(obj)
        if parent_name and any(c.type == 'FOLLOW_PATH' and c.target and c.target.name == parent_name
                               for c in obj.constraints):
            children_by_curve.setdefault(parent_name, []).append(obj)
    for row in children_by_curve.values():
        _path_order(row)
    return children_by_curve


from .. import curve_distribution as distribution, curve_follow


def update_curves(updated_curves, children_by_curve=None):
    # Deferred depsgraph notifications can arrive during add-on teardown.
    if not hasattr(bpy.types.Object, 'bbe_curve'):
        return
    if not updated_curves:
        return

    scene = bpy.context.scene
    properties = scene.nms_properties
    
    # Calculate relative changes (deltas)
    count_delta = properties.active_curve_number_of_objects - properties.prev_curve_number_of_objects
    radius_delta = properties.active_curve_radius_multiplier - properties.prev_curve_radius_multiplier
    
    for curve_obj in updated_curves:
        if curve_obj is None or not curve_links.guide_id(curve_obj):
            continue
        
        try:
            # Get current values for this specific curve
            current_count = curve_obj.get(Curve.PROP_OBJECTS_COUNT, 0)
            current_radius = curve_obj.get(Curve.PROP_RADIUS_MULTIPLIER, 1.0)
            
            new_number_of_objects = max(1, current_count + count_delta)
            new_radius_multiplier = max(0.001, current_radius + radius_delta)  # Prevent zero or negative radius
            
            # Compute total density to dynamically handle weight changes
            total_density = curve_utils.get_total_curve_density(curve_obj, current_count)
            
            # Adjust count vs density step
            if count_delta != 0 or Curve.PROP_DENSITY_STEP not in curve_obj:
                # User changed count manually via UI, store the new density step
                denom = max(1, new_number_of_objects - 1)
                curve_obj[Curve.PROP_DENSITY_STEP] = total_density / denom
            elif distribution.KEY not in curve_obj:
                # Weight changed (no UI count change), dynamically calculate new object count to maintain spacing
                density_step = curve_obj[Curve.PROP_DENSITY_STEP]
                # One follower has no spacing interval. Do not turn the
                # denominator fallback above into an unwanted second object.
                if density_step > 0 and current_count > 1:
                    new_number_of_objects = max(1, int(round((total_density / density_step) + 1)))
                    # Update UI property so it doesn't get out of sync if this is the active curve
                    if bpy.context.active_object == curve_obj:
                        properties.active_curve_number_of_objects = new_number_of_objects
            
            objects_count_changed = new_number_of_objects != current_count

            children = (
                children_by_curve.get(curve_obj.name)
                if children_by_curve is not None else None
            )

            # Update object counts
            if objects_count_changed:
                # This adds or removes followers and reflows what is left on the
                # way out, so the curve is already finished - it used to be sent
                # through update_curve_children a second time with the same
                # arguments, doing the whole rebuild twice.
                duplicate_along_curve(
                    None, curve_obj, new_number_of_objects, new_radius_multiplier,
                    existing_objs=children
                )
                # duplicate_along_curve stores the capacity-limited count.
                continue

            # Update children
            update_curve_children(curve_obj, new_radius_multiplier, children)

        except ReferenceError as error:
            print(error)
            continue
            
    # Save states for the next change
    properties.prev_curve_number_of_objects = properties.active_curve_number_of_objects
    properties.prev_curve_radius_multiplier = properties.active_curve_radius_multiplier

# update children on curve
def update_curve_children(curve_obj, new_radius_multier = None, curve_children = None):
    """Refreshes transformations for all objects assigned to this curve."""
    if not curve_links.has_followers(curve_obj):
        return
    if curve_links.GUIDE in curve_obj:
        curve_assembly.ensure_path(curve_obj)
    
    val_data = curve_obj.get("val_data",None)
    total_length = curve_obj.get("total_length",None)
    if val_data is None:
        val_data, total_length = curve_utils.build_curve_eval_data(curve_obj, resolution=16)
    
    if new_radius_multier is not None:
        curve_obj[Curve.PROP_RADIUS_MULTIPLIER] = new_radius_multier
    
    if curve_children is None:
        children = get_all_curve_children(curve_obj)
    else:
        children = curve_children

    if not children:
        return
        
    if distribution.KEY in curve_obj:
        limit=distribution.max_pitch(curve_obj,total_length*abs(curve_obj.matrix_world.to_scale().x),len(children),curve_obj.bbe_curve)
        if distribution.pitch(curve_obj)>limit+1e-6:distribution.set_pitch(curve_obj,limit)
    curve_utils.calculate_curve_factors(curve_obj, children)
    # the curve's own scale and multipliers are the same for every child, so
    # they get read here rather than once per object down in the loop
    curve_context = curve_utils.build_curve_context(curve_obj)
    curve_name = curve_obj.name
    reduction = curve_obj.bbe_curve.taper / (100 * max(1, len(children) - 1))
    axes=(list(curve_utils.curve_world_tangents(curve_obj,[o.get('curve_factor',0) for o in children]))
          if Curve.PROP_SOURCE_TRANSFORM in curve_obj and abs(curve_obj.bbe_curve.twist)>1e-8 else [None]*len(children))
    anchor=Vector(curve_obj['bbe_edge_anchor']) if 'bbe_edge_anchor' in curve_obj else None
    for index, obj in enumerate(children):
        if curve_links.parent_name(obj) == curve_name:
            if curve_links.GUIDE in curve_obj and obj.get(curve_links.SLOT) != index:
                obj[curve_links.SLOT] = index
            taper = 1 - index * reduction
            if abs(obj.get("bbe_taper_factor", 1) - taper) > 1e-7:
                obj["bbe_taper_factor"] = taper
            curve_utils.apply_curve_twist(obj,curve_obj,distribution.twist_at(curve_obj,index,len(children),curve_obj.bbe_curve),axes[index])
            curve_utils.update_obj_transformations(
                obj, curve_obj, val_data, total_length, curve_context
            )
            if anchor is not None:
                offset=-(obj.matrix_basis.to_3x3() @ anchor)
                if (obj.delta_location-offset).length_squared>1e-14:
                    obj.delta_location=offset
            

def remember_source_transform(curve_obj, source_obj):
    """Snapshot the seed's evaluated world orientation/scale, never its location."""
    # Do not trigger depsgraph handlers while a curve is partly initialized.
    matrix = source_obj.matrix_world.copy()
    matrix.translation = (0, 0, 0)
    curve_obj[Curve.PROP_SOURCE_TRANSFORM] = [v for row in matrix for v in row]


def get_source_curve_alignment(curve_obj, source_obj):
    """Calibrate the seed against Blender's actual path frame at offset zero.

    Keep following the curve normally. Only replace the old hard-coded pi X
    rotation with a local offset that makes the first copy face like the seed.
    Call before adding CurveID/partially initializing a new curve.
    """
    curve_assembly.ensure_path(curve_obj)
    source_matrix = source_obj.matrix_world.copy()
    probe = bpy.data.objects.new("NMS Curve Alignment Probe", None)
    bpy.context.scene.collection.objects.link(probe)
    try:
        constraint = probe.constraints.new(type='FOLLOW_PATH')
        constraint.target = curve_obj
        constraint.use_fixed_location = True
        constraint.use_curve_follow = True
        constraint.offset_factor = 0.0
        bpy.context.view_layer.update()
        # The path can inherit a reflection from the guide or its parent.
        # Calibrate in the evaluated frame before decomposing its signed scale.
        frame = probe.matrix_world.to_3x3()
        if frame.determinant() == 0:
            raise ValueError("The curve guide has zero scale. Give each axis a nonzero scale.")
        local_basis = frame.inverted() @ source_matrix.to_3x3()
        rotation = local_basis.to_quaternion().normalized()
        spline = curve_obj.data.splines[0]
        points = spline.bezier_points if spline.bezier_points else spline.points
        start_radius = max(.00001, points[0].radius if points else 1.0)
        scale = [v / start_radius for v in local_basis.to_scale()]
        return list(rotation), scale
    finally:
        bpy.data.objects.remove(probe, do_unlink=True)


def set_source_curve_alignment(curve_obj, alignment):
    # Reseeding an 18.0.7 parallel array restores normal path-following.
    if Curve.PROP_SOURCE_TRANSFORM in curve_obj:
        del curve_obj[Curve.PROP_SOURCE_TRANSFORM]
    curve_obj[Curve.PROP_START_ALIGNMENT], curve_obj[Curve.PROP_START_SCALE] = alignment


def remember_asset(guide, seed):
    """Keep the asset used to rebuild an array separate from its alignment."""
    grouped = Group.PROP_GROUP_ID in seed
    guide[Curve.PROP_DUP_IS_GROUP] = grouped
    if grouped:
        Group.extract_cached_data(seed)
        guide[Curve.PROP_DUP_GROUP_ID] = seed[Group.PROP_GROUP_ID]
        guide[Curve.PROP_GROUP_CHILD_CACHE] = seed[Group.PROP_CHILD_CACHE]
        guide[Curve.PROP_DISPLAY_PIVOT_CACHE] = True
        guide[Curve.PROP_ORIGIN_MATRIX] = seed[Group.PROP_ORIGIN_MATRIX]
        guide.pop(Curve.PROP_DUP_OBJECT_ID, None)
    else:
        guide[Curve.PROP_DUP_OBJECT_ID] = seed[Part.PROP_OBJECT_ID]
        for key in (Curve.PROP_DUP_GROUP_ID, Curve.PROP_GROUP_CHILD_CACHE,
                    Curve.PROP_DISPLAY_PIVOT_CACHE, Curve.PROP_ORIGIN_MATRIX):
            guide.pop(key, None)
    if Part.PROP_USER_DATA in seed:
        guide[Curve.PROP_DUP_USER_DATA] = seed[Part.PROP_USER_DATA]
    else:
        guide.pop(Curve.PROP_DUP_USER_DATA, None)


def duplicate_along_curve( bpy_object, curve, number_of_duplicates=10, radius_multiplier=1.0, existing_objs=None):
    # Persist the requested count before a depsgraph update can rebuild this
    # curve. Without it the update handler treats a new curve as zero objects.
    curve[Curve.PROP_OBJECTS_COUNT] = number_of_duplicates

    if curve_links.has_followers(curve):
        curve_utils.normalise_curve_scale(curve)
    
    if not curve.get(Curve.PROP_IS_INITIALISED, False):
        if curve_pivot.eligible(curve):
            curve[curve_pivot.GUIDE_CENTERED] = True
        curve_utils.half_the_weight_points(curve)
        curve[Curve.PROP_IS_INITIALISED] = True
        
    curve[curve_links.LINKED if curve_links.GUIDE in curve else Curve.PROP_HAS_LINKED_OBJECTS] = True
    curve[Curve.PROP_RADIUS_MULTIPLIER] = radius_multiplier
    from ..curve_studio import length
    distribution.prepare(curve,length(curve),number_of_duplicates,curve.bbe_curve)
    number_of_duplicates=min(number_of_duplicates,distribution.capacity(curve,length(curve),curve.bbe_curve))
    curve[Curve.PROP_OBJECTS_COUNT]=number_of_duplicates
    
    if Curve.PROP_INITIAL_CURVE_SCALE not in curve:
        curve[Curve.PROP_INITIAL_CURVE_SCALE] = curve.scale.x
    
    if bpy_object is not None:
        remember_asset(curve, bpy_object)

    # Gather all bpy_objects currently following this curve. A caller that has
    # already grouped the whole scene by curve can hand its list in and skip the
    # scan, which is 2.7 ms on a 5000 part base.
    if existing_objs is None:
        existing_objs = get_all_curve_children(curve)
    if existing_objs is None:
        existing_objs = []
    if existing_objs:
        curve_assembly.prepare_edit(curve, existing_objs)
    current_count = len(existing_objs)
    
    # here we check if number of objects needed on curve are more or less than previously duplicated objects.
    # if number objects previously duplicated is more than what we need on curve, we remove extra objects
    if number_of_duplicates < current_count:
        remove_count = current_count - number_of_duplicates
        removeobjects_from_curve(remove_count, existing_objs)
                
    # Add additional obejcts if needed to reach desired number of objects
    elif number_of_duplicates > current_count:
        add_count = number_of_duplicates - current_count
        add_objects_to_curve(add_count,curve, existing_objs,bpy_object)

    curve_assembly.attach(curve, existing_objs)
    update_curve_children(curve, radius_multiplier, existing_objs)
    return existing_objs

def removeobjects_from_curve(number_to_remove, existing_objs):
    """Take the last few followers back off the curve.

    bpy.data.objects.remove costs about 4 ms a call on a big scene because each
    one re-syncs the whole thing. batch_remove does the lot in a single pass -
    dropping 60 objects went from 256 ms to 12 ms - which is what made the count
    slider stutter on the way down.
    """
    if number_to_remove <= 0:
        return

    # trim off the tail, keeping the order of what is left
    keep_count = max(0, len(existing_objs) - number_to_remove)
    doomed = existing_objs[keep_count:]
    del existing_objs[keep_count:]

    if doomed:
        _remove_followers(doomed)


def _remove_followers(doomed):
    from .. import repeat_removal
    retired = {obj.session_uid for obj in doomed}
    bpy.data.batch_remove(doomed)
    repeat_removal.forget_followers(retired)

def lock_source_transform(obj):
    # Old parallel rows keep world orientation and size even on rotated guides.
    orientation = obj.constraints.new(type='LIMIT_ROTATION')
    orientation.name = Curve.ROTATION_CONSTRAINT
    orientation.owner_space = 'WORLD'
    orientation.use_limit_x = orientation.use_limit_y = orientation.use_limit_z = True
    size = obj.constraints.new(type='LIMIT_SCALE')
    size.name = Curve.SCALE_CONSTRAINT
    size.owner_space = 'WORLD'
    for axis in 'xyz':
        setattr(size, 'use_min_'+axis, True)
        setattr(size, 'use_max_'+axis, True)
    curve_utils.update_source_transform_constraints(obj)


def add_objects_to_curve(number_to_add, curve, existing_objs, bpy_object = None):
    linked_curve_obj_col = curve_assembly.extension_collection(existing_objs)
    for _ in range(number_to_add):
        if len(existing_objs) == 0:
            if bpy_object is not None:
                new_obj = bpy_object.copy()
                # An fbx proxy keeps its colour on the mesh's material, so it
                # needs its own copy - otherwise recolouring the curve would
                # recolour whatever object was picked to seed it. A high res
                # part keeps its colour on the object, so it can stay on the one
                # shared library mesh and every curve made this way stops adding
                # another copy of it to the file.
                if not materials_v2.is_high_res(bpy_object):
                    new_obj.data = bpy_object.data.copy()
                for constraint in list(new_obj.constraints):
                    new_obj.constraints.remove(constraint)
                    
                if curve[Curve.PROP_DUP_IS_GROUP] is True:
                    new_obj[Group.PROP_GROUP_ID] = curve[Curve.PROP_DUP_GROUP_ID]
                    if Curve.PROP_DUP_USER_DATA in curve:
                        new_obj[Part.PROP_USER_DATA] = curve[Curve.PROP_DUP_USER_DATA] 
            else:
                if curve[Curve.PROP_DUP_IS_GROUP] is True:
                    ensure_group_display_cache(curve)
                    child_cache = curve[Curve.PROP_GROUP_CHILD_CACHE]
                    origin_matrix = Group.str_to_matrix(curve[Curve.PROP_ORIGIN_MATRIX])
                    if origin_matrix is None:
                        origin_matrix = Group.get_default_origin_matrix()
                    
                    new_obj = Group.deserialise_to_group(BUILDER, child_cache, origin_matrix)
                    new_obj[Group.PROP_GROUP_ID] = curve[Curve.PROP_DUP_GROUP_ID]
                    
                    if Curve.PROP_DUP_USER_DATA in curve:
                        new_obj[Part.PROP_USER_DATA] = curve[Curve.PROP_DUP_USER_DATA]
                    
                else:
                    object_id = curve[Curve.PROP_DUP_OBJECT_ID]
                    user_data = curve[Curve.PROP_DUP_USER_DATA]
                    new_item = builder_v2.add_part(
                        object_id, user_data=user_data, builder_object=BUILDER
                    )
                    new_obj = new_item.object
                    
            if Curve.PROP_DUP_USER_DATA in curve:    
                material.restore_material(new_obj, curve[Curve.PROP_DUP_USER_DATA])
                
            if curve.get(curve_pivot.GUIDE_CENTERED) and curve_pivot.eligible(curve):
                curve_pivot.center_follower(
                    new_obj, private_mesh=bpy_object is not None and not materials_v2.is_high_res(bpy_object))
                if 'GroupID' in new_obj:
                    curve[Curve.PROP_GROUP_CHILD_CACHE] = new_obj[Group.PROP_CHILD_CACHE]

            constraint = new_obj.constraints.new(type='FOLLOW_PATH')
            constraint.target = curve
            constraint.use_fixed_location = True
            preserve_transform = Curve.PROP_SOURCE_TRANSFORM in curve
            constraint.use_curve_follow = not preserve_transform
            if preserve_transform:
                constraint.use_curve_radius = False
            
            curve_links.link_follower(new_obj, curve)
            new_obj[Curve.PROP_BASE_SCALE] = 1.0
            if 'bbe_curve_roll' in new_obj:del new_obj['bbe_curve_roll']
            if preserve_transform:
                values = curve[Curve.PROP_SOURCE_TRANSFORM]
                matrix = Matrix([values[i:i+4] for i in range(0, 16, 4)])
                # The path supplies world positions only. Remove inherited
                # parenting/delta transforms so they cannot rotate/scale copies.
                new_obj.parent = None
                new_obj.delta_location = (0, 0, 0)
                new_obj.delta_rotation_euler = (0, 0, 0)
                new_obj.delta_rotation_quaternion = (1, 0, 0, 0)
                new_obj.delta_scale = (1, 1, 1)
                new_obj.rotation_mode = 'XYZ'
                new_obj.matrix_basis = matrix
                new_obj[Curve.PROP_SOURCE_SCALE] = list(new_obj.scale)
                lock_source_transform(new_obj)
            elif Curve.PROP_START_ALIGNMENT in curve:
                new_obj.parent = None
                new_obj.delta_location = (0, 0, 0)
                new_obj.delta_rotation_euler = (0, 0, 0)
                new_obj.delta_rotation_quaternion = (1, 0, 0, 0)
                new_obj.delta_scale = (1, 1, 1)
                new_obj.rotation_mode = 'XYZ'
                new_obj.rotation_euler = Quaternion(curve[Curve.PROP_START_ALIGNMENT]).to_euler('XYZ')
                new_obj[Curve.PROP_SOURCE_SCALE] = list(curve[Curve.PROP_START_SCALE])
            else:
                new_obj.rotation_euler = (math.pi,0,0)
            new_obj.location = (0,0,0)
            new_obj.hide_select = False
            
            collection_utils.move_object_into_collection(linked_curve_obj_col, new_obj)
            
        else :
            new_obj = existing_objs[-1].copy()
            if new_obj.pop(curve_follow.STATION,None) is not None:
                new_obj.location = (0,0,0)
            curve_links.link_follower(new_obj, curve)
            linked_curve_obj_col.objects.link(new_obj)
            
        new_obj.hide_viewport = False
        existing_objs.append(new_obj)


# check if given object is a supported curve or not
def is_bezier_or_nurbs_path(curve):
    if not curve or curve.type != 'CURVE':
        return False
    for spline in curve.data.splines:
        if spline.type in {'BEZIER', 'NURBS'}:
            return True
    return False

        
def clear_follower_properties(obj):
    for key in (curve_follow.STATION, curve_links.SLOT, 'curve_parent', 'bbe_curve_parent', 'curve_factor', 'bbe_curve_roll',
                Curve.PROP_BASE_SCALE, Curve.PROP_RADIUS, Curve.PROP_SOURCE_SCALE):
        if key in obj:
            del obj[key]


def detach_follower(obj, guide, world, *, edge_anchor=False):
    """Bake a follower, or its clipboard copy, at its evaluated pose."""
    curve_follow.forget(obj.session_uid)
    clear_follower_properties(obj)
    for constraint in list(obj.constraints):
        if ((constraint.type == 'FOLLOW_PATH' and constraint.target == guide)
                or constraint.name in (Curve.ROTATION_CONSTRAINT, Curve.SCALE_CONSTRAINT)):
            obj.constraints.remove(constraint)
    if edge_anchor or (guide is not None and 'bbe_edge_anchor' in guide):
        obj.delta_location = (0, 0, 0)
    if obj.parent and obj.parent.get(curve_assembly.FRAME):
        obj.parent = None
        obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_world = world
    obj.hide_select = False
    obj.lock_location = (False, False, False)


def apply_curve_transforms_and_detach(curve, *, remember=True):
    """
    Bakes the visual transforms created by the FOLLOW_PATH constraint into actual 
    loc/rot/scale data, then deletes the constraint so objects stay in place.
    """
    if not is_bezier_or_nurbs_path(curve):
        raise TypeError("Please provide a valid curve object.")
    
    bpy.context.view_layer.update()
    duplicates = [obj for obj in bpy.context.scene.objects
                  if curve_links.parent_name(obj) and follows_guide(obj, curve)]
    poses = curve_assembly.evaluated_poses(curve, duplicates)
    if remember:
        from .. import curve_reconnect
        curve_reconnect.remember_detach(curve,duplicates)
    for obj, world in zip(duplicates, poses):
        detach_follower(obj, curve, world)
    curve_assembly.route_followers(duplicates, linked=False)

    curve_assembly.remove_frame(curve)
    curve_props_to_delete = [
        distribution.KEY,
        'bbe_edge_anchor', 'bbe_edge_skip_source',
        Curve.PROP_CURVE_ID,
        Curve.PROP_HAS_LINKED_OBJECTS,
        curve_links.GUIDE,
        curve_links.LINKED,
        Curve.PROP_DUP_OBJECT_ID,
        Curve.PROP_DUP_USER_DATA,
        Curve.PROP_RADIUS_MULTIPLIER,
        Curve.PROP_OBJECTS_COUNT,
        Curve.PROP_DENSITY_STEP,
        Curve.PROP_SOURCE_TRANSFORM,
        Curve.PROP_START_ALIGNMENT,
        Curve.PROP_START_SCALE,
    ]
    
    for prop in curve_props_to_delete:
        if prop in curve:
            del curve[prop]
        
    curve.hide_select = False
    from .. import repeat_removal
    repeat_removal.forget_followers({obj.session_uid for obj in duplicates})
    return curve, duplicates

def select_parent_curve(object):
    parent_curve_name = curve_links.parent_name(object)
    if parent_curve_name is None:
        return
    
    parent_curve = bpy.data.objects.get(parent_curve_name)
    if parent_curve is not None and not parent_curve[Curve.PROP_PARENT_SELECTED]:
        parent_curve.hide_select = False
        parent_curve[Curve.PROP_PARENT_SELECTED] = True
    return parent_curve
            
# select all children of curve present
# make all children linked to curve selectable and make curve unselectable
def follows_guide(obj, guide):
    return any(c.type == 'FOLLOW_PATH' and c.target == guide for c in obj.constraints)


def selected_followers_with_guide(objects):
    """A selected guide already transports these objects through Follow Path."""
    guides = {obj.name: obj for obj in objects if obj.type == 'CURVE'}
    if not guides:
        return {}
    followers = {}
    for obj in objects:
        name = curve_links.parent_name(obj)
        guide = guides.get(name)
        if guide is not None and follows_guide(obj, guide):
            followers[obj] = guide
    return followers


def select_children_of_curve(curve):
    if not is_bezier_or_nurbs_path(curve):
        return
    
    children = []
    for obj in bpy.context.scene.objects:
        if curve_links.parent_name(obj) and follows_guide(obj, curve):
            if curve_links.parent_name(obj) != curve.name:
                curve_links.link_follower(obj, curve)
            obj.hide_select = False
            children.append(obj)
    curve_assembly.prepare_edit(curve, children)
    curve_utils.normalise_curve_scale(curve)
    bpy.context.view_layer.update()
    #curve["initial_curve_scale"] = 1
    
    # Curve Studio guides must remain clickable while their objects are edited.
    curve.hide_select = False
    curve[Curve.PROP_PARENT_SELECTED] = False
    #blend_utils.select(children)
    return children
    
def get_all_curve_children(curve_obj):
    if curve_obj is None:
        return None
    
    if not curve_links.guide_id(curve_obj):
        return None
    
    name = curve_obj.name
    return _path_order([obj for obj in get_follower_objects()
                        if curve_links.parent_name(obj) == name and follows_guide(obj, curve_obj)])
    
# return objects if object is a curve and has lihked objects
# or object is not curve, check if it is part of a curve, and returh curve linked to it
def get_curve_or_linked_curve(obj):
    if obj is None:
        return None
    
    if is_bezier_or_nurbs_path(obj) and curve_links.has_followers(obj):
        return obj
    elif parent := curve_links.parent_name(obj):
        return bpy.data.objects.get(parent)
    return None

# delete selected curve and children linked to it
def delete_curve_and_children(curve):
    if curve is None:
        raise TypeError("Selected object is None")
    
    if not is_bezier_or_nurbs_path(curve):
        raise TypeError("Object is not a curve")
    


    curve_assembly.remove_frame(curve)
    # Delete all linked objects first - in one batch, see removeobjects_from_curve
    doomed = [obj for obj in bpy.data.objects
              if curve_links.parent_name(obj) == curve.name]
    deleted_count = len(doomed)
    if doomed:
        _remove_followers(doomed)
    
    # try deleting the curve if it is outside collection
    try:
        bpy.data.objects.remove(curve, do_unlink=True)
    except Exception as e:
        pass

    return deleted_count

# replace curve objects on curve with source object provided
def replace_curve_object(curve_obj, source_obj, number_of_objects=None, radius_multiplier=None):
    alignment = get_source_curve_alignment(curve_obj, source_obj)
    new_curve_obj = curve_obj.copy()
    new_curve_obj.data = curve_obj.data.copy()
    curve_links.protect_guide(new_curve_obj)
    new_curve_obj[curve_links.GUIDE] = str(uuid.uuid4())
    
    for collection in curve_obj.users_collection:
        collection.objects.link(new_curve_obj)
    set_source_curve_alignment(new_curve_obj, alignment)
    if Curve.PROP_DENSITY_STEP in new_curve_obj:
        del new_curve_obj[Curve.PROP_DENSITY_STEP]
    if number_of_objects is not None:
        new_curve_obj[Curve.PROP_OBJECTS_COUNT] = number_of_objects
    if radius_multiplier is not None:
        new_curve_obj[Curve.PROP_RADIUS_MULTIPLIER] = radius_multiplier
    
    
    remember_asset(new_curve_obj, source_obj)
    sync_curves(new_curve_obj , curve_obj, duping_object_source= source_obj)
    
    return new_curve_obj, curve_obj

# reset a curve to its default stage and delete all clildren on it
def reset_curve(curve):
    if curve is None:
        raise TypeError("curve is None")
    
    if not is_bezier_or_nurbs_path(curve) or not curve_links.has_followers(curve):
        raise TypeError("object is not a valid curve")
    
    curve_obj, duplciates = apply_curve_transforms_and_detach(curve,remember=False)
    if duplciates:
        bpy.data.batch_remove(duplciates)
    return curve_obj

def adopt_duplicated_row(guide, original):
    """Complete the native Shift-D copy, retaining the parts Blender already made."""
    guide[(curve_links.GUIDE if curve_links.GUIDE in guide else Curve.PROP_CURVE_ID)] = str(uuid.uuid4())
    # Copies still carry the original name tag, but Blender has already remapped
    # their Follow Path targets. Support partially selected rows as well.
    sources = []
    existing = {}
    for part_obj in get_follower_objects():
        if curve_links.parent_name(part_obj) != original.name:
            continue
        if follows_guide(part_obj, original):
            sources.append(part_obj)
        elif follows_guide(part_obj, guide):
            existing.setdefault(part_obj.get('curve_factor'), []).append(part_obj)
    targets = []
    for source in sources:
        matches = existing.get(source.get('curve_factor'))
        if matches:
            target = matches.pop()
        else:
            target = source.copy()
            for collection in source.users_collection:
                collection.objects.link(target)
            for path in target.constraints:
                if path.type == 'FOLLOW_PATH' and path.target == original:
                    path.target = guide
        curve_links.link_follower(target, guide)
        targets.append(target)
    curve_assembly.attach(guide, targets)


def duplicate_curve(curve_obj):
    
    if curve_obj is None:
        return None
    
    new_curve_obj = curve_obj.copy()
    new_curve_obj.data = curve_obj.data.copy()
    curve_links.protect_guide(new_curve_obj)
    new_curve_obj[curve_links.GUIDE] = str(uuid.uuid4())
    parent_collection = collection_utils.get_parent_collection(curve_obj)
    parent_collection.objects.link(new_curve_obj)
    
    sync_curves(new_curve_obj, curve_obj)
    
    return new_curve_obj
    

def set_reflected_poses(guide, targets, poses):
    """Convert evaluated world poses back into editable Follow Path offsets."""
    for obj, desired in zip(targets, poses):
        # Blender supplies a different Follow Path frame at every offset.
        # Store the reflected pose relative to that frame so the copy stays editable.
        if Curve.PROP_SOURCE_TRANSFORM in guide:
            basis = desired.copy()
            delta = desired.translation - obj.matrix_world.translation
            basis.translation = obj.matrix_basis.translation + guide.matrix_world.to_3x3().inverted_safe() @ delta
        else:
            frame = obj.matrix_world @ obj.matrix_basis.inverted_safe()
            basis = frame.inverted_safe() @ desired
        obj.matrix_basis = basis
        if 'bbe_edge_anchor' in guide:
            offset = -(basis.to_3x3() @ Vector(guide['bbe_edge_anchor']))
            obj.delta_location = offset
            obj.location = basis.translation - offset
        obj[Curve.PROP_BASE_SCALE] = calculate_base_scale(guide, obj)
    if targets:
        first = targets[0]
        if Curve.PROP_START_ALIGNMENT in guide:
            guide[Curve.PROP_START_ALIGNMENT] = list(first.rotation_euler.to_quaternion())
            guide[Curve.PROP_START_SCALE] = list(first[Curve.PROP_SOURCE_SCALE])
        elif Curve.PROP_SOURCE_TRANSFORM in guide:
            matrix = Matrix.LocRotScale(Vector(), first.rotation_euler.to_quaternion(), first[Curve.PROP_SOURCE_SCALE])
            guide[Curve.PROP_SOURCE_TRANSFORM] = [v for row in matrix for v in row]


# mirror a curve and objects dupicated along it
def mirror_curve(build_tool,curve_obj, axis = "Z", center = None, auto_duplicate = False):
    if not is_bezier_or_nurbs_path(curve_obj):
        return None
    
    # Capture evaluated poses before an in-place reflection changes the path.
    if center is not None:
        bpy.context.view_layer.update()
        sources = sorted(get_all_curve_children(curve_obj), key=lambda obj: obj.get('curve_factor', 0))
        part_id = None if curve_obj[Curve.PROP_DUP_IS_GROUP] else curve_obj[Curve.PROP_DUP_OBJECT_ID]
        twin = part.Part.get_mirror_part_id(part_id) if part_id else None
        has_twin = twin in nice_name_dictionary
        poses = [mirror_utils.mirror_matrix_world_universal(
            part_id, curve_pivot.canonical_matrix(obj, obj.matrix_world), axis, center, has_twin
        ) for obj in sources]

    # Duplicate the object and its data block so they don't share identical vertices
    if auto_duplicate:
        new_curve_obj = curve_obj.copy()
        new_curve_obj.data = curve_obj.data.copy()
        curve_links.protect_guide(new_curve_obj)
        new_curve_obj[curve_links.GUIDE] = str(uuid.uuid4())
        parent_collection = collection_utils.get_parent_collection(curve_obj)
        parent_collection.objects.link(new_curve_obj)
    else:
        new_curve_obj = curve_obj
                    
    centered_meshes = {}
    #Apply the mathematical mirror to curve objects
    curve_utils.mirror_curve(new_curve_obj, axis, center)
    
    if new_curve_obj[Curve.PROP_DUP_IS_GROUP]:
        ensure_group_display_cache(new_curve_obj)
        # All this needs out of the group is two strings - the mirrored child
        # cache and the mirrored origin. It used to get them by building every
        # child as a real object, mirroring those, merging them into a mesh and
        # then deleting the mesh, which is about 60 ms of work thrown away.
        # mirror_cache_data does the same arithmetic straight on the cache.
        child_cache = new_curve_obj[Curve.PROP_GROUP_CHILD_CACHE]
        origin_matrix = Group.str_to_matrix(new_curve_obj[Curve.PROP_ORIGIN_MATRIX])

        new_child_cache, new_origin_matrix = Group.mirror_cache_data(
            child_cache, origin_matrix, axis, center
        )
        if new_child_cache is not None:
            new_curve_obj[Curve.PROP_GROUP_CHILD_CACHE] = new_child_cache
            new_curve_obj[Curve.PROP_ORIGIN_MATRIX] = json.dumps(
                [list(row) for row in new_origin_matrix]
            )

    else:
        # update objectID if mirror part of that object exist
        obj_id = new_curve_obj[Curve.PROP_DUP_OBJECT_ID]
        mirror_obj_id = part.Part.get_mirror_part_id(obj_id)
        mirror_part_exist =  mirror_obj_id in nice_name_dictionary.keys()
        if mirror_part_exist:
            new_curve_obj[Curve.PROP_DUP_OBJECT_ID] = mirror_obj_id
            # An in-place mirror reuses the existing follower objects. Updating
            # only the curve's seed ID left their mesh and exported IDs stale.
            if not auto_duplicate:
                for follower in get_all_curve_children(new_curve_obj):
                    BUILDER.mirror_part(follower, centered_meshes)
    
    # syncing curves will make objects duplicating on them have identical transformations
    if center is None:
        sync_curves(new_curve_obj, curve_obj, True, axis, from_mirror=True)
    else:
        if 'bbe_edge_anchor' in new_curve_obj:
            # Convert the source mesh contact point into the mirrored mesh frame.
            reflection = Matrix.Identity(4)
            index = 'XYZ'.index(axis)
            reflection[index][index] = -1
            relation = reflection @ mirror_utils.mirror_matrix_world_universal(
                part_id, Matrix.Identity(4), axis, Vector(), has_twin)
            new_curve_obj['bbe_edge_anchor'] = list(relation.inverted_safe() @ Vector(new_curve_obj['bbe_edge_anchor']))
        new_curve_obj.bbe_curve['twist'] = -curve_obj.bbe_curve.twist
        # Copy the actual followers, including each mesh variant, material,
        # per-object edits and path offset. Rebuilding from the ID can silently
        # switch proxy quality or replace customized meshes with stock assets.
        targets = []
        for source in sources:
            target = source
            if auto_duplicate:
                target = source.copy()
                for collection in source.users_collection:
                    collection.objects.link(target)
                for constraint in target.constraints:
                    if constraint.type == 'FOLLOW_PATH' and constraint.target == curve_obj:
                        constraint.target = new_curve_obj
                curve_links.link_follower(target, new_curve_obj)
                if has_twin:
                    BUILDER.mirror_part(target, centered_meshes)
            targets.append(target)
        if new_curve_obj[Curve.PROP_DUP_IS_GROUP] and targets:
            # A merged group's mesh and its export cache share the same frame.
            cache = new_curve_obj[Curve.PROP_GROUP_CHILD_CACHE]
            origin = new_curve_obj[Curve.PROP_ORIGIN_MATRIX]
            prototype = Group.deserialise_to_group(BUILDER, cache, Group.str_to_matrix(origin))
            if prototype is not None:
                for target in targets:
                    target.data = prototype.data
                    target[Group.PROP_CHILD_CACHE] = cache
                    target[Group.PROP_ORIGIN_MATRIX] = origin
                    target[Group.PROP_DISPLAY_PIVOT_CACHE] = True
                    target[Group.PROP_IS_MIRROR] = not target.get(Group.PROP_IS_MIRROR, False)
                bpy.data.objects.remove(prototype, do_unlink=True)
        curve_assembly.attach(new_curve_obj, targets)
        update_curve_children(new_curve_obj, curve_children=targets)
        bpy.context.view_layer.update()
        poses = [curve_pivot.centered_matrix(obj, pose) for obj, pose in zip(targets, poses)]
        set_reflected_poses(new_curve_obj, targets, poses)
    return new_curve_obj


# this function takes two curves as argument
# iterage over objects of source curve and copy transformations of those objects to their alternatives in target curve
# this in a way creates eact copy of these curves no matter how much obects have been manupulated by user
# do_mirror: this argument dictates if child objects need to be mirrored
# asix: this dictates which direction objects need to be mirrored
# last two objects dictate which function is calling them, 
def sync_curves(target_curve, source_curve, do_mirror = False, axis = None, from_mirror = False, duping_object_source = None):

    target_curve[curve_links.GUIDE if curve_links.GUIDE in target_curve else Curve.PROP_CURVE_ID] = str(uuid.uuid4())
    target_is_group =  target_curve.get(Curve.PROP_DUP_IS_GROUP,False)
    
    # all child objects of source curve
    source_dupe_objects = get_all_curve_children(source_curve) or []
    
    radius_multiplier = target_curve[Curve.PROP_RADIUS_MULTIPLIER]
    number_of_objects = target_curve[Curve.PROP_OBJECTS_COUNT]
    
    if duping_object_source is not None:
        duping_obejct = duping_object_source
    elif len(source_dupe_objects) > 0 and not from_mirror:
        duping_obejct = source_dupe_objects[0]
    else:
        duping_obejct = None
        
    # all child objects of parent curve
    target_dupe_obejcts = duplicate_along_curve(duping_obejct, target_curve, number_of_objects, radius_multiplier)
    
    
    if len(target_dupe_obejcts)>0 and not target_is_group:
        target = target_dupe_obejcts[0]
        material.restore_material(target, target["UserData"])
        
    if Curve.PROP_DUP_USER_DATA in source_curve and duping_object_source is None:
        apply_color(target_curve, source_curve.get(Curve.PROP_DUP_USER_DATA,0))
        
    
    # these curves are almost identical
    # blender stores bpy.context.scene.objects in sorted order, so duplicated objects will alsmo match that order.
    # objects on same index will have save transformations
    for index,source in enumerate(source_dupe_objects):
        if duping_object_source is not None:
            # A new seed replaces old orientation/scale as well as mesh/ID.
            break
        if index >= len(target_dupe_obejcts):
            break
        
        target = target_dupe_obejcts[index]
        target.rotation_euler = source.rotation_euler.copy()
        target.scale = source.scale.copy()
        target.location = source.location.copy()
        if curve_follow.STATION in source:
            target[curve_follow.STATION] = source[curve_follow.STATION]
            curve_utils.update_object_factor(target,target_curve,source[curve_follow.STATION])
        if target.parent and target.parent.get(curve_assembly.FRAME) and source.parent and source.parent.get(curve_assembly.FRAME):
            target.matrix_parent_inverse = source.matrix_parent_inverse.copy()
        target[Curve.PROP_BASE_SCALE] = source[Curve.PROP_BASE_SCALE]
        if Curve.PROP_SOURCE_SCALE in source:
            target[Curve.PROP_SOURCE_SCALE] = list(source[Curve.PROP_SOURCE_SCALE])
            
        if do_mirror:
            target.location.x = -target.location.x
            target.rotation_euler.y = -target.rotation_euler.y
            target.rotation_euler.z = -target.rotation_euler.z
            
            if axis is not None and axis == "Z" and target_is_group:
                target.rotation_euler.x += math.pi
                target.rotation_euler.z += math.pi

        if Curve.PROP_SOURCE_TRANSFORM in target_curve:
            curve_utils.update_source_transform_constraints(target)
                
    

    if target_dupe_obejcts and Curve.PROP_SOURCE_TRANSFORM in target_curve:
        first = target_dupe_obejcts[0]
        matrix = Matrix.LocRotScale(
            (0, 0, 0), first.rotation_euler.to_quaternion(),
            first.get(Curve.PROP_SOURCE_SCALE, tuple(first.scale))
        )
        target_curve[Curve.PROP_SOURCE_TRANSFORM] = [v for row in matrix for v in row]
    if target_dupe_obejcts and Curve.PROP_START_ALIGNMENT in target_curve:
        first = target_dupe_obejcts[0]
        target_curve[Curve.PROP_START_ALIGNMENT] = list(first.rotation_euler.to_quaternion())
        target_curve[Curve.PROP_START_SCALE] = list(first[Curve.PROP_SOURCE_SCALE])

    # Refresh evaluation data for the newly synced children
    # update_curve_children(target_curve, radius_multiplier)
    
# scale of a child object of curve is mix of multiple products
# base scale is scale of object before getting influenced by curve's points
def calculate_base_scale(curve, obj):
    taper = obj.get("bbe_taper_factor", 1)
    if Curve.PROP_START_ALIGNMENT in curve:
        multiplier = (curve_utils.scale_multiplier(curve)
                      * curve[Curve.PROP_RADIUS_MULTIPLIER] * obj.get("radius", 1.0))
        scale = tuple(v / max(.00001, multiplier * taper) for v in obj.scale)
        previous = obj.get(Curve.PROP_SOURCE_SCALE, ())
        if len(previous) != 3 or any(abs(a-b) > 1e-6 for a,b in zip(previous, scale)):
            obj[Curve.PROP_SOURCE_SCALE] = scale
        return 1.0
    if Curve.PROP_SOURCE_TRANSFORM in curve:
        multiplier = max(.001, curve.get(Curve.PROP_RADIUS_MULTIPLIER, 1.0))
        scale = tuple(v / (multiplier * taper) for v in obj.scale)
        previous = obj.get(Curve.PROP_SOURCE_SCALE, ())
        if len(previous) != 3 or any(abs(a-b) > 1e-6 for a,b in zip(previous, scale)):
            obj[Curve.PROP_SOURCE_SCALE] = scale
        curve_utils.update_source_transform_constraints(obj)
        return 1.0
    curve_scale_multiplier = curve_utils.scale_multiplier(curve)
    radius_multiplier = curve[Curve.PROP_RADIUS_MULTIPLIER]
    point_radius = obj.get("radius",1.0)
    return obj.scale.x / max(1e-5, point_radius * radius_multiplier * curve_scale_multiplier * taper)

# change color of objects on curve
def apply_color(curve_obj, user_data):
    
    if curve_obj is None:
        return None
    
    if curve_links.has_followers(curve_obj) and is_bezier_or_nurbs_path(curve_obj):
        curve_obj[Curve.PROP_DUP_USER_DATA] = user_data
        for child_obj in bpy.context.scene.objects:
            if curve_links.parent_name(child_obj) == curve_obj.name:
                material.restore_material(child_obj, user_data)
                break
