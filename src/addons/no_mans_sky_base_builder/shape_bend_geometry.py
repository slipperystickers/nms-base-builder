"""Rest footprints, exposed boundaries and rigid hinge poses for a sheet of game parts.

All positions are in one common frame (world when picking, rig-local when saved).
Only transforms are solved here. Meshes, native origins and part IDs stay with the rig.
"""
import numpy as np
from mathutils import Matrix, Vector


def _unit(value):
    length = np.linalg.norm(value)
    if length < 1e-9:
        raise ValueError("Choose distinct points that define a surface.")
    return value / length


def points_plane(points):
    """Orient the plane by the winding of the picked points."""
    pts = np.asarray(points, dtype=float)
    if len(pts) < 3:
        raise ValueError("Pick three points around the face.")
    center = pts.mean(axis=0)
    normal = sum((np.cross(a - center, b - center) for a, b in zip(pts, np.roll(pts, -1, axis=0))), np.zeros(3))
    if np.linalg.norm(normal) < max(1e-12, np.ptp(pts, axis=0).max() ** 2 * 1e-6):
        raise ValueError("The marked points are in a line. Pick a point across the width.")
    normal = _unit(normal)
    if np.max(np.abs((pts - center) @ normal)) > max(1e-5, .03 * np.ptp(pts, axis=0).max()):
        raise ValueError("Mark points on one plane.")
    return Vector(center), Vector(normal)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _hull(points):
    pts = sorted(set(map(tuple, points)))
    def chain(seq):
        result = []
        for p in seq:
            while len(result) >= 2:
                a, b = result[-2:]
                if (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0]) > 1e-12:
                    break
                result.pop()
            result.append(p)
        return result
    hull = chain(pts)[:-1] + chain(reversed(pts))[:-1]
    if len(hull) < 3:
        raise ValueError("One selected part has no measurable area on this face.")
    return np.array(hull)


def _front_vertices(polygons, origin, normal):
    # Accumulate projected area in depth bands. A small raised bolt should not
    # take the place of the much larger panel face below it.
    faces = []
    for poly in polygons:
        p = np.asarray(poly, dtype=float)
        if len(p) < 3:
            continue
        local = p - p[0]
        av = np.cross(local[1:-1],local[2:]).sum(axis=0)
        face_area = np.linalg.norm(av)
        projected = np.dot(av, normal)
        if face_area > 1e-12 and abs(projected) >= face_area * .84:
            faces.append((p, float((p.mean(axis=0)-origin) @ normal), abs(projected)))
    if not faces:
        raise ValueError("A selected part has no broad face toward the marked side.")
    tops = [d for _, d, _ in faces]
    bottom = min(tops)
    delta = max(1e-5, (max(tops) - bottom)*.04)
    buckets = {}
    for p, d, area in faces:
        key = round((d - bottom) / delta)
        buckets.setdefault(key, []).append((p, d, area))
    # Among comparably large face bands, choose the side toward the user.
    scores = {k:sum(a for _, _, a in group) for k, group in buckets.items()}
    threshold = .70 * max(scores.values())
    band = max(k for k,total in scores.items() if total >= threshold)
    group = buckets[band]
    depth = sum(d * a for _,d,a in group) / scores[band]
    return [p for p,_,_ in group], depth


