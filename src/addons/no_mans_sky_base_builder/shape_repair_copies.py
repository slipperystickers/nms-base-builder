"""Recover complete Shape Studio copies made by the old per-object mirror operator."""
import bpy
import numpy as np
from mathutils import Matrix

from . import shape_deform, shapes

from .shape_copies import FLIP_X as _X, MIRROR as _MIRROR

# Stored object transforms and shape frames pass through Blender float32 matrices.
_TOL = 2.e-5


def needs_repair(root):
    """Only offer repair for a controller with more generated pieces than slots."""
    if not root or not root.get(shapes.ROOT):
        return False
    count = root.get('bbe_shape_count', 0)
    children = root.children
    return (count > 0 and len(children) > count
            and sum(shapes.INDEX in p for p in children) > count)


def _editable(obj):
    return (obj.is_editable and not obj.constraints and not obj.animation_data
            and obj.name in bpy.context.view_layer.objects and len(obj.users_scene) == 1)


def _plain_controller(root):
    return (_MIRROR not in root and _editable(root) and not root.bbe_shape.tile_source
            and not root.get('bbe_sculpt_draft') and 'bbe_shape_mesh_tiles' not in root
            and root.matrix_world.determinant() > 0.)


def _layout_matches(owner, template, slots, frames):
    """Check actual layout, including openings and any non-consecutive slot IDs."""
    s = owner.bbe_shape
    planar = 'bbe_shape_planar_face' in owner
    try:
        if planar:
            footprint = owner['bbe_shape_planar_size']
            correction = shapes.decode(owner['bbe_shape_planar_face'])
        else:
            footprint, correction = shapes.part_face(template, s.face, with_depth=True)
        surface = shape_deform.surface(owner, s, footprint, correction, planar=planar)
        order = np.argsort(surface.slots)
        return (np.array_equal(np.asarray(surface.slots)[order], slots)
                and np.allclose(surface.matrices(s)[order], frames, rtol=0., atol=_TOL))
    except (ArithmeticError, IndexError, KeyError, RuntimeError, TypeError, ValueError):
        return False


def _fit_missing(world, frames, reflected, indices):
    """Recover one displaced or missing controller from a complete set of slots."""
    matches = []
    actual = world[indices]
    for mirror, layout in ((False, frames), (True, reflected)):
        local = layout[indices]
        # Each saved panel frame independently predicts the same controller.
        # Average out float32 roundoff, then check every panel, including rotation.
        try:
            estimate = (actual @ np.linalg.inv(local)).mean(axis=0)
        except np.linalg.LinAlgError:
            continue
        if not np.isfinite(estimate).all() or np.linalg.det(estimate[:3,:3]) <= 0.:
            continue
        position, rotation, scale = Matrix(estimate).decompose()
        # Shape Studio permits uniform scale. Never absorb shear or panel edits.
        pose = Matrix.LocRotScale(position, rotation, (sum(scale)/3,)*3)
        if np.allclose(np.asarray(pose) @ local, actual, rtol=0., atol=_TOL):
            matches.append((mirror, indices, pose))
    if len(matches) != 1:
        raise ValueError('The remaining pieces do not describe one unambiguous shape. No pieces moved.')
    return matches[0]


