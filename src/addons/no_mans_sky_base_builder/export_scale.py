"""Review the world-space scale of the parts sent to a game save."""
import json
import math
from dataclasses import dataclass

import bpy
from mathutils import Matrix
from . import cable_connections, forge_compat
from .group import Group
from .utils import materials_v2, mirror_utils


def uniform(values):
    return all(math.isclose(values[0], v, rel_tol=1e-5, abs_tol=1e-7) for v in values[1:])


def axis_lengths(matrix):
    return tuple(matrix.col[i].to_3d().length for i in range(3))


def object_scale(obj):
    return tuple(math.copysign(v, s) for v, s in zip(axis_lengths(obj.matrix_world), obj.scale))


@dataclass
class Issue:
    obj: object
    child: str
    pid: str
    values: tuple


def iter_issues(scene):
    for obj in scene.objects:
        if 'ObjectID' in obj:
            pid = obj['ObjectID'].lstrip('^')
            if pid not in cable_connections.KINDS:
                values = object_scale(obj)
                if uniform(values):
                    continue
                # A verified counterpart carries a uniform reflection in its mesh.
                if (pid in mirror_utils.GEOMETRY_RELATIONS and obj.matrix_world.is_negative
                        and uniform(tuple(abs(value) for value in values))):
                    continue
                yield Issue(obj, '', pid, values)
        elif 'GroupID' in obj:
            procedural = forge_compat.export_cache(obj)
            if procedural is not None:
                # Forge stores a single uniform scalar per point. Its object
                # transform is the editable source of any stretched placements.
                values = object_scale(obj)
                if procedural and not uniform(values):
                    pid = next(iter(procedural.values()))['ObjectID']
                    if pid not in cable_connections.KINDS:
                        yield Issue(obj, '', pid, values)
                continue
            cache, _ = Group.extract_cached_data(obj, read_only=True)
            for key, record in (cache or {}).items():
                pid = record['ObjectID'].lstrip('^')
                if pid in cable_connections.KINDS:
                    continue
                matrix = Group.restore_matrix_world(obj, record)
                if matrix is not None:
                    values = axis_lengths(matrix)
                    if not uniform(values):
                        yield Issue(obj, key, pid, values)


def apply_values(issue, values, context):
    if not all(math.isfinite(value) for value in values):
        raise ValueError('Enter a finite number for each scale.')
    obj = issue.obj
    if not issue.child:
        original = obj.scale.copy()
        try:
            if 0 in original:
                obj.scale = [s if s else 1 for s in original]
                context.view_layer.update()
            basis = obj.scale.copy()
            lengths = object_scale(obj)
            if any(length == 0 and value != 0 for length, value in zip(lengths, values)):
                raise ValueError('The parent collapses an axis. Correct the parent scale first.')
            obj.scale = [s * value / length if length else 0
                         for s, value, length in zip(basis, values, lengths)]
            context.view_layer.update()
            if not all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-7)
                       for a, b in zip(object_scale(obj), values)):
                raise ValueError('The object transform prevents these scale values.')
        except Exception:
            obj.scale = original
            context.view_layer.update()
            raise
        return
    if min(values) <= 0:
        raise ValueError('Enter positive lengths for grouped parts.')
    cache, _ = Group.extract_cached_data(obj, read_only=True)
    record = cache[issue.child]
    local = Matrix(record[Group.PROP_MATRIX_LOCAL])
    for axis, value in enumerate(values):
        direction = local.col[axis].to_3d()
        if not direction.length:
            direction = local.col[(axis+1)%3].to_3d().cross(local.col[(axis+2)%3].to_3d())
            if not direction.length:
                direction[axis] = 1
        length = (obj.matrix_world.to_3x3() @ direction).length
        if not length:
            raise ValueError('The group collapses an axis. Correct the group scale first.')
        for row in range(3):
            local[row][axis] = direction[row] * value / length
    record[Group.PROP_MATRIX_LOCAL] = [list(row) for row in local]
    previous = obj[Group.PROP_CHILD_CACHE]
    normalized = obj.get(Group.PROP_DISPLAY_PIVOT_CACHE)
    from . import BUILDER, part_controls
    detailed = materials_v2.is_high_res(obj)
    try:
        obj[Group.PROP_CHILD_CACHE] = json.dumps(cache)
        obj[Group.PROP_DISPLAY_PIVOT_CACHE] = True
        mesh, paint = Group._rebuild_group_mesh(obj, BUILDER, detailed)
        if mesh is None:
            raise ValueError('Could not rebuild the group preview.')
    except Exception:
        obj[Group.PROP_CHILD_CACHE] = previous
        if normalized is None:
            del obj[Group.PROP_DISPLAY_PIVOT_CACHE]
        else:
            obj[Group.PROP_DISPLAY_PIVOT_CACHE] = normalized
        raise
    old = obj.data
    obj.data = mesh
    part_controls.group_roof_modifier(obj)
    Group._apply_switched_colour(obj, detailed, paint)
    if not old.users:
        bpy.data.meshes.remove(old)
    context.view_layer.update()


def before_export(op, context):
    if op.scale_reviewed:
        return None
    try:
        if next(iter_issues(context.scene), None) is None:
            return None
    except ValueError as exc:
        op.report({'ERROR'}, str(exc))
        return {'CANCELLED'}
    return bpy.ops.bbe.review_export_scale('INVOKE_DEFAULT', route=op.bl_idname.replace('_OT_', '.').lower(),
        pinned=getattr(op, 'pinned', False), optimized=getattr(op, 'optimized', False))