def _coverage_cells(polygons, hull):
    """Partition the union into convex strips using nonzero winding.

    Joining projected front, back and bevel triangles can present thousands of
    overlapping constraints to a triangulator. Cancel their shared edges first,
    then sweep only the silhouette edges. A hole has zero winding.
    """
    extent = np.ptp(hull, axis=0)
    eps = max(extent.max()*1e-7, 1e-10)
    base = hull.min(axis=0)
    counts = {}
    for polygon in polygons:
        keys = list(map(tuple, np.rint((polygon-base)/eps).astype(np.int64)))
        for a, b in zip(keys, keys[1:]+keys[:1]):
            if a[0] == b[0]:
                continue
            low, high = (a,b) if a[0] < b[0] else (b,a)
            key = (low,high)
            counts[key] = counts.get(key,0) + (1 if low == a else -1)
    kept = [(edge, winding) for edge, winding in counts.items() if winding]
    if not kept:
        raise ValueError("The chosen face has no visible perimeter.")
    kept.sort(key=lambda item:item[0])
    edge = np.asarray([pair for pair,_ in kept],dtype=float)*eps+base
    wind = np.asarray([count for _,count in kept])
    a,b = edge[:,0],edge[:,1]
    slope = (b[:,1]-a[:,1])/(b[:,0]-a[:,0])
    ymin, ymax = np.minimum(a[:,1],b[:,1]), np.maximum(a[:,1],b[:,1])
    cuts = [np.unique(edge[:,:,0])]
    # A strip ends at a vertex or at a crossing where the boundary order changes.
    for i in range(len(a)-1):
        stop = np.searchsorted(a[:,0],b[i,0])
        cand = np.arange(i+1,stop)
        cand = cand[(ymax[cand]>=ymin[i]) & (ymin[cand]<=ymax[i]) & (abs(slope[cand]-slope[i])>1e-12)]
        if len(cand):
            left = a[cand,0]
            y = a[i,1] + (left-a[i,0])*slope[i]
            x = left + (a[cand,1]-y)/(slope[i]-slope[cand])
            cuts.append(x[(x>left+eps) & (x<np.minimum(b[i,0],b[cand,0])-eps)])
    cuts = np.unique(np.concatenate(cuts))
    cuts = cuts[np.r_[True,np.diff(cuts)>eps*.25]]
    cells = {}
    for x0,x1 in zip(cuts,cuts[1:]):
        mid = (x0+x1)*.5
        live = np.flatnonzero((a[:,0]<=mid) & (mid<b[:,0]))
        ys = a[live,1]+(mid-a[live,0])*slope[live]
        order = live[np.lexsort((-wind[live],ys))]
        winding = np.cumsum(wind[order])
        previous = winding-wind[order]
        bottoms = order[(previous<=0) & (winding>0)]
        tops = order[(previous>0) & (winding<=0)]
        for low, high in zip(bottoms,tops):
            key = (low,high)
            pieces = cells.setdefault(key,[])
            if pieces and pieces[-1][1] == x0:
                pieces[-1][1] = x1
            else:
                pieces.append([x0,x1])
    tiles = []
    perimeter = []
    for (low,high), pieces in cells.items():
        for x0,x1 in pieces:
            x = np.asarray((x0,x1,x1,x0))
            side = [low,low,high,high]
            y = a[side,1]+(x-a[side,0])*slope[side]
            if (y[2]-y[1])+(y[3]-y[0]) <= eps*.5:
                continue
            poly = np.column_stack((x,y))
            perimeter.extend((poly[0],(poly[0]+poly[1])*.5,poly[1],
                              poly[2],(poly[2]+poly[3])*.5,poly[3]))
            tiles.append(poly[np.linalg.norm(poly-np.roll(poly,1,axis=0),axis=1)>eps*.25])
    tiles = [tile for tile in tiles if len(tile)>=3]
    if not tiles:
        raise ValueError("Cannot resolve the outline of the chosen face.")
    return tiles,perimeter


def _area2(poly):
    points = poly-poly[0]
    return float(np.sum(points[:-1,0]*points[1:,1]-points[:-1,1]*points[1:,0]))


def _project_region(faces, origin, basis):
    """Project the entire shell so recessed trim stays filled and real holes stay open."""
    polygons = []
    areas = []
    for face in faces:
        polygon = (np.asarray(face,dtype=float)-origin) @ basis
        area = _area2(polygon)
        if abs(area)>1e-11:
            polygons.append(polygon if area>0 else polygon[::-1])
            areas.append(abs(area))
    if not polygons:
        raise ValueError("One selected part has no measurable area on this face.")
    hull = _hull(np.vstack(polygons))
    total = _area2(hull)
    if max(areas)>=total*(1-1e-8):
        return hull,[hull],True
    tiles, perimeter = _coverage_cells(polygons,hull)
    # Coalesce a fully covered convex silhouette. Leave through-holes intact.
    area = sum(_area2(tile) for tile in tiles)
    if perimeter and abs(total-area) <= total*.002:
        ring = np.roll(hull,-1,axis=0)-hull
        lengths = np.linalg.norm(ring,axis=1)
        tolerance = max(1e-7,.025*min(np.ptp(hull,axis=0)))
        # Small bevels in a molded panel still admit rectangular refinement.
        # Keep cutouts with boundaries extending into the interior.
        perimeter = np.asarray(perimeter)
        near = np.full(len(perimeter),np.inf)
        for start,edge,length in zip(hull,ring,lengths):
            delta = perimeter-start
            near = np.minimum(near,abs(edge[0]*delta[:,1]-edge[1]*delta[:,0])/length)
        if np.max(near)<=tolerance:
            return hull,[hull],True
    return hull,tiles,False


def _clip_edge(a, b, polygon, tol):
    """Segment interval inside a convex polygon (CCW), including shared edges."""
    lo, hi = 0., 1.
    for c, d in zip(polygon, np.roll(polygon,-1,axis=0)):
        edge = d-c
        s0, s1 = _cross(edge, a-c), _cross(edge, b-c)
        eps = np.linalg.norm(edge)*tol
        if max(s0,s1) < -eps:
            return None
        if min(s0,s1) < -eps:
            t = s0 / (s0-s1)
            if s0 < s1:
                lo = max(lo,t)
            else:
                hi = min(hi,t)
        if hi <= lo + 1e-8:
            return None
    return lo,hi


