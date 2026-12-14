"""Bind existing native parts to an editable Shape Studio surface.

The guide mesh holds the control points. Each member keeps its ordinary game
mesh and its rest placement relative to the guide. Moving a handle evaluates
rigid placements immediately, so save/export never needs a runtime handler.
"""
from functools import lru_cache
import json
import math

import bpy
from mathutils import Matrix, Vector

from . import builder_v2, part_controls, shape_bend_geometry as geometry, curve_assembly
from .group import Group
from . import shape_grid_refine as adaptive
from .utils import materials_v2
from .shape_layout import MAX_PARTS

RIG = "bbe_bend_surface"
LAYOUT = "bbe_bend_layout"
PIN = "bbe_bend_pin"
FILL = "bbe_bend_fill_gaps"
SLOT = "bbe_bend_slot"
REST = "bbe_bend_rest"


def selected_rig(context):
    obj = context.active_object
    if obj is None or not obj.select_get():
        return None
    if obj.get(RIG):
        return obj
    if obj.parent and obj.parent.get(RIG):
        return obj.parent
    return None


def selection_targets(context, objects):
    """Resolve a selected Shape Studio controller without releasing any pieces."""
    from . import shapes
    from .duplication_tools import repeat_targets
    selected = repeat_targets(objects)
    targets = []
    for obj in selected:
        if obj.get(shapes.HELPER):
            continue
        if obj.get(shapes.ROOT):
            targets.extend(shapes.shape_parts(obj))
        elif len(selected)==1 and shapes.INDEX in obj and obj.parent and obj.parent.get(shapes.ROOT):
            targets.extend(shapes.shape_parts(obj.parent))
        else:
            targets.append(obj)
    targets = tuple(dict.fromkeys(targets))
    roots = _shape_roots(targets)
    if not targets:
        raise ValueError('Select a 2D shape, a Builder group or at least two flat game parts.')
    if len(targets)==1 and not roots and not targets[0].get('GroupID'):
        raise ValueError('Select a 2D shape or group, or Shift-select at least two flat game parts.')
    if len(targets)==1 and not targets[0].get('GroupID'):
        raise ValueError('A bend needs at least two parts. For a one-piece shape, reduce Piece scale first.')
    if roots and any(obj.name not in context.view_layer.objects or not obj.visible_get(viewport=context.space_data)
                     for obj in targets):
        raise ValueError('Show all pieces of the 2D shape before bending it.')
    for obj in targets:
        _validate(obj, roots)
    return targets, roots


def _shape_roots(objects):
    from . import shapes
    roots = {obj.parent for obj in objects if shapes.INDEX in obj and obj.parent and obj.parent.get(shapes.ROOT)}
    for root in roots:
        if root.bbe_shape.dimension != 'D2':
            raise ValueError('Choose a flat 2D shape. For a 3D shell, use Shape Studio > Deform.')
        if root.library or root.override_library or root.animation_data or root.constraints or root.parent:
            raise ValueError('Choose an editable 2D shape without an external parent, animation or constraints.')
        pieces = set(shapes.shape_parts(root))
        if not pieces.issubset(objects):
            raise ValueError('Select the whole 2D shape, or click just one of its pieces to use the entire shape.')
        if set(root.children) != pieces:
            raise ValueError('This shape has additional attachments. Release them before bending it.')
    return roots


def _validate(obj, roots, *, parents=None):
    if obj.type != 'MESH' or not (obj.get('ObjectID') or obj.get('GroupID')):
        raise ValueError('Select loose game parts or a Builder group.')
    if obj.library or obj.override_library or obj.animation_data:
        raise ValueError(f'{obj.name} needs to be an editable, unanimated game part.')
    from .duplication_tools import repeat_guide
    from .utils.curve import Curve
    repeat = repeat_guide(obj)
    path = next((c for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target), None)
    if path and path.target != repeat:
        action = 'Release Parts' if path.target.get('bbe_bound_parts') else 'Builder > Ungroup'
        raise ValueError(f'{obj.name} follows {path.target.name}. Select its guide and use {action} first.')
    other_parent = obj.parent and obj.parent not in roots and not (repeat and obj.parent.get(curve_assembly.FRAME))
    other_constraints = any(not repeat or not (
        (con.type == 'FOLLOW_PATH' and con.target == repeat)
        or con.name in (Curve.ROTATION_CONSTRAINT, Curve.SCALE_CONSTRAINT)
    ) for con in obj.constraints)
    if other_parent or other_constraints or ((parents is None or obj in parents) and
            any(c.get('ObjectID') or c.get('GroupID') for c in obj.children_recursive)):
        raise ValueError(f'{obj.name} is already attached. Release it from its existing assembly first.')
    if abs(obj.matrix_world.to_3x3().determinant()) < 1e-15:
        raise ValueError(f'{obj.name} has a zero scale.')


