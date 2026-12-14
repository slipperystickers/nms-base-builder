"""Restore early bend surfaces fitted to an offset HD display mesh."""
import json

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from . import builder_v2, shape_bend as bend, shape_bend_geometry as geometry, undo_guard
from .part_overrides.fossil_models import resolve_model_id


def near_pick(surface):
    """The picked point must lie near at least one member of the fitted sheet."""
    origin = Vector(surface['origin'])
    for polygon in surface['polygons']:
        low = Vector([min(p[i] for p in polygon) for i in range(3)])
        high = Vector([max(p[i] for p in polygon) for i in range(3)])
        margin = max(1.e-4, (high-low).length * .35)
        if all(low[i]-margin <= origin[i] <= high[i]+margin for i in range(3)):
            return True
    return False


def restore(context, rig):
    previous = bend.surface(rig)
    if near_pick(previous):
        return False
    parts = bend._members_checked(rig)
    matches = {}
    swaps = []
    for part in parts:
        old = part.data
        key = (old, resolve_model_id(part))
        if key not in matches:
            matches[key] = builder_v2.translated_hd_replacement(*key)
        if matches[key] is not None:
            swaps.append((part, old, matches[key]))
    if not swaps:
        return False

    # Stage the replacements on the members first. Other users of the old mesh
    # retain it, and the guide is changed only after the corrected fit succeeds.
    poses = [part.matrix_basis.copy() for part in parts]
    old_layout = rig[bend.LAYOUT]
    old_grid = rig.data
    replacement = None
    try:
        for part, _, mesh in swaps:
            part.data = mesh
        context.view_layer.update()
        graph = context.evaluated_depsgraph_get()
        rest = bend.rest_matrices(rig)
        faces = [bend._transform(bend._mesh_faces(part, graph), matrix) for part, matrix in zip(parts, rest)]
        old_points = previous['grid']
        layout = geometry.fit(faces, previous['origin'], previous['normal'], rows=len(old_points)//previous.get('columns',2), columns=previous.get('columns',2))
        if not near_pick(layout):
            raise ValueError('The restored panels do not meet the picked face.')
        # Keep edits made to individual handles in the saved rig's coordinate system.
        points = [Vector(new) + (v.co - Vector(old)) for v, old, new
                  in zip(old_grid.vertices, old_points, layout['grid'])]
        deltas = geometry.solve(layout, points, rig.get(bend.PIN, 'START'), fill=rig.get(bend.FILL,False))
        replacement = bpy.data.meshes.new('Bend Surface Points')
        replacement.from_pydata(points, [], [])
        replacement.update()
        rig.data = replacement
        rig[bend.LAYOUT] = json.dumps(layout, separators=(',', ':'))
        for part, pose in zip(parts, bend._placements(deltas, rest, bend._pin_offsets(rig, len(parts)))):
            part.matrix_basis = pose
        context.view_layer.update()
    except Exception:
        for part, old, _ in swaps:
            part.data = old
        for part, pose in zip(parts, poses):
            part.matrix_basis = pose
        rig.data = old_grid
        rig[bend.LAYOUT] = old_layout
        if replacement and not replacement.users:
            bpy.data.meshes.remove(replacement)
        context.view_layer.update()
        raise
    if not old_grid.users:
        bpy.data.meshes.remove(old_grid)
    return True


def restore_loaded():
    if not undo_guard.history_ready():
        return .25
    context = bpy.context
    if context.view_layer is None:
        return
    for rig in list(context.view_layer.objects):
        if rig.type == 'MESH' and rig.get(bend.RIG) and rig.get(bend.LAYOUT) and len(rig.data.edges):
            try:
                restore(context, rig)
            except (ValueError, RuntimeError) as exc:
                print(f'BBE could not restore {rig.name}: {exc}')


@persistent
def schedule(*unused):
    if not bpy.app.timers.is_registered(restore_loaded):
        bpy.app.timers.register(restore_loaded, first_interval=.15)


def register():
    if schedule not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(schedule)
    schedule()


def unregister():
    if schedule in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(schedule)
    if bpy.app.timers.is_registered(restore_loaded):
        bpy.app.timers.unregister(restore_loaded)