def _boundaries(polys, owners, depths, lift, uv_centers):
    bounds = [(p.min(axis=0),p.max(axis=0)) for p in polys]
    size = np.median([np.linalg.norm(b-a) for a,b in bounds])
    eps = max(1e-8, size*1e-5)
    nearby = [[] for _ in polys]
    sweep = sorted(range(len(polys)), key=lambda i: bounds[i][0][0])
    for k,i in enumerate(sweep):
        a,b = bounds[i]
        for nxt in range(k+1, len(sweep)):
            j = sweep[nxt]
            c,d = bounds[j]
            if c[0] > b[0]+eps:
                break
            if c[1] > b[1]+eps or d[1] < a[1]-eps:
                continue
            nearby[i].append(j)
            nearby[j].append(i)
    outline, candidates = [], {}
    for i,p in enumerate(polys):
        for a,b in zip(p,np.roll(p,-1,axis=0)):
            edge = b-a
            length = np.linalg.norm(edge)
            if length <= eps:
                continue
            outside = np.array([edge[1],-edge[0]]) / length
            internal = []
            for j in nearby[i]:
                q = polys[j]
                interval = _clip_edge(a,b,q,eps)
                if interval is None:
                    continue
                if np.max((q-a) @ outside) > eps:
                    internal.append(interval)
                source, target = owners[i], owners[j]
                if source == target:
                    continue
                u,v = interval
                # For overlapping faces favor the visible lip facing the adjacent
                # part's center. A coincident double edge counts as one hinge.
                separation = uv_centers[target] - uv_centers[source]
                facing = np.dot(outside,separation) / max(eps,np.linalg.norm(separation))
                score = (v-u)*length * (.25 + .75*max(0.,facing))
                if depths[source] < depths[target]-eps:
                    score *= .65
                pair = (min(source,target),max(source,target))
                if pair not in candidates or score > candidates[pair][0]:
                    candidates[pair] = (score, lift(a+u*edge,depths[owners[i]]),lift(a+v*edge,depths[owners[i]]))
            start = 0.
            for lo,hi in sorted(internal) + [(1.,1.)]:
                if lo > start+eps/length:
                    outline.append([lift(a+start*edge,depths[owners[i]]),lift(a+lo*edge,depths[owners[i]])])
                start = max(start,hi)
    seams, pairs = [], []
    for (i,j), (_, a,b) in candidates.items():
        seams.append([a,b])
        pairs.append([i,j])
    return outline,seams,pairs


def _face_rows(front, origin, axes, count, seam_gap=0.):
    """Place each row across a filled interval of the actual broad faces."""
    faces = [(face-origin) @ axes.T for polygons,_ in front for face in polygons]
    starts = np.vstack(faces)
    ends = np.vstack([np.roll(face,-1,axis=0) for face in faces])
    owners = np.repeat(np.arange(len(faces)), [len(face) for face in faces])
    low,high = starts.min(axis=0),starts.max(axis=0)
    length,width = (high-low)[:2]
    if min(length,width)<1e-5:
        raise ValueError("The marked surface must have both length and width.")
    eps = max(1e-9,min(length,width)*1e-6)
    # Disconnected selections can have empty space between panels. Sample only
    # covered distances along the length so a row cannot be stranded in a gap.
    bands = []
    for a,b in sorted((min(face[:,0]),max(face[:,0])) for face in faces):
        if bands and a<=bands[-1][1]+eps:
            bands[-1][1] = max(bands[-1][1],b)
        else:
            bands.append([a,b])
    bands = np.asarray(bands)
    lengths = bands[:,1]-bands[:,0]
    cumulative = np.cumsum(lengths)
    total = cumulative[-1]
    step = total/(count-1)

    def section(distance, previous_center):
        k = min(np.searchsorted(cumulative,distance),len(bands)-1)
        x = np.clip(bands[k,1]+distance-cumulative[k], *bands[k])
        # Half-open crossings pair up, including on concave polygons. Also
        # collect edges coincident with this row (e.g. a flat cap at maximum X).
        hit = (starts[:,0]<=x) != (ends[:,0]<=x)
        a,b = starts[hit],ends[hit]
        points = a[:,1:]+((x-a[:,0])/(b[:,0]-a[:,0]))[:,None]*(b-a)[:,1:]
        order = np.lexsort((points[:,0],owners[hit]))
        spans = points[order].reshape(-1,2,2)
        on = (abs(starts[:,0]-x)<eps) & (abs(ends[:,0]-x)<eps)
        extra = np.stack((starts[on,1:],ends[on,1:]),axis=1)
        backwards = extra[:,0,0]>extra[:,1,0]
        extra[backwards] = extra[backwards,::-1]
        spans = np.concatenate((spans,extra))
        if not len(spans):
            return None
        spans = spans[np.argsort(spans[:,0,0])]
        top = np.maximum.accumulate(spans[:,1,0])
        cuts = np.flatnonzero(spans[1:,0,0]>top[:-1]+max(eps,seam_gap))+1
        choices = np.split(spans,cuts)
        def score(band):
            lo,hi = band[0,0,0],band[:,1,0].max()
            return round((hi-lo)/eps), -abs(.5*(hi+lo)-previous_center)
        band = max(choices,key=score)
        lo,hi = band[0,0,0],band[:,1,0].max()
        # Resolve overlapping faces toward the clicked side.
        z0 = max(band[abs(band[:,0,0]-lo)<eps,0,1])
        z1 = max(band[abs(band[:,1,0]-hi)<eps,1,1])
        return np.array(((x,lo,z0),(x,hi,z1)))

    rows = []
    previous_center = .5*(low[1]+high[1])
    for pos in np.linspace(0,total,count):
        row = section(pos,previous_center)
        # A pointed tip cannot carry two coincident draggable controls. Move
        # this station slightly inward until there is an actual edge to grip.
        min_width = min(width*.12,step*.12)
        if row is None or row[1,1]-row[0,1]<min_width:
            for offset in (.004,.015,.04,.10,.22,.4):
                trials = [section(pos+sign*step*offset,previous_center) for sign in (1,-1)
                          if 0<pos+sign*step*offset<total]
                candidates = [span for span in [row,*trials] if span is not None]
                if candidates:
                    row = max(candidates,key=lambda span:span[1,1]-span[0,1])
                    if row[1,1]-row[0,1]>=min_width:
                        break
        if row is None or row[1,1]-row[0,1]<eps:
            raise ValueError("Choose a wider face for the bend.")
        previous_center = row[:,1].mean()
        rows.extend((origin+row@axes).tolist())
    return rows