def _records(objects):
    records = []
    roots = _shape_roots(objects)
    for obj in objects:
        _validate(obj, roots)
        if obj.get('GroupID'):
            cache, _ = Group.extract_cached_data(obj, read_only=True)
            if not cache:
                raise ValueError(f'{obj.name} has no Builder group members.')
            for name, entry in cache.items():
                if not entry.get('ObjectID') or not entry.get('matrix_local'):
                    raise ValueError(f'Incomplete group member in {obj.name}: {name}')
                records.append((obj, entry, Group.restore_matrix_world(obj, entry)))
        else:
            records.append((obj, None, obj.matrix_world.copy()))
    if len(records) < 2:
        raise ValueError('Select at least two parts, or a group containing two or more parts.')
    if len(records) > MAX_PARTS:
        raise ValueError(f'A bend surface supports up to {MAX_PARTS:,} parts.')
    return records


def _mesh_faces(obj, depsgraph):
    mesh = obj.evaluated_get(depsgraph).data
    verts = [v.co.copy() for v in mesh.vertices]
    return [[verts[i] for i in p.vertices] for p in mesh.polygons]


def _transform(faces, matrix):
    return [[matrix @ co for co in polygon] for polygon in faces]


def _part_faces(context, records, inverse):
    """Preview groups from cached native placements without dismantling the group."""
    graph = context.evaluated_depsgraph_get()
    prototypes = {}
    proxy_cache = {}
    faces = []
    initial_selection = context.selected_objects[:]
    active = context.view_layer.objects.active
    try:
        for obj, entry, world in records:
            if entry is None:
                part_faces = _mesh_faces(obj, graph)
            else:
                key = (entry['ObjectID'], entry.get('Message'), materials_v2.is_high_res(obj),
                       json.dumps(entry.get('display', {}), sort_keys=True))
                if key not in prototypes:
                    source = builder_v2.new_merge_source(
                        key[0], obj.get('UserData', entry.get('UserData', 0)), high_res=key[2],
                        proxy_cache=proxy_cache, message=key[1])
                    if source is None:
                        raise ValueError(f'The model for {key[0]} could not be loaded.')
                    try:
                        part_controls.restore_display(source, entry)
                        context.view_layer.update()
                        prototypes[key] = _mesh_faces(source, graph)
                    finally:
                        bpy.data.objects.remove(source, do_unlink=True)
                part_faces = prototypes[key]
            faces.append(_transform(part_faces, inverse @ world))
    finally:
        if prototypes or any(entry is not None for _,entry,_ in records):
            for obj in context.selected_objects:
                obj.select_set(False)
            for obj in initial_selection:
                obj.select_set(True)
            context.view_layer.objects.active = active
    return faces


def prepare(context, objects, origin, normal, direction=None, *, columns=2):
    context.view_layer.update()
    from .duplication_tools import repeat_targets
    objects = repeat_targets(objects)
    records = _records(objects)
    origin = Vector(origin)
    inverse = Matrix.Translation(-origin)
    patches = _part_faces(context, records, inverse)
    root = objects[0].parent
    rectangular = bool(columns>2 and root and root.get('bbe_shape_kind')=='RECTANGLE'
                       and all(obj.parent==root for obj in objects))
    if rectangular and direction is None:
        # Use the local axes even for a perfectly square, rotated sheet.
        axis = 0 if root.bbe_shape.width>root.bbe_shape.depth else 1
        direction = root.matrix_world.col[axis].to_3d()
    surface_data = geometry.fit(patches, Vector((0, 0, 0)), normal, direction,
                                columns=columns, rectangular=rectangular)
    return dict(objects=objects, records=records, surface=surface_data, origin=origin,
                grid=[Vector(p) + origin for p in surface_data['grid']],
                outline=[[Vector(p) + origin for p in edge] for edge in surface_data['outline']],
                seams=[[Vector(p) + origin for p in edge] for edge in surface_data['seams']])


