"""Resample stretched sculpt patches with rigid, uniformly scaled native parts.

Coverage is tested against the rendered face rectangles, not centre spacing.
Only surface samples covered before the stroke are eligible: deliberate piece
spacing, deleted faces and open rims must not be silently filled in.
"""
from itertools import combinations
import numpy as np


def normalized(rows):
    return rows / np.maximum(np.linalg.norm(rows, axis=-1, keepdims=True), 1e-12)


def coverage(points, normals, frames, footprint):
    """Intersect short surface-normal rays with finite part faces."""
    result = np.zeros(len(points), dtype=bool)
    if not len(frames):
        return result
    scale = np.linalg.norm(frames[:, :3, 0], axis=1)
    axes = frames[:, :3, :3] / scale[:, None, None]
    for start in range(0, len(points), 256):
        p, n = points[start:start+256], normals[start:start+256]
        delta = frames[None, :, :3, 3] - p[:, None]
        facing = n @ axes[:, :, 2].T
        distance = np.einsum('pfi,fi->pf', delta, axes[:, :, 2]) / np.maximum(facing, 1e-8)
        hit = -delta + n[:, None] * distance[:, :, None]
        u = abs(np.einsum('pfi,fi->pf', hit, axes[:, :, 0]))
        v = abs(np.einsum('pfi,fi->pf', hit, axes[:, :, 1]))
        close = abs(distance) <= .3 * min(footprint) * scale[None]
        inside = (u <= footprint[0]*scale[None]*.501) & (v <= footprint[1]*scale[None]*.501)
        result[start:start+len(p)] = np.any(inside & close & (facing > .35), axis=1)
    return result


def triangles(patch):
    """Local Delaunay stars in rest tangent planes; never link opposite sheets."""
    faces = set()
    region = set(patch.changed)
    region.update(j for i in patch.changed for j, _ in patch.neighbours(i))
    for i in sorted(region):
        neighbours = [j for j, _ in patch.neighbours(i)]
        if len(neighbours) < 2:
            continue
        uv = (patch.points[neighbours] - patch.points[i]) @ patch.axes[i]
        for a, b in combinations(range(len(neighbours)), 2):
            j, k = neighbours[a], neighbours[b]
            if not {i,j,k} & patch.changed:
                continue
            edge = np.array([uv[a], uv[b]])
            if abs(np.linalg.det(edge)) < 1e-7:
                continue
            centre = np.linalg.solve(2*edge, np.sum(edge*edge, axis=1))
            radius2 = centre @ centre
            # Reject long slivers and triangles whose circumcircle contains
            # another rest sample. Extra overlapping triangles are harmless.
            if radius2 > 4 * max(np.sum(edge*edge, axis=1)):
                continue
            if np.any(np.sum((uv-centre)**2, axis=1) < radius2-1e-5):
                continue
            if np.linalg.norm(patch.points[j]-patch.points[k]) > 1.65*max(patch.footprint)*(patch.scales[j]+patch.scales[k])*.5:
                continue
            faces.add(tuple(sorted((i,j,k))))
    return sorted(faces)


def samples(patch, before, after):
    """Same barycentric samples before/after, with smooth tangent projection."""
    old_points, new_points, old_normals, new_normals, anchors, sizes, tangents = [], [], [], [], [], [], []
    old_n = normalized(before[:, :3, 2]); new_n = normalized(after[:, :3, 2])
    scales = np.linalg.norm(after[:, :3, 0], axis=1)
    for face in triangles(patch):
        ids = np.array(face)
        pts = after[ids, :3, 3]
        pitch = min(patch.footprint)*np.median(scales[ids])
        longest = max(np.linalg.norm(pts[a]-pts[b]) for a,b in ((0,1),(0,2),(1,2)))
        steps = max(4, int(np.ceil(longest/max(pitch*.22, 1e-6))))
        if steps > 64:
            raise ValueError('This stroke stretches the surface too far. Use smaller strokes.')
        weights = np.array([(a/steps,b/steps,1-(a+b)/steps)
                            for a in range(steps+1) for b in range(steps+1-a)])
        for frames, ns, destinations, normals in ((before,old_n,old_points,old_normals),(after,new_n,new_points,new_normals)):
            p = weights @ frames[ids, :3, 3]
            # Phong surface interpolation: project a shared barycentric point
            # onto vertex tangent planes, then blend those projections.
            distance = np.einsum('pvi,vi->pv',p[:,None]-frames[ids,:3,3],ns[ids])
            p -= np.einsum('pv,pv,vi->pi',weights,distance,ns[ids])
            destinations.extend(p)
            normals.extend(normalized(weights @ ns[ids]))
        anchors.extend([face[0]]*len(weights))
        sizes.extend([np.median(scales[ids])]*len(weights))
        tangents.extend(normalized(weights @ normalized(after[ids,:3,0])))
        if len(new_points) > 150000:
            raise ValueError('This stroke needs too much surface detail. Use a smaller brush.')
    return [np.asarray(values) for values in (old_points,new_points,old_normals,new_normals,anchors,sizes,tangents)]