def fit(faces, origin, normal, direction=None, rows=5, reference=None, columns=2, rectangular=False):
    """Build a rest grid and the visible seam graph from mesh faces."""
    if not len(faces):
        raise ValueError("Select parts for the surface first.")
    if reference is not None:
        origin, normal, direction = (reference[key] for key in ('origin','normal','direction'))
    origin = np.asarray(origin,dtype=float)
    normal = _unit(np.asarray(normal,dtype=float))
    front = [_front_vertices(f,origin,normal) for f in faces]
    depths = [d for _,d in front]
    if direction is None:
        # Weight each member's envelope equally, independent of mesh detail.
        seed = np.eye(3)[np.argmin(abs(normal))]
        u0 = _unit(np.cross(seed,normal))
        v0 = np.cross(normal,u0)
        basis = np.array((u0,v0)).T
        samples = []
        rims = []
        for verts,_ in front:
            # Sample actual face edges by arc length. Diagonal panels cannot be
            # oriented from their axis-aligned bounding boxes alone.
            rim = _hull((np.vstack(verts)-origin) @ basis)
            rims.append(rim)
            edge = np.roll(rim,-1,axis=0)-rim
            lengths = np.linalg.norm(edge,axis=1)
            cumulative = np.cumsum(lengths)
            for station in np.arange(16)*cumulative[-1]/16:
                index = np.searchsorted(cumulative,station,side="right")
                fraction = 1-(cumulative[index]-station)/lengths[index]
                samples.append(rim[index]+fraction*edge[index])
        xy = np.asarray(samples)
        values,axes = np.linalg.eigh(np.cov(xy.T))
        d = axes[:,-1]
        if columns>2 and values[0]>.95*values[1]:
            # A square has no principal direction. Align to an actual rim
            # instead of letting floating point noise choose a diagonal.
            boundary = _hull(np.vstack(rims))
            edges = np.roll(boundary,-1,axis=0)-boundary
            d = _unit(edges[np.linalg.norm(edges,axis=1).argmax()])
        direction = basis @ d
        if direction[np.argmax(abs(direction))] < 0:
            direction = -direction
    direction = np.asarray(direction,dtype=float)
    u = _unit(direction-normal*np.dot(normal,direction))
    v = np.cross(normal,u)
    basis = np.array((u,v)).T
    regions = [_project_region(f,origin,basis) for f in faces]
    projected = [hull for hull,_,_ in regions]
    # Projected outlines on opposite sides of a build can overlap although
    # the physical pieces never meet. Allow stepped trim and shallow overlaps.
    widths = [np.ptp(p,axis=0).min() for p in projected]
    if np.ptp(depths) > max(1e-4, .60*np.median(widths)):
        raise ValueError("The selected faces are at different depths. Select one layer of parts.")
    def lift(xy,depth):
        return (origin+basis@xy+normal*depth).tolist()
    # Use extents, not mean vertex position: bevels may add many vertices at one end.
    centers = [(p.min(axis=0)+p.max(axis=0))/2 for p in projected]
    if reference is None and rectangular:
        # A generated rectangle can have small corner tiles protruding by a
        # fraction of a panel. Its last cross-section is not the edge width.
        bounds = np.vstack(projected)
        low, high = bounds.min(axis=0), bounds.max(axis=0)
        grid = [lift((x,y),0.) for x in np.linspace(low[0],high[0],rows)
                for y in (low[1],high[1])]
    elif reference is None:
        grid = _face_rows(front,origin,np.asarray((u,v,normal)),max(2,int(rows)),
                          seam_gap=.08*np.median(widths) if columns>2 else 0.)
    else:
        grid = reference['grid']
        columns = reference.get('columns', 2)
    if columns > 2 and reference is None:
        rails = np.asarray(grid).reshape(-1,2,3)
        grid = np.linspace(rails[:,0], rails[:,1], columns, axis=1).reshape(-1,3).tolist()
    owners = [i for i,(_,pieces,_) in enumerate(regions) for _ in pieces]
    tiles = [p for _,pieces,_ in regions for p in pieces]
    outline,seams,pairs = _boundaries(tiles,owners,depths,lift,centers)
    row_x = (np.asarray(grid)[::columns]-origin) @ u
    stations = np.interp(np.asarray(centers)[:,0],row_x,np.linspace(0.,1.,len(row_x)))
    return dict(origin=origin.tolist(),normal=normal.tolist(),direction=u.tolist(),width_axis=v.tolist(),
                grid=grid,columns=columns,outline=outline,seams=seams,pairs=pairs,convex=[convex for _,_,convex in regions],
                stations=stations.tolist(),
                centers=[lift(xy,d) for xy,d in zip(centers,depths)],
                polygons=[[lift(pt,d) for pt in p] for p,d in zip(projected,depths)])