def _plan(root, parts, world, frames):
    count = root['bbe_shape_count']
    slots = np.array([p[shapes.INDEX] for p in parts])
    unique, first, counts = np.unique(slots, return_index=True, return_counts=True)
    if len(unique) != count or counts.min() < 2 or counts.min() != counts.max():
        raise ValueError('Each copy needs one complete set of shape pieces.')
    if not np.allclose(frames, np.repeat(frames[first], counts, axis=0), rtol=0., atol=_TOL):
        raise ValueError('The copies have inconsistent saved layouts.')
    if not _layout_matches(root, parts[0], unique, frames[first]):
        raise ValueError('The saved shape settings no longer match the pieces.')

    # A prior copy may have moved *both* sets under a third controller.
    # Names, creation order and distance to the root are not reliable evidence.
    candidates = [root]
    for other in bpy.context.view_layer.objects:
        if (other != root and other.get(shapes.ROOT) and other.get('bbe_shape_count') == count
                and other.get('bbe_shape_kind') == root.get('bbe_shape_kind')
                and other.get('bbe_shape_part') == root.get('bbe_shape_part')
                and not other.children and _plain_controller(other)):
            candidates.append(other)

    plan = {}
    claimed = np.zeros(len(parts), dtype=bool)
    reflected = np.asarray(_X) @ frames @ np.asarray(_X)
    for owner in candidates:
        for mirrored, local in ((False, frames), (True, reflected)):
            predicted = np.asarray(owner.matrix_world) @ local
            indices = np.flatnonzero((abs(predicted-world) <= _TOL).all(axis=(1,2)))
            if not np.array_equal(slots[indices], unique):
                continue
            if owner != root and not _layout_matches(owner, parts[0], unique, frames[first]):
                continue
            if owner in plan or claimed[indices].any():
                raise ValueError('Multiple shape controllers match the same pieces.')
            plan[owner] = mirrored, indices
            claimed[indices] = True
    missing = None
    if not claimed.all():
        indices = np.flatnonzero(~claimed)
        if (root not in plan or root.parent or root.type != 'EMPTY'
                or not np.array_equal(slots[indices], unique)):
            raise ValueError('Could not match every piece to a separate shape controller. No pieces moved.')
        missing = _fit_missing(world, frames, reflected, indices)
    return plan, missing


def repair(root, active=None):
    """Rebind a complete, unambiguous partition. Never delete or regenerate parts."""
    bpy.context.view_layer.update()
    if not needs_repair(root) or not _plain_controller(root):
        raise ValueError('Select a local shape containing duplicate sets of pieces.')
    parts = shapes.shape_parts(root)
    if not root.get('bbe_shape_part') or len(parts) != len(root.children) or any(
            not _editable(p) or p.get('ObjectID') != root.get('bbe_shape_part')
            or shapes.FRAME not in p or p.matrix_parent_inverse != Matrix.Identity(4) for p in parts):
        raise ValueError('Repair requires unmodified native pieces and no extra attachments.')
    try:
        frames = np.asarray([p[shapes.FRAME] for p in parts], dtype=float).reshape(len(parts),4,4)
    except (TypeError, ValueError) as exc:
        raise ValueError('Invalid saved shape frames.') from exc
    world = np.asarray([p.matrix_world for p in parts], dtype=float)
    plan, missing = _plan(root, parts, world, frames)

    original = [p.matrix_basis.copy() for p in parts]
    changed = {owner: owner.matrix_basis.copy() for owner,(mirror,_) in plan.items() if mirror}
    recovered = None
    try:
        if missing is not None:
            # A stale empty elsewhere could belong to another shape. Leave it alone.
            mirror, indices, pose = missing
            recovered = root.copy()
            for collection in root.users_collection:
                collection.objects.link(recovered)
            recovered.matrix_world = pose
            plan[recovered] = mirror, indices
        for owner, (mirror, indices) in plan.items():
            if mirror:
                # Move the common reflection onto the controller. Compensate
                # on each part so its world transform remains right-handed.
                owner.matrix_world = owner.matrix_world @ _X
                owner[_MIRROR] = shapes.encode(_X)
            for i in indices:
                p = parts[i]
                if owner == root and not mirror:
                    continue
                p.parent = owner
                frame = Matrix(frames[i])
                if mirror:
                    frame = frame @ _X
                    p[shapes.FRAME] = shapes.encode(frame)
                p.matrix_basis = frame
        bpy.context.view_layer.update()
        if not np.allclose([p.matrix_world for p in parts], world, rtol=0., atol=_TOL):
            raise ValueError('Repair would change the placement of existing parts.')
    except Exception as exc:
        for owner, basis in changed.items():
            owner.matrix_basis = basis
            owner.pop(_MIRROR, None)
        for i, p in enumerate(parts):
            p.parent = root
            p.matrix_basis = original[i]
            p[shapes.FRAME] = frames[i].ravel().tolist()
        if recovered is not None:
            bpy.data.objects.remove(recovered, do_unlink=True)
        bpy.context.view_layer.update()
        raise ValueError('Could not restore the copies without moving parts. Repair cancelled.') from exc

    shapes._group_probe = None
    while active and active not in plan:
        active = active.parent
    preferred = active if active in plan else root
    return sorted(plan, key=lambda owner: (owner != preferred, plan[owner][0]))
