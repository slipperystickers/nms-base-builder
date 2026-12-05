"""Intentional openings in editable shapes, independent of their object names."""
import hashlib
import json

import numpy as np

from . import shapes

KEY = 'bbe_shape_removed_pieces'


def records(root):
    return json.loads(root.get(KEY, '[]'))


def reference_frames(surface):
    """Undeformed material coordinates, retaining local sculpt offsets."""
    frames = np.zeros((len(surface.points), 4, 4))
    frames[:, 3, 3] = 1
    frames[:, :3, 0] = surface.u * surface.scales[:, None]
    frames[:, :3, 1] = surface.v * surface.scales[:, None]
    frames[:, :3, 2] = surface.n * surface.scales[:, None]
    frames[:, :3, 3] = surface.points
    if hasattr(surface, 'sculpt_indices'):
        frames = frames[surface.sculpt_indices] @ surface.sculpt_offsets
    elif hasattr(surface, 'piece_indices'):
        frames = frames[surface.piece_indices]
    return frames


def layout_key(surface):
    data = np.column_stack((surface.points / surface.dims, surface.u, surface.n,
                            surface.scales[:, None]))
    return hashlib.sha256(np.round(data, 6).tobytes()).hexdigest()


def normalized_frames(surface, frames):
    frames = frames.copy()
    frames[:, :3, :] /= surface.dims[None, :, None]
    return frames


def footprint_frames(surface, frames):
    result = frames.copy()
    result[:, :3, 0] *= surface.footprint[0]
    result[:, :3, 1] *= surface.footprint[1]
    result[:, :3, 2] *= min(surface.footprint[:2]) * .5
    return normalized_frames(surface, result)


def overlaps(frames, holes):
    """Rectangle overlap in the opening's tangent plane, with sheet clearance."""
    blocked = np.zeros(len(frames), dtype=bool)
    for hole in holes:
        local = np.linalg.inv(np.asarray(hole['frame'])) @ frames
        center = local[:, :2, 3]
        u, v = local[:, :2, 0] * .5, local[:, :2, 1] * .5
        z = abs(local[:, 2, 3])
        # Same sheet only; never project an opening through the opposite shell.
        same = z < .6
        hit = np.all(abs(center) < abs(u) + abs(v) + .49, axis=1)
        for edge in (u, v):
            axis = np.column_stack((-edge[:, 1], edge[:, 0]))
            radius = abs(np.sum(u * axis, axis=1)) + abs(np.sum(v * axis, axis=1))
            radius += .49 * np.sum(abs(axis), axis=1)
            hit &= abs(np.sum(center * axis, axis=1)) < radius + 1e-10
        blocked |= same & hit
    return blocked


def apply_openings(root, surface, settings):
    if root is None or not root.get(KEY):
        return
    kind = settings.outline if settings.dimension == 'D2' else settings.shell
    holes = [h for h in records(root) if h['kind'] == kind and h['dimension'] == settings.dimension]
    signature = layout_key(surface)
    deleted = {h['slot'] for h in holes if h['layout'] == signature}
    keep = np.array([slot not in deleted for slot in surface.slots])
    changed_layout = [h for h in holes if h['layout'] != signature]
    if changed_layout:
        keep &= ~overlaps(footprint_frames(surface, reference_frames(surface)), changed_layout)
    indices = np.flatnonzero(keep)
    surface.slots = [surface.slots[i] for i in indices]
    if hasattr(surface, 'sculpt_indices'):
        surface.sculpt_indices = surface.sculpt_indices[indices]
        surface.sculpt_offsets = surface.sculpt_offsets[indices]
        surface.anchors = [surface.anchors[i] for i in indices]
    else:
        surface.piece_indices = indices


def prepare_delete(targets):
    """Plan metadata before deletion. Whole-shape deletion needs no opening."""
    from . import shape_deform
    grouped = {}
    for obj in targets:
        root = obj.parent
        if shapes.INDEX in obj and root and root.get(shapes.ROOT) and root not in targets:
            grouped.setdefault(root, set()).add(obj[shapes.INDEX])
    plans = []
    for root, slots in grouped.items():
        parts = shapes.shape_parts(root)
        s = root.bbe_shape
        planar = 'bbe_shape_planar_face' in root
        footprint, correction = ((root['bbe_shape_planar_size'], shapes.decode(root['bbe_shape_planar_face']))
                                if planar else shapes.part_face(parts[0], s.face, with_depth=True))
        surface = shape_deform.surface(root, s, footprint, correction, planar=planar)
        frames = footprint_frames(surface, reference_frames(surface))
        signature = layout_key(surface)
        stored = records(root)
        for i, slot in enumerate(surface.slots):
            if slot in slots:
                stored.append(dict(slot=slot, layout=signature, frame=frames[i].tolist(),
                                   kind=s.outline if s.dimension == 'D2' else s.shell, dimension=s.dimension))
        plans.append((root, json.dumps(stored, separators=(',', ':'), allow_nan=False)))
    return plans


def finish_delete(context, plans):
    for root, encoded in plans:
        root[KEY] = encoded
        parts = shapes.shape_parts(root)
        root['bbe_shape_count'] = len(parts)
    if plans and not context.selected_objects:
        # Keep the editor available after the active piece has been removed.
        root = plans[0][0]
        root.select_set(True)
        context.view_layer.objects.active = root
        shapes._group_probe = (root.session_uid, None)


class FillBoundary:
    """Map refill proposals back to the shape's saved opening coordinates."""
    def __init__(self, patch):
        self.patch = patch
        s = patch.root.bbe_shape
        self.holes = [h for h in records(patch.root) if h['kind'] == s.shell and h['dimension'] == s.dimension]
        reference = normalized_frames(patch.surface, reference_frames(patch.surface))
        # Include the current stroke: the hole follows its surrounding surface.
        self.mapping = reference @ np.linalg.inv(patch.output)
        self.face_local = np.linalg.inv(patch.to_frame @ np.linalg.inv(patch.surface.correction))

    def points_allowed(self, points, anchors):
        allowed = np.ones(len(points), dtype=bool)
        if not self.holes:
            return allowed
        p = np.column_stack((points, np.ones(len(points))))
        coords = np.einsum('nij,nj->ni', self.mapping[anchors.astype(int)], p)
        for hole in self.holes:
            local = coords @ np.linalg.inv(np.asarray(hole['frame'])).T
            allowed &= ~((abs(local[:, 0]) < .5) & (abs(local[:, 1]) < .5) & (abs(local[:, 2]) < .6))
        return allowed

    def frame_allowed(self, frame, anchor):
        if not self.holes:
            return True
        mapped = self.mapping[anchor] @ frame @ self.face_local[anchor]
        mapped[:, 0] *= self.patch.footprint[0]
        mapped[:, 1] *= self.patch.footprint[1]
        return not overlaps(mapped[None], self.holes)[0]