def refill(patch, limit):
    """Return additional face frames and anchors; planning never edits Blender."""
    repair = patch.surface.needs_refill
    if repair:
        # Older sculpts saved only moved pieces. Include those previously
        # stretched areas once, so reopening a shape doesn't strand its holes.
        patch.changed.update(i for i,slot in enumerate(patch.surface.slots)
                             if slot in patch.surface.records)
    correction_inverse = np.linalg.inv(patch.surface.correction)
    face_offsets = patch.to_piece @ correction_inverse
    before = patch.tiles @ face_offsets
    after = patch.output @ face_offsets
    sampled = samples(patch,before,after)
    if not len(sampled[0]):
        return [], [], dict(samples=0,missing_before=0,missing_after=0)
    old, points, old_n, normals, anchors, sizes, tangents = sampled
    from .shape_pieces import FillBoundary
    boundary = FillBoundary(patch)
    eligible = coverage(old,old_n,before,patch.footprint)
    if repair and patch.root.bbe_shape.fit and patch.root.bbe_shape.size >= (patch.surface.fill_scale or 1.):
        eligible[:] = True
    eligible &= boundary.points_allowed(points,anchors)
    points,normals,anchors,sizes,tangents = [a[eligible] for a in (points,normals,anchors,sizes,tangents)]
    # Retire automatic fill only when its complete face and every affected
    # surface sample remain covered. Never delete original or hand-edited parts.
    removals = []
    keep = np.ones(len(after), dtype=bool)
    for i in sorted(patch.changed):
        if patch.surface.slots[i] not in patch.surface.auto_slots:
            continue
        if not np.allclose(patch.to_piece[i],patch.to_frame[i],atol=1e-5):
            continue
        xy = np.array([(u,v,0.) for u in np.linspace(-.5,.5,9) for v in np.linspace(-.5,.5,9)])
        xy[:,:2] *= patch.footprint
        face = xy @ after[i,:3,:3].T + after[i,:3,3]
        normal = normalized(after[i,:3,2])
        keep[i] = False
        if (np.all(coverage(face,np.tile(normal,(len(face),1)),after[keep],patch.footprint))
                and np.all(coverage(points,normals,after[keep],patch.footprint)
                           | ~coverage(points,normals,after[i:i+1],patch.footprint))):
            removals.append(i)
        else:
            keep[i] = True
    after = after[keep]
    missing = ~coverage(points,normals,after,patch.footprint)
    initial = int(missing.sum())
    added = []
    while np.any(missing):
        if len(after)+len(added) >= limit:
            raise ValueError(f'This sculpt needs more than {limit:,} pieces. Use a smaller stroke or lower detail.')
        index = int(np.flatnonzero(missing)[0])
        n = normals[index]
        u = tangents[index] - n*(n @ tangents[index])
        if np.linalg.norm(u) < 1e-8:
            u = np.cross(n,(1,0,0) if abs(n[0]) < .8 else (0,1,0))
        u = normalized(u)
        frame = np.eye(4)
        frame[:3,:3] = np.column_stack((u,np.cross(n,u),n))*sizes[index]
        frame[:3,3] = points[index]
        # Whole native parts cannot cross an authored opening. Use a smaller
        # tile at its edge, or leave that boundary sample open at minimum size.
        for _ in range(7):
            if boundary.frame_allowed(frame,int(anchors[index])):
                break
            frame[:3,:3] *= .5
        else:
            missing[index] = False
            continue
        added.append((int(anchors[index]),frame))
        # Each accepted part covers a finite patch, reducing the next search.
        indices = np.flatnonzero(missing)
        hit = coverage(points[indices],normals[indices],frame[None],patch.footprint)
        missing[indices[hit]] = False
    return added, removals, dict(samples=len(points),missing_before=initial,missing_after=int(missing.sum()))
