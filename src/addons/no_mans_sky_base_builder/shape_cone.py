"""Smooth cone-tip control and adaptive coverage for rigid, uniform-scale wall pieces."""
import numpy as np

from . import shape_deform, shape_layout

KEY = 'bbe_shape_cone_courses'


def pull(points, s, offset, controls):
    """Displace the spine, then tilt each cross section without rolling it.

    The extra curve starts tangent to the existing cone at its rim. A lateral
    pull keeps the stem upright longer when the tip is also dragged down.
    """
    t = np.clip(points[:, 2:3] / s.height + .5, 0., 1.)
    delta = np.asarray(offset)
    bent = s.bend or any(p[0] == 'bend' for p in shape_deform.point_values(s))
    lateral = 1. if bent else min(1., np.linalg.norm(delta[:2]) * 3 / s.height)
    weight = t*t*(2-t)
    slope = t*(4-3*t)
    shift = weight * delta
    tilt = slope * delta
    shift[:, 2:3] = (t + lateral * (t**3-t)) * delta[2]
    tilt[:, 2:3] = (1 + lateral * (3*t*t-1)) * delta[2]
    spine = np.zeros_like(points)
    spine[:, 2] = points[:, 2]
    if bent:
        # Evaluate the manually bent spine and its derivative together. Keep
        # every hinge in its existing material coordinate as the tip moves.
        step = np.array((0., 0., s.height * .0001))
        out, center, lo, hi = np.split(controls(np.vstack((points, spine, spine-step, spine+step)), s), 4)
        tangent = (hi-lo) / .0002
    else:
        out, center = controls(points,s), spine
        tangent = np.array([0., 0., s.height])
    def unit(v):
        return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-10)
    before, after = unit(tangent), unit(tangent + tilt)
    axis = np.cross(before, after)
    dot = (before * after).sum(axis=1, keepdims=True)
    # Shortest rotation between tangents, in Rodrigues' vector form.
    first = np.cross(axis, out-center)
    rotation = first + np.cross(axis, first) / np.maximum(1.+dot, 1e-10)
    return out + shift + np.where(t > 0., rotation, 0.)


def enabled(root,s):
    return (s.dimension == 'D3' and s.shell == 'CONE' and s.fit and s.fill_gaps
            and shape_deform.is_deformed(s)
            and not (root and (root.get('bbe_shape_mesh_tiles') or root.get('bbe_shape_sculpt'))))


def store(root,surface):
    if getattr(surface,'courses',None) is not None:
        root[KEY] = surface.courses
    elif KEY in root:
        del root[KEY]


def expand(root,s,cells,groups,footprint,refit):
    """Subdivide stretched wall courses. Keep the cap and original slot numbers."""
    walls = [i for i, group in enumerate(groups) if group == 'Wall']
    if not walls:
        return None
    # A sculpt or Fill gaps off holds the previous topology fixed.
    if refit and s.fill_gaps and not (root and root.get('bbe_shape_sculpt')):
        if not enabled(root, s):
            return None
        centers = np.array([cells[i][0] for i in walls])
        spans = np.array([cells[i][2].cross(cells[i][1]) * (cells[i][3]*footprint[1]) for i in walls])
        widths = np.array([cells[i][1] * (cells[i][3]*footprint[0]) for i in walls])
        # Sample the outside as well as the centre. Either edge can be the
        # longer one and a hinge can lie between adjacent course centres.
        rails = centers[:,None,:] + widths[:,None,:] * np.array([-.5,0.,.5])[:,None]
        probes = rails[:,:,None,:] + spans[:,None,None,:] * np.linspace(-.5,.5,5)[:,None]
        mapped = shape_deform.map_points(probes.reshape(-1,3),s).reshape(probes.shape)
        arc = np.linalg.norm(np.diff(mapped,axis=2),axis=-1).sum(axis=2).max(axis=1)
        stretch = arc / np.maximum(np.linalg.norm(spans,axis=1), 1e-8)
        # A small change is absorbed by the native panel's uniform scale.
        counts = np.clip(np.ceil(stretch / 1.2), 1, shape_layout.MAX_PARTS+1).astype(int).tolist()
    elif root and s.fit and KEY in root and len(root[KEY]) == len(walls):
        counts = list(root[KEY])
    else:
        return None
    if len(cells) + sum(counts) - len(walls) > shape_layout.MAX_PARTS:
        raise ValueError('This bend needs more than 4,096 pieces. Increase Piece scale or reduce the bend.')
    fractions = [1.] * len(cells)
    for i, count in zip(walls, counts):
        if count == 1:
            continue
        p,u,n,scale = cells[i]
        span = n.cross(u) * (scale * footprint[1])
        fractions[i] = 1./count
        for j in range(count):
            cell = (p + span * ((j+.5)/count - .5), u, n, scale)
            if j == 0:
                cells[i] = cell
            else:
                cells.append(cell)
                groups.append('Wall')
                fractions.append(1./count)
    return counts, fractions


def fit(surface, deform, pos, u, v, n, scale):
    """Cover the transported wall spans, allowing overlap at longitude seams."""
    ii = surface.wall
    centers = surface.points[ii]
    fw, fh = surface.footprint[:2]
    half = surface.scales[ii,None] * .5
    across = surface.u[ii] * (half*fw)
    along = surface.v[ii] * (half*fh*surface.fraction)
    offsets = np.stack((-along, along, -across, across), axis=1)
    probes = deform((centers[:,None,:] + offsets).reshape(-1,3)).reshape(offsets.shape)
    lo, hi, left, right = probes.transpose(1,0,2)
    # Use the chord instead of extending the tangent through a tight bend.
    def unit(rows, fallback):
        length = np.linalg.norm(rows,axis=1,keepdims=True)
        return np.where(length>1e-8, rows/np.maximum(length,1e-8), fallback)
    u[ii] = unit(right-left, u[ii])
    if surface.protected:
        w,d,h = surface.dims
        base,x,y = deform(np.array(((0.,0.,-h/2),(w/2,0.,-h/2),(0.,d/2,-h/2))))
        up = unit(np.cross(x-base,y-base)[None,:], np.array([0.,0.,1.]))[0]
        thickness = surface.footprint[2] if len(surface.footprint) > 2 else 0.
        # The lowest row has a fixed edge. Align it to the base even when a
        # sharp bend tilts the opposite edge of this course.
        first = centers[:,2] - along[:,2] + h/2 <= surface.scales[ii]*(thickness+.01*fh)
        fixed = surface.u[ii,0:1]*(x-base)/w + surface.u[ii,1:2]*(y-base)/d
        u[ii] = np.where(first[:,None], unit(fixed, u[ii]), u[ii])
    n[ii] = unit(np.cross(u[ii],hi-lo), n[ii])
    v[ii] = np.cross(n[ii],u[ii])
    pos[ii] = (lo+hi)*.5
    height = np.linalg.norm(hi-lo,axis=1) / fh
    width = np.linalg.norm(right-left,axis=1) / fw
    # Small overlap covers beveled edges between differently tilted panels.
    scale[ii] = np.maximum(height, width)*1.05
    if surface.protected:
        # Slide any overhang on the first courses back to the plane of the
        # transported cap. Farther up, the tip is free to curl below the brim.
        rim = ii & (surface.points[:,2] < -h*.20)
        reach = (np.abs(u[rim] @ up)*fw/2 + np.abs(v[rim] @ up)*fh/2 +
                 np.maximum(n[rim] @ up, 0.)*thickness) * scale[rim]
        lift = np.maximum(reach - (pos[rim]-base) @ up, 0.)
        pos[rim] += lift[:,None] * up
