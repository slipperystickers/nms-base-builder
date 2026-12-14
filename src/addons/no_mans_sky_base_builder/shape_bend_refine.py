"""Preview a local four-piece subdivision on a bent ribbon of rigid panels."""
from dataclasses import dataclass
from math import radians

from mathutils import Matrix, Vector

from . import shape_bend as bend


@dataclass
class Plan:
    before_count: int
    after_count: int
    segments: list
    index: int
    matrices: list
    signature: tuple


def _signature(rig):
    return (rig.session_uid, rig.get(bend.PIN), rig.get(bend.FILL,False), tuple(o.session_uid for o in bend.members(rig)),
            tuple(tuple(p) for p in bend.local_grid(rig)),
            tuple(v for row in rig.matrix_world for v in row))


def _rectangle(points):
    """Find the smallest edge-aligned rectangle; reject irregular outlines."""
    p = [Vector(v) for v in points]
    if len(p) < 3:
        return None
    area_vector = sum(((a - p[0]).cross(b - p[0]) for a, b in zip(p, p[1:] + p[:1])), Vector())
    area = .5 * area_vector.length
    if area < 1e-10:
        return None
    n = area_vector.normalized()
    best = None
    for a, b in zip(p, p[1:] + p[:1]):
        u = (b - a).normalized()
        if not u.length_squared:
            continue
        v = n.cross(u).normalized()
        xs = [(q - p[0]).dot(u) for q in p]
        ys = [(q - p[0]).dot(v) for q in p]
        x, y = min(xs), min(ys)
        w, h = max(xs) - x, max(ys) - y
        if best is None or w*h < best[0]:
            best = w*h, p[0]+u*x+v*y, w*u, h*v
    if best is None or area < .98 * best[0]:
        return None
    _, corner, width, height = best
    return corner, width, height


def _midpoints(grid):
    return [(Vector(a) + Vector(b)) * .5 for a, b in zip(grid[::2], grid[1::2])]


def _turn(grid, row):
    mid = _midpoints(grid)
    i = min(max(1, row), len(mid)-2)
    return (mid[i]-mid[i-1]).angle(mid[i+1]-mid[i], 0.0)


def _bend_angles(surface, current, rect):
    """Sample intended surface normals across the selected panel."""
    columns = surface.get('columns',2)
    if columns>2:
        import numpy as np
        from . import shape_bend_geometry as geometry
        p,u,v = rect
        points = [p+u*a+v*b for a,b in ((.25,.25),(.75,.25),(.25,.75),(.75,.75))]
        _,du,dv = geometry.samples(np.asarray(current).reshape(-1,columns,3),
                                   *geometry.coordinates(surface,points))
        return [Vector(n).normalized() for n in np.cross(du,dv)]
    rest = _midpoints(surface['grid'])
    stations = _midpoints(current)
    axis = rest[-1]-rest[0]
    normals = []
    for i in range(len(stations)-1):
        width = Vector(current[2*i+1])-Vector(current[2*i])
        normals.append((stations[i+1]-stations[i]).cross(width).normalized())
    p, u, v = rect
    samples = []
    for a, b in ((.25,.25), (.75,.25), (.25,.75), (.75,.75)):
        q = p+u*a+v*b
        # Fractional index centered on grid intervals, interpolated at adjacent intervals.
        s = max(0., min(len(normals)-1., (q-rest[0]).dot(axis) / axis.length_squared * (len(rest)-1) - .5))
        i = int(s)
        normal = normals[i].lerp(normals[min(i+1,len(normals)-1)], s-i).normalized()
        samples.append(normal)
    return samples


def _trial(context, rig, index, surface, parts, rest):
    obj = parts[index]
    if 'convex' in surface and not surface['convex'][index]:
        return None
    rect = _rectangle(surface['polygons'][index])
    if not rect or not obj.get('ObjectID'):
        return None
    scale = [abs(v) for v in rest[index].to_scale()]
    if min(scale) <= 0 or max(scale) - min(scale) > 1e-4 * max(scale):
        return None
    p, u, v = rect
    # A quarter copy scales about its outer corner. The common midlines
    # keep the original footprint and preserve the chosen face's depth.
    corners = (p, p+u, p+v, p+u+v)
    matrices = [Matrix.Translation(q) @ Matrix.Scale(.5,4) @ Matrix.Translation(-q) @ rest[index]
                for q in corners]
    trial_surface, solved = bend.preview_replacement(context, rig, index, matrices)
    grid = bend.local_grid(rig)
    desired = _bend_angles(surface,grid,rect)
    rest_normal = u.cross(v).normalized()
    old = rig.matrix_world.inverted_safe() @ obj.matrix_world @ rest[index].inverted_safe()
    before = old.to_3x3() @ rest_normal
    deltas = [solved[index+k] @ m.inverted_safe() for k,m in enumerate(matrices)]
    def angle(n,want):
        return min(n.angle(want, 0.), n.angle(-want, 0.))
    old_error = sum(angle(before, n) for n in desired)
    new_error = sum(angle(d.to_3x3() @ rest_normal, n) for d,n in zip(deltas,desired))
    if old_error-new_error < radians(.2):
        return None
    # Reject visible gaps between trial panels. Sample both ends and the
    # midpoint of each contact, including the outside edges of the ribbon.
    for a,b,base,span in ((0,1,p+.5*u,.5*v),(2,3,p+.5*(u+v),.5*v),
                          (0,2,p+.5*v,.5*u),(1,3,p+.5*(u+v),.5*u)):
        for t in (0.,.5,1.):
            q=base+t*span
            if ((deltas[a]@q)-(deltas[b]@q)).length > .045*min(u.length,v.length):
                return None
    segments=[]
    for k,delta in enumerate(deltas):
        world=rig.matrix_world@delta
        poly=[world@Vector(x) for x in trial_surface['polygons'][index+k]]
        segments.extend(zip(poly,poly[1:]+poly[:1]))
    return Plan(len(parts),len(parts)+3,segments,index,matrices,_signature(rig))


def preview(context, rig, row):
    """Measure the selected bend; return a candidate without modifying the scene."""
    parts = bend.members(rig)
    surface = bend.surface(rig)
    rest = bend.rest_matrices(rig)
    grid = bend.local_grid(rig)
    columns = surface.get('columns',2)
    if columns>2:
        grid = [p for i,p in enumerate(grid) if i%columns in (0,columns-1)]
    row = min(max(0,int(row)),len(grid)//2-1)
    fraction = row/(len(grid)//2-1)
    if columns==2 and _turn(grid, row) < radians(.25):
        # A twisted strip can have a straight centerline.
        sides = [Vector(b)-Vector(a) for a,b in zip(grid[::2],grid[1::2])]
        if max(sides[row].angle(sides[i],0.) for i in (max(0,row-1),min(len(sides)-1,row+1))) < radians(.25):
            raise ValueError('This row is already flat. Bend or twist it before refining.')
    candidates=sorted(range(len(parts)),key=lambda i:abs(surface['stations'][i]-fraction))
    for index in candidates[:8]:
        if abs(surface['stations'][index]-fraction)>1/(len(grid)//2-1):
            break
        candidate = _trial(context,rig,index,surface,parts,rest)
        if candidate:
            return candidate
    raise ValueError('No closer fit here with four smaller panels. Try the row at the tightest bend.')


def apply(context, rig, plan):
    if _signature(rig) != plan.signature:
        raise ValueError('The bend changed. Preview the refinement again.')
    bend.replace_member(context,rig,plan.index,plan.matrices)