def _frame(tangent, width):
    across = _unit(width)
    along = _unit(tangent-across*np.dot(across,tangent))
    return np.column_stack((along,across,np.cross(along,across)))


def _sample_row(grid, row, t, fraction):
    rail = grid[:,0]*(1-fraction) + grid[:,1]*fraction
    a,b = rail[row],rail[row+1]
    m0 = b-a if row==0 else (b-rail[row-1])/2
    m1 = b-a if row==len(grid)-2 else (rail[row+2]-a)/2
    tangent = (6*t*t-6*t)*(a-b) + (3*t*t-4*t+1)*m0 + (3*t*t-2*t)*m1
    width = (1-t)*(grid[row,1]-grid[row,0])+t*(grid[row+1,1]-grid[row+1,0])
    point = (2*t**3-3*t*t+1)*a+(t**3-2*t*t+t)*m0+(-2*t**3+3*t*t)*b+(t**3-t*t)*m1
    return point,_frame(tangent,width)


def _weights(t, count):
    """Interpolating cubic weights and first derivatives, linear at the borders."""
    x = np.clip(t, 0., 1.)*(count-1)
    i = np.minimum(x.astype(int), count-2)
    t = x-i
    h = t*t*(3-2*t)
    a,b = t*(1-t)**2, t*t*(t-1)
    da,db,dh = (1-t)*(1-3*t), t*(3*t-2), 6*t*(1-t)
    left,right = (i>0), (i+2<count)
    indices = np.stack([i-left,i,i+1,i+1+right],axis=1)
    def basis(a,b,h,total):
        a,b = a/(1.+left), b/(1.+right)
        return np.stack([-a,total-h-b,h+a,b],axis=1)
    return indices,basis(a,b,h,1.),basis(da,db,dh,0.)*(count-1)


def samples(grid, along, across):
    rows,u,du = _weights(np.asarray(along),len(grid))
    cols,v,dv = _weights(np.asarray(across),grid.shape[1])
    block = grid[rows[:,:,None],cols[:,None,:]]
    def blend(a,b):
        return np.einsum('ni,nj,nijk->nk',a,b,block)
    return blend(u,v),blend(du,v),blend(u,dv)


def coordinates(surface, points):
    rest = np.asarray(surface['grid']).reshape(-1,surface.get('columns',2),3)
    u,v = np.asarray(surface['direction']),np.asarray(surface['width_axis'])
    along = np.interp(np.asarray(points)@u,rest[:,0]@u,np.linspace(0.,1.,len(rest)))
    left = np.interp(along,np.linspace(0.,1.,len(rest)),rest[:,0]@v)
    right = np.interp(along,np.linspace(0.,1.,len(rest)),rest[:,-1]@v)
    return along,np.clip((np.asarray(points)@v-left)/np.maximum(1.e-9,right-left),0.,1.)


def _panel_frames(surface,rest,cage,centers):
    """Sample each tile's footprint so edge grips can tilt a wide, rigid tile."""
    uv = coordinates(surface,centers)
    base,du,dv = samples(rest,*uv)
    warped,wu,wv = samples(cage,*uv)
    # For narrow rows one panel can span the entire width. A derivative
    # at the center alone would ignore both edges of a 5-column grid.
    outlines = surface['polygons']
    starts = np.cumsum([0]+[len(p) for p in outlines[:-1]])
    bounds = coordinates(surface,np.concatenate(outlines))
    for axis,(original,edited) in enumerate(((du,wu),(dv,wv))):
        lo = np.minimum.reduceat(bounds[axis],starts)
        hi = np.maximum.reduceat(bounds[axis],starts)
        width = hi-lo
        wide = width*(rest.shape[axis]-1)>1.5
        if not wide.any():
            continue
        other = uv[1-axis][wide]
        def span(grid):
            def edge(at):
                coords = (other,at) if axis else (at,other)
                return samples(grid,*coords)[0]
            return (edge(hi[wide])-edge(lo[wide]))/width[wide,None]
        original[wide] = .25*original[wide]+.75*span(rest)
        edited[wide] = .25*edited[wide]+.75*span(cage)
    return base,du,dv,warped,wu,wv