def _new_guide(context, preview):
    points = preview['surface']['grid']
    # Store the editable points without drawing a second object over the parts.
    mesh = bpy.data.meshes.new('Bend Surface Points')
    mesh.from_pydata(points, [], [])
    mesh.update()
    guide = bpy.data.objects.new('Bend Surface', mesh)
    context.collection.objects.link(guide)
    guide[RIG] = True
    guide[LAYOUT] = json.dumps(preview['surface'], separators=(',', ':'))
    guide[PIN] = 'NONE' if preview['surface'].get('columns',2)>2 else 'START'
    guide.location = preview['origin']
    guide.show_in_front = True
    guide.hide_render = True
    guide.display_type = 'WIRE'
    guide.color = (.20, .82, 1., 1.)
    return guide


def _rest(obj, slot, matrix):
    obj[SLOT] = slot
    obj[REST] = [v for row in matrix for v in row]


def _remove_guide(guide):
    mesh = guide.data
    bpy.data.objects.remove(guide, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def commit(context, preview):
    context.view_layer.update()
    # A preview can outlive a rename, deletion or an external transform.
    try:
        records = _records(preview['objects'])
    except ReferenceError as error:
        raise ValueError('The selection changed. Pick the surface again.') from error
    if (len(records) != len(preview['records']) or
            any(obj != old[0] or entry != old[1] or world != old[2]
                for (obj, entry, world), old in zip(records, preview['records']))):
        raise ValueError('The selection changed. Pick the surface again.')
    from . import shapes, shape_layers
    roots = _shape_roots(preview['objects'])
    made, parts, groups = [], [], set()
    attached = []
    rig = None
    try:
        with materials_v2.defer_shared_data():
            for obj, entry, world in records:
                if entry is not None:
                    groups.add(obj)
                    obj = Group.restore_member(obj, entry, world)
                    made.append(obj)
                parts.append(obj)
        rig = _new_guide(context, preview)
        ids = {obj.get('ObjectID') for obj in parts}
        rig[adaptive.AUTO] = preview['surface'].get('columns',2)>2 and len(ids)==1 and None not in ids
        rig[FILL] = preview['surface'].get('columns',2)>2 and len(ids)==1 and None not in ids
        # Release a legacy repeat only once the picked face and all group members
        # are ready. Simply hovering, cancelling or hitting an invalid side is inert.
        from .duplication_tools import finish_selected_repeats
        finish_selected_repeats(context, preview['objects'], keep_targets=True)
        context.view_layer.update()
        inverse = rig.matrix_world.inverted()
        for i, (obj, (_, _, world)) in enumerate(zip(parts, records)):
            attached.append((obj, obj.parent, obj.matrix_parent_inverse.copy(), obj.matrix_basis.copy()))
            obj.parent = rig
            obj.matrix_parent_inverse = Matrix.Identity(4)
            local = inverse @ world
            # The setter for matrix_world may still see the previous parent
            # until Blender evaluates the new hierarchy. Set the known local pose.
            obj.matrix_basis = local
            _rest(obj, i, local)
        context.view_layer.update()
        # Transfer ownership only after every placement succeeded. Keep the
        # original controller and metadata intact throughout picking and fitting.
        if roots:
            for obj in parts:
                if shapes.INDEX in obj:
                    for key in (shapes.INDEX, shapes.FRAME, shape_layers.UV):
                        obj.pop(key, None)
                    for helper in obj.children_recursive:
                        helper.pop(shapes.HELPER, None)
        if groups or roots:
            bpy.data.batch_remove(groups | roots)
        return rig
    except Exception:
        for obj, parent, inverse, basis in attached:
            obj.parent = parent
            obj.matrix_parent_inverse = inverse
            obj.matrix_basis = basis
            obj.pop(SLOT, None)
            obj.pop(REST, None)
        if made:
            bpy.data.batch_remove(made)
        if rig:
            _remove_guide(rig)
        raise


def members(rig):
    return sorted((o for o in rig.children if SLOT in o), key=lambda o: o[SLOT])


def _rest_matrix(obj):
    values = obj[REST]
    return Matrix([values[i:i+4] for i in range(0, 16, 4)])


def rest_matrices(rig):
    return [_rest_matrix(obj) for obj in members(rig)]


@lru_cache(maxsize=8)
def _decode(value):
    return json.loads(value)


def surface(rig):
    return _decode(rig[LAYOUT])


def local_grid(rig):
    return [v.co.copy() for v in rig.data.vertices]


def grid(rig):
    world = rig.matrix_world
    return [world @ point for point in local_grid(rig)]


def set_pin(rig, pin):
    if pin not in {'START', 'END', 'NONE'}:
        raise ValueError('Choose the start, end, or no pin.')
    if pin == rig.get(PIN, 'START'):
        return
    # Building the hinge chain from the other end changes which seam residuals
    # get distributed first. Capture that translation difference so re-pinning
    # a bent sheet under the user's fingers never snaps it to another solution.
    parts = _members_checked(rig)
    layout,points = surface(rig),local_grid(rig)
    deltas = geometry.solve(layout, points, pin)
    rest = rest_matrices(rig)
    if rig.get(FILL, False):
        # The footprint fit is independent of hinge order. Preserve the rigid
        # solution separately so switching back after a pin change is reversible.
        previous = geometry.solve(layout, points, rig.get(PIN,'START'))
        poses = _placements(previous, rest, _pin_offsets(rig, len(parts), fill=False))
    else:
        poses = [adaptive.original(obj) for obj in parts]
    offsets = [pose.translation - (delta @ local).translation
               for pose, delta, local in zip(poses, deltas, rest)]
    rig['bbe_bend_pin_offsets'] = [value for vec in offsets for value in vec]
    rig[PIN] = pin


def _pin_offsets(rig, count, fill=None):
    if fill is None:
        fill = rig.get(FILL, False)
    values = None if fill else rig.get('bbe_bend_pin_offsets')
    if values is None or len(values) != 3 * count:
        return [Vector((0, 0, 0)) for _ in range(count)]
    return [Vector(values[i:i+3]) for i in range(0, len(values), 3)]


def _placements(deltas, rest, offsets):
    poses = []
    for delta, local, offset in zip(deltas, rest, offsets):
        pose = delta @ local
        pose.translation += offset
        poses.append(pose)
    return poses


def _members_checked(rig):
    parts = members(rig)
    if len(parts) != len(surface(rig)['polygons']) or any(obj[SLOT] != i for i, obj in enumerate(parts)):
        raise ValueError('The bend assembly has changed. Release its remaining parts and bind them again.')
    return parts


def set_grid(context, rig, world_points):
    parts = _members_checked(rig)
    inverse = rig.matrix_world.inverted_safe()
    current = local_grid(rig)
    points = [inverse @ Vector(p) for p in world_points]
    if len(current) != len(points) or any(not all(math.isfinite(x) for x in p) for p in points):
        raise ValueError('Invalid surface control positions.')
    pin = rig.get(PIN, 'START')
    cols = surface(rig).get('columns',2)
    if pin == 'START':
        points[:cols] = current[:cols]
    elif pin == 'END':
        points[-cols:] = current[-cols:]
    _apply_points(context, rig, parts, points, rig.get(FILL, False))
    if rig.data.users > 1:
        rig.data = rig.data.copy()
    for vertex, position in zip(rig.data.vertices, points):
        vertex.co = position
    rig.data.update()
    context.view_layer.update()
    return grid(rig)


def set_fill(context, rig, enabled):
    _apply_points(context, rig, _members_checked(rig), local_grid(rig), enabled)
    rig[FILL] = bool(enabled)
    context.view_layer.update()


def _apply_points(context, rig, parts, points, fill):
    deltas = geometry.solve(surface(rig), points, rig.get(PIN, 'START'), fill=fill)
    rest = [_rest_matrix(obj) for obj in parts]
    poses = _placements(deltas, rest, _pin_offsets(rig, len(parts), fill))
    for obj, pose in zip(parts, poses):
        obj.matrix_basis = pose
    adaptive.bend_update(context,rig,parts,poses,surface(rig),rest,final=False)


def refine(context,rig):
    """Rebalance the part count only at a committed edit boundary."""
    parts = _members_checked(rig)
    poses = [adaptive.original(o) for o in parts]
    return adaptive.bend_update(context,rig,parts,poses,surface(rig),rest_matrices(rig),final=True)


def set_refine(context,rig,enabled):
    if enabled and not adaptive.flat_eligible(_members_checked(rig)):
        raise ValueError('Auto refine needs matching thin panels.')
    previous = adaptive.enabled(rig)
    rig[adaptive.AUTO] = bool(enabled)
    try:
        return refine(context,rig)
    except Exception:
        rig[adaptive.AUTO] = previous
        raise


def resize_grid(context, rig, rows, columns):
    """Change control density independently of the underlying game parts."""
    import numpy as np
    if not (3 <= rows <= 15 and 3 <= columns <= 15):
        raise ValueError('Use 3 to 15 rows and columns.')
    parts = _members_checked(rig)
    old = surface(rig)
    shape = (-1,old.get('columns',2),3)
    rest = np.asarray(old['grid']).reshape(shape)
    current = np.asarray(local_grid(rig)).reshape(shape)
    u,v = np.meshgrid(np.linspace(0.,1.,rows),np.linspace(0.,1.,columns),indexing='ij')
    def sample(points):
        return geometry.samples(points,u.ravel(),v.ravel())[0].tolist()
    layout = dict(old,grid=sample(rest),columns=columns)
    layout['stations'] = geometry.coordinates(layout,layout['centers'])[0].tolist()
    points = sample(current)
    deltas = geometry.solve(layout,points,rig.get(PIN,'START'),fill=rig.get(FILL,False))
    poses = _placements(deltas,rest_matrices(rig),_pin_offsets(rig,len(parts)))
    mesh = bpy.data.meshes.new('Bend Surface Points')
    mesh.from_pydata(points,[],[])
    mesh.update()
    previous = rig.data
    rig.data = mesh
    rig[LAYOUT] = json.dumps(layout,separators=(',',':'))
    for obj,pose in zip(parts,poses):
        obj.matrix_basis = pose
    if previous.users == 0:
        bpy.data.meshes.remove(previous)
    adaptive.bend_update(context,rig,parts,poses,layout,rest_matrices(rig),final=False)
    context.view_layer.update()


def set_point(context, rig, index, world):
    points = grid(rig)
    points[index] = world
    return set_grid(context, rig, points)


def release(context, rig):
    if not rig or not rig.get(RIG):
        raise ValueError('Select a bend surface first.')
    context.view_layer.update()
    parts = members(rig)+[o for o in rig.children if adaptive.EXTRA in o]
    adaptive.release(rig)
    for obj in list(rig.children):
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = world
        obj.pop(SLOT, None)
        obj.pop(REST, None)
    _remove_guide(rig)
    context.view_layer.update()
    return parts


def _replacement(context, rig, index, replacements):
    parts = _members_checked(rig)
    if not 0 <= index < len(parts) or not replacements:
        raise ValueError('Select a part to refine.')
    if len(parts) - 1 + len(replacements) > MAX_PARTS:
        raise ValueError('This refinement exceeds the Shape Studio part budget.')
    repeated = parts[:index] + [parts[index]] * len(replacements) + parts[index+1:]
    rest = rest_matrices(rig)
    rest[index:index+1] = list(replacements)
    graph = context.evaluated_depsgraph_get()
    patches = [_transform(_mesh_faces(obj, graph), pose) for obj, pose in zip(repeated, rest)]
    old = surface(rig)
    updated = geometry.fit(patches, old['origin'], old['normal'], old['direction'], reference=old)
    deltas = geometry.solve(updated, local_grid(rig), rig.get(PIN, 'START'), fill=rig.get(FILL,False))
    offsets = _pin_offsets(rig, len(parts))
    offsets[index:index+1] = [offsets[index]] * len(replacements)
    return updated, rest, _placements(deltas, rest, offsets), offsets


def preview_replacement(context, rig, index, new_rest_matrices):
    updated, _, solved, _ = _replacement(context, rig, index, new_rest_matrices)
    return updated, solved


def replace_member(context, rig, index, new_rest_matrices):
    updated, rest, solved, offsets = _replacement(context, rig, index, new_rest_matrices)
    parts = members(rig)
    if any(adaptive.EXTRA in o for o in rig.children):
        # The explicit split becomes permanent. Recalculate its own detail
        # from the new base layout on the next drag, never from a quarter.
        adaptive.bend_update(context,rig,parts,[adaptive.original(o) for o in parts],
                             dict(surface(rig),pairs=[]),rest_matrices(rig),final=True)
    seed = parts[index]
    old = [(obj.matrix_basis.copy(), _rest_matrix(obj)) for obj in parts]
    old_data = rig[LAYOUT]
    old_offsets = list(rig.get('bbe_bend_pin_offsets', ()))
    made = []
    try:
        for _ in new_rest_matrices[1:]:
            obj = seed.copy()
            made.append(obj)
            for coll in seed.users_collection:
                coll.objects.link(obj)
        new = parts[:index+1] + made + parts[index+1:]
        for i, (obj, pose, result) in enumerate(zip(new, rest, solved)):
            _rest(obj, i, pose)
            obj.matrix_basis = result
        if old_offsets:
            rig['bbe_bend_pin_offsets'] = [v for offset in offsets for v in offset]
        rig[LAYOUT] = json.dumps(updated, separators=(',', ':'))
        context.view_layer.update()
        return new
    except Exception:
        if made:
            bpy.data.batch_remove(made)
        for i, (obj, (pose, ref)) in enumerate(zip(parts, old)):
            _rest(obj, i, ref)
            obj.matrix_basis = pose
        if old_offsets:
            rig['bbe_bend_pin_offsets'] = old_offsets
        rig[LAYOUT] = old_data
        raise

