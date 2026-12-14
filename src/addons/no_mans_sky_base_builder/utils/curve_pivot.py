"""Center curve copies in their display mesh while retaining native part frames."""
import json

import bpy
import numpy as np

from mathutils import Matrix, Vector

GUIDE_CENTERED = 'bbe_curve_centered_pivots'
CURVE_OFFSET = 'bbe_curve_mesh_center'
ENDPOINT_PARTS = {'U_POWERLINE', 'U_PIPELINE', 'U_PORTALLINE', 'U_BYTEBEATLINE', 'BASE_BUBPIPE'}


def eligible(guide):
    return 'bbe_edge_anchor' not in guide and guide.get('bbe_repeat_kind') not in {'AXIS', 'EDGE'}


def native_local_offset(obj):
    """Translate a native snap/socket coordinate into this object's display mesh."""
    from . import mirror_pivot
    offset = mirror_pivot.pivot(obj.get('ObjectID')) if mirror_pivot.is_normalized(obj) else Vector()
    if obj.type == 'MESH' and 'ObjectID' in obj and CURVE_OFFSET in obj.data:
        offset -= Vector(obj.data[CURVE_OFFSET])
    return offset


def canonical_matrix(obj, world):
    """Placement of the ordinary display mesh, before any curve-only shift."""
    if obj.type == 'MESH' and 'ObjectID' in obj and CURVE_OFFSET in obj.data:
        return world @ Matrix.Translation(-Vector(obj.data[CURVE_OFFSET]))
    return world


def centered_matrix(obj, canonical):
    if obj.type == 'MESH' and 'ObjectID' in obj and CURVE_OFFSET in obj.data:
        return canonical @ Matrix.Translation(Vector(obj.data[CURVE_OFFSET]))
    return canonical


def shifted_mesh(mesh, offset, cache, *, private_mesh=False):
    key = (mesh.session_uid, tuple(offset))
    if cache is not None and key in cache:
        return cache[key]
    result = mesh if private_mesh else mesh.copy()
    result.use_fake_user = False
    result.transform(Matrix.Translation(-offset), shape_keys=True)
    result[CURVE_OFFSET] = list(offset)
    result.update()
    if cache is not None:
        cache[key] = result
    return result


def assign_mesh(obj, mesh, cache=None):
    """Swap proxy quality or reload an asset without losing the display pivot."""
    old = obj.data
    if old is not None and CURVE_OFFSET in old and CURVE_OFFSET not in mesh:
        mesh = shifted_mesh(mesh, Vector(old[CURVE_OFFSET]), cache)
    obj.data = mesh
    if old is not None and old.users == 0 and CURVE_OFFSET in old:
        bpy.data.meshes.remove(old)


def mesh_center(mesh, cache):
    # Object.bound_box can still describe the previous mesh immediately after
    # a proxy/twin swap. Measure the actual datablock once per batch.
    key = ('curve_bounds', mesh.session_uid)
    if cache is not None and key in cache:
        return cache[key]
    coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get('co', coordinates)
    points = coordinates.reshape((-1, 3))
    center = Vector((points.min(axis=0) + points.max(axis=0)) * .5)
    if cache is not None:
        cache[key] = center
    return center


def center_follower(obj, meshes=None, *, private_mesh=False):
    if obj.type != 'MESH' or not obj.data.vertices or CURVE_OFFSET in obj.data:
        return False
    if obj.get('ObjectID') in ENDPOINT_PARTS:
        return False
    center = mesh_center(obj.data, meshes)
    if center.length_squared < 1e-12:
        return False
    if 'GroupID' in obj:
        from ..group import Group
        records, _ = Group.extract_cached_data(obj, read_only=True)
        if not records:
            return False
        shift = Matrix.Translation(-center)
        for entry in records.values():
            local = shift @ Matrix(entry[Group.PROP_MATRIX_LOCAL])
            entry[Group.PROP_MATRIX_LOCAL] = [list(row) for row in local]
        obj[Group.PROP_CHILD_CACHE] = json.dumps(records)
        obj[Group.PROP_DISPLAY_PIVOT_CACHE] = True
    obj.data = shifted_mesh(obj.data, center, meshes, private_mesh=private_mesh)
    return True