def _match_seams(surface, warp, normal, dx, warped, depth, normalize):
    """Fit tangent planes jointly, anchored to the user's original bend grid."""
    anchor = .75*warped.mean(axis=1)+.25*warped[:,12]
    if not surface['pairs']:
        return anchor,normal

    # Keep deliberately stepped panels at their original offset from the sheet.
    base = anchor-depth[:,None]*normal
    edges = np.asarray(surface['seams'])
    left,right = np.asarray(surface['pairs']).T
    lengths = np.linalg.norm(edges[:,1]-edges[:,0],axis=1)
    alignment = np.sum(normal[left]*normal[right],axis=1)
    strength = lengths*np.clip(alignment,0.,1.)
    if not np.any(strength):
        return anchor,normal
    strength /= np.median(lengths[lengths>0])

    # Each unknown is a normal offset and two slopes in a tile's tangent
    # frame. Match heights along the lip using two-point Gaussian quadrature.
    x = normalize(dx)
    axes = np.stack((x,np.cross(normal,x)),axis=2)
    fraction = np.array([.2113248654,.7886751346])
    probes = edges[:,0,None]+fraction[None,:,None]*(edges[:,1,None]-edges[:,0,None])
    probes = probes.reshape(-1,3)
    n = np.asarray(surface['normal'])
    probes -= ((probes-surface['grid'][0]) @ n)[:,None]*n
    q = warp(probes)

    def terms(index):
        ids = np.repeat(index,2)
        dist = q-base[ids]
        gradient = np.einsum('ni,nij->nj',dist,axes[ids])
        heights = np.column_stack((np.ones(len(ids)),gradient))
        # Penalize normal differences over the contact strip too. Otherwise
        # two panels can meet on a line but stick out badly past that line.
        slopes = np.column_stack((np.zeros(3*len(index)),axes[index].reshape(-1,2)))
        values = np.r_[np.sum(dist*normal[ids],axis=1),normal[index].ravel()]
        return np.r_[ids,np.repeat(index,3)],np.vstack((heights,slopes)),values

    i,a,ha = terms(left)
    j,b,hb = terms(right)
    if np.max(np.abs(ha-hb)) < 1.e-8:
        return anchor,normal

    spans = (warped-anchor[:,None]) @ axes
    variance = np.mean(spans**2,axis=1)
    width = np.sqrt(spans.var(axis=1).min(axis=1))
    strip = .85*np.minimum(width[left],width[right])
    weights = np.r_[np.repeat(strength,2),np.repeat(strength*strip**2,3)]
    # Resist tilt more along the long side. Penalize moving the whole tile
    # away from the middle of its sampled patch.
    penalty = np.column_stack((np.full(len(anchor),2.),5*np.maximum(variance,1.e-9)))
    change = _solve_contacts(i,j,a,b,ha-hb,weights,penalty)

    # Keep a grip at a crest or valley from being smoothed away. If a rigid
    # plate already bridges a tight curve, don't increase that error further.
    deviation = np.einsum('nki,ni->nk',warped-anchor[:,None],normal)
    allowance = np.maximum(.55*width[:,None],abs(deviation))
    shift = change[:,:1]+np.einsum('nki,ni->nk',spans,change[:,1:])
    ratio = (allowance+np.sign(shift)*deviation)/np.maximum(abs(shift),1.e-12)
    change *= np.clip(ratio.min(axis=1),0.,1.)[:,None]
    base += change[:,:1]*normal
    normal = normalize(normal-np.einsum('nij,nj->ni',axes,change[:,1:]))
    return base+depth[:,None]*normal,normal


def _solve_contacts(i,j,a,b,target,weights,penalty):
    """Bounded preconditioned conjugate gradient, linear storage in contact count."""
    def scatter(value):
        return np.stack([np.bincount(i,a[:,k]*value,minlength=len(penalty))-
                         np.bincount(j,b[:,k]*value,minlength=len(penalty)) for k in range(3)],axis=1)

    diagonal = penalty.copy()
    np.add.at(diagonal,i,weights[:,None]*a*a)
    np.add.at(diagonal,j,weights[:,None]*b*b)
    residual = scatter(weights*target)
    change = np.zeros_like(residual)
    direction = residual/diagonal
    energy = np.sum(residual*direction)
    tolerance = energy*1.e-7
    for _ in range(12):
        if energy<=tolerance:
            break
        diff = np.sum(a*direction[i]-b*direction[j],axis=1)
        product = penalty*direction+scatter(weights*diff)
        step = energy/np.sum(direction*product)
        change += step*direction
        residual -= step*product
        delta = residual/diagonal
        updated = np.sum(residual*delta)
        direction = delta+(updated/energy)*direction
        energy = updated
    return change


def _fit_footprints(surface, rest, cage):
    """Cover each warped footprint with a single uniformly scaled game part."""
    n = np.asarray(surface['normal'])
    outlines = surface['polygons']
    # Measure in the panel's own edge directions. A sheet can include different
    # assets, quarter turns, bevelled corners and origins far from the picked lip.
    axes, centers, sizes = [], [], []
    for outline in outlines:
        p = np.asarray(outline)
        edges = np.roll(p,-1,axis=0)-p
        x = _unit(edges[np.argmax(np.sum(edges*edges,axis=1))])
        basis = np.column_stack((x,np.cross(n,x),n))
        projected = p @ basis
        lo,hi = projected.min(axis=0),projected.max(axis=0)
        axes.append(basis)
        centers.append(basis @ ((lo+hi)*.5))
        sizes.append((hi-lo)[:2])
    axes,centers,sizes = map(np.asarray,(axes,centers,sizes))
    if np.any(sizes < 1e-9):
        raise ValueError('Fill gaps needs panels with measurable width and height.')

    # Sample edges and interior together. An interior grip can stretch a panel
    # even when none of its four corners move.
    steps = np.linspace(-.5,.5,5)
    offsets = np.stack(np.meshgrid(steps,steps),axis=-1).reshape(-1,2)
    points = centers[:,None,:] + (offsets*sizes[:,None,:]) @ axes[:,:,:2].transpose(0,2,1)
    uv = coordinates(surface,points.reshape(-1,3))
    # A tapered grid can stop short of a panel corner. Extend the affine
    # component to that corner instead of clamping the part to the last rail.
    plane = np.asarray([surface['direction'],surface['width_axis']]).T
    coords = (rest-rest[0,0]) @ plane
    change = cage-rest
    slope = np.linalg.lstsq(coords.reshape(-1,2),(change-change[0,0]).reshape(-1,3),rcond=None)[0]
    def warp(points, uv=None):
        if uv is None:
            uv = coordinates(surface,points.reshape(-1,3))
        movement = samples(change-coords@slope,*uv)[0].reshape(points.shape)
        return points+movement+((points-rest[0,0]) @ plane) @ slope

    warped = warp(points,uv)
    patch = warped.reshape(-1,5,5,3)
    dx = (patch[:,:,-1]-patch[:,:,0]).mean(axis=1)
    dy = (patch[:,-1]-patch[:,0]).mean(axis=1)

    def normalize(vec):
        length = np.linalg.norm(vec,axis=1,keepdims=True)
        if np.any(length < 1e-10):
            raise ValueError('The grid has folded flat. Move the points apart or turn off Fill gaps.')
        return vec/length

    normal = normalize(np.cross(dx,dy))
    # Keep stepped faces at their own depth relative to the bent sheet.
    depth = (centers-rest[0,0]) @ n
    warped += (depth[:,None]*(normal-n))[:,None,:]

    anchor,fitted = _match_seams(surface,warp,normal,dx,warped,depth,normalize)
    warped += (depth[:,None]*(fitted-normal))[:,None,:]
    normal = fitted
    dx -= normal*np.sum(normal*dx,axis=1,keepdims=True)
    dy -= normal*np.sum(normal*dy,axis=1,keepdims=True)

    # Find the panel sides on the rim. Prefer aligning to an exposed edge
    # and put spare width on the inside, where adjacent panels can overlap.
    border = np.minimum.reduce([uv[0],1-uv[0],uv[1],1-uv[1]]).reshape(-1,5,5)<.005
    rim_x = border[:,:,[0,-1]].all(axis=1)
    rim_y = border[:,[0,-1],:].all(axis=2)
    rim = np.stack((rim_x,rim_y),axis=1).astype(float)

    def fit_axis(x):
        basis = np.stack((x,np.cross(normal,x),normal),axis=2)
        projected = warped @ basis
        lo,hi = projected.min(axis=1),projected.max(axis=1)
        scale = ((hi-lo)[:,:2]/sizes).max(axis=1)
        return basis,scale,lo,hi

    # Blend the two edge alignments around ties to avoid suddenly flipping
    # the orientation of a panel as the user drags through a diagonal.
    x1,x2 = normalize(dx),normalize(np.cross(dy,normal))
    sa,sb = fit_axis(x1)[1],fit_axis(x2)[1]
    preference = rim_y.any(axis=1).astype(float)-rim_x.any(axis=1)
    weight = np.clip(.5+6*(sb-sa)/np.maximum(sa,sb)+preference,0.,1.)[:,None]
    basis,scale,lo,hi = fit_axis(normalize(weight*x1+(1-weight)*x2))
    # A single flat tile cannot follow a convex crest. Allow a small seam
    # overlap proportional to the out-of-plane excursion, only on bent tiles.
    sag = (hi-lo)[:,2]
    scale = np.maximum(1.,scale)+np.minimum(.08,.25*sag/sizes.min(axis=1))
    middle = (lo+hi)*.5
    middle[:,2] = np.sum(anchor*normal,axis=1)
    excess = sizes*scale[:,None]-(hi-lo)[:,:2]
    middle[:,:2] += .5*excess*(rim[:,:,0]-rim[:,:,1])
    center = np.einsum('nij,nj->ni',basis,middle)
    # Keep a stretched corner inside straight outer rails where possible.
    # Move along the tile's own face so a correction never sinks it into the sheet.
    half = .5*scale[:,None]*sizes
    tangent = (np.stack((dx,dy),axis=2)/sizes[:,None,:]) @ axes[:,:,:2].transpose(0,2,1)
    for axis in plane.T:
        projected = basis[:,:,:2].transpose(0,2,1) @ axis
        radius = np.sum(np.abs(projected)*half,axis=1)
        pos = center @ axis
        extent = warped @ axis
        shift = np.maximum(0.,extent.min()-pos+radius)-np.maximum(0.,pos+radius-extent.max())
        # Follow a pulled corner diagonally back along its grid line. A
        # world-axis correction alone pushes it out through the adjacent rim.
        along = np.einsum('nij,nj->ni',basis[:,:,:2],projected)
        direction = tangent @ axis
        slope = (direction @ axis)[:,None]
        slide = direction/np.maximum(slope,.35)
        valid = (slope>.35) & (np.linalg.norm(slide,axis=1,keepdims=True)<2.)
        center += np.where(valid,slide,along)*shift[:,None]
    linear = (basis @ axes.transpose(0,2,1))*scale[:,None,None]
    translation = center-np.einsum('nij,nj->ni',linear,centers)
    return _transforms(linear,translation)


def solve(surface, grid, pin='START', fill=False):
    """Fit rigid part frames to the grid; reconcile hinges at visible face edges."""
    rest = np.asarray(surface['grid'],dtype=float).reshape(-1,surface.get('columns',2),3)
    cage = np.asarray(grid,dtype=float).reshape(rest.shape).copy()
    centers = np.asarray(surface['centers'])
    if np.max(np.abs(cage-rest)) < 1e-10:
        return [Matrix.Identity(4) for _ in centers]
    if fill:
        return _fit_footprints(surface,rest,cage)
    u,v,n = (np.asarray(surface[k]) for k in ('direction','width_axis','normal'))
    rotations,translations=[],[]
    row_count = len(cage)
    fabric = rest.shape[1] > 2
    if fabric:
        base,du,dv,warped,wu,wv = _panel_frames(surface,rest,cage,centers)
    for i,(center,station) in enumerate(zip(centers,surface['stations'])):
        if fabric:
            rot = _frame(wu[i],wv[i]) @ _frame(du[i],dv[i]).T
            rotations.append(rot)
            translations.append(warped[i]-rot@base[i])
            continue
        s = (row_count-1)*station
        row = min(int(s),row_count-2)
        t = s-row
        strip = rest[row]*(1-t)+rest[row+1]*t
        width = np.dot(strip[1]-strip[0],v)
        fraction = np.clip(np.dot(center-strip[0],v)/width,0,1)
        rest_point, original_axes = _sample_row(rest,row,t,fraction)
        point, edited_axes = _sample_row(cage,row,t,fraction)
        rot = edited_axes @ original_axes.T
        translations.append(point-rot@rest_point)
        rotations.append(rot)
    # Integrate from the pinned end. Constraining a shared point after orienting
    # each rigid part eliminates the split caused by rotating about native origins.
    # Where the hinge axes agree, this also preserves its entire length.
    stations = surface['stations']
    order = sorted(range(len(centers)),key=stations.__getitem__,reverse=(pin=='END'))
    rank = {i:k for k,i in enumerate(order)}
    links=[[] for _ in centers]
    for (i,j),pair in zip(surface['pairs'],surface['seams']):
        a,b = np.asarray(pair)
        if rank[j]<rank[i]:
            i,j=j,i
        links[j].append((i,(a+b)/2,np.linalg.norm(b-a)))
    if pin in ('START','END'):
        idx = 0 if pin=='START' else -1
        endpoint = rest[idx].mean(axis=0)
        pinned_center = cage[idx].mean(axis=0)
        r,t = (0,0.) if idx==0 else (len(rest)-2,1.)
        def endpoint_axes(points):
            if not fabric:
                return _sample_row(points,r,t,.5)[1]
            _,du,dv = samples(points,[float(idx != 0)],[.5])
            return _frame(du[0],dv[0])
        rest_axes = endpoint_axes(rest)
        edited_axes = endpoint_axes(cage)
        end_rotation = edited_axes @ rest_axes.T
    for i in order:
        if links[i]:
            weight = sum(w for _,_,w in links[i])
            if weight > 1e-9:
                joint = sum(w*(translations[j]+(rotations[j]-rotations[i])@p)
                                      for j,p,w in links[i])/weight
                # Keep the surface responsive to in-plane pulls. A pure hinge
                # chain cancels translation of every control except the first.
                translations[i] = .65*translations[i]+.35*joint if fabric else joint
        elif pin in ('START','END'):
            # Fix the attachment edge of rows that actually reach the pinned end.
            uv = (np.asarray(surface['polygons'][i])-endpoint)@u
            tol = max(1e-5,np.ptp(uv)*.02)
            if min(uv)<=tol and max(uv)>=-tol:
                lateral,depth = np.dot(centers[i]-endpoint,v),np.dot(centers[i]-endpoint,n)
                anchor = endpoint+v*lateral+n*depth
                target = pinned_center+end_rotation@(anchor-endpoint)
                translations[i] = target-rotations[i]@anchor
    return _transforms(rotations,translations)


def _transforms(rotations,translations):
    transforms = []
    for rot,tr in zip(rotations,translations):
        m = Matrix(rot.tolist()).to_4x4()
        m.translation = Vector(tr.tolist())
        transforms.append(m)
    return transforms

