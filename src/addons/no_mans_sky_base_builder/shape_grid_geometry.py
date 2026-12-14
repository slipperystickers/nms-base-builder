"""World-space Surface Grid geometry, independent of Blender objects and UI.

Use a graph on the *original* panel faces, so a brush never jumps to the
opposite side when the user folds a sheet or works near a narrow hull.
"""
from heapq import heappop, heappush

import numpy as np
from mathutils.kdtree import KDTree


def _dot(a, b):
    return np.einsum('ij,ij->i', a, b)


def _unit(a, fallback=None):
    lengths = np.linalg.norm(a, axis=1, keepdims=True)
    out = a / np.maximum(lengths, 1e-10)
    if fallback is None:
        if np.any(lengths < 1e-10):
            raise ValueError("A surface panel has a zero-length axis.")
        return out
    return np.where(lengths > 1e-10, out, fallback)


class Grid:
    """One sample per selected panel, taken on the visible face, never at its pivot."""

    def __init__(self, centers, normals, sizes, axes=None, groups=None):
        self.centers = np.array(centers, dtype=float)
        count = len(self.centers)
        normals = np.asarray(normals, dtype=float)
        self.sizes = np.array(sizes, dtype=float)
        if (not count or self.centers.shape != (count,3) or normals.shape != (count,3)
                or self.sizes.shape != (count,2) or np.min(self.sizes) <= 0
                or not all(np.isfinite(a).all() for a in (self.centers,normals,self.sizes))):
            raise ValueError("Select panels with measurable faces.")
        self.normals = n = _unit(normals)
        if axes is None:
            u = np.eye(3)[np.argmin(np.abs(n),axis=1)]
        else:
            u = np.asarray(axes,dtype=float)
            if u.ndim == 3:
                u = u[:,:,0]
        u = _unit(u-n*_dot(n,u)[:,None])
        self.axes = np.stack((u, np.cross(n,u)),axis=2)
        self._size = np.sqrt(self.sizes.prod(axis=1))
        self.edges = self._contacts(groups)
        self._all = np.ones(count,dtype=bool)
        self._adj = [[] for _ in range(count)]
        i,j = self.edges.T
        lengths = np.linalg.norm(self.centers[i]-self.centers[j],axis=1)
        for (a,b),length in zip(self.edges.tolist(),lengths.tolist()):
            self._adj[a].append((b,length))
            self._adj[b].append((a,length))
        self.spacing = float(np.median(self._size))
        self.radius = 2.8*self.spacing
        # An imported ship can contain thousands of tiny detail parts. A
        # single global pitch would then reach only the clicked hull panel.
        # Cover the long side of rectangular tiles as well as their height.
        self._pitch = np.maximum(self._size,.75*self.sizes.max(axis=1))
        self.boundary = self._boundary(self._adj)
        self._prepare_fit()
        self._dist_cache = self._control_cache = None

    def _contacts(self,groups):
        """Nearby rectangles with compatible tangent planes, including wrap seams."""
        p,n = self.centers,self.normals
        # A decal covering a hull panel can occupy every nearest-neighbor
        # slot. Also query each size band independently on mixed builds.
        labels = groups if groups is not None else [None]*len(p)
        if len(labels)!=len(p):
            raise ValueError("Surface group count changed.")
        buckets = {}
        for i,key in enumerate(labels):
            buckets.setdefault(key,[]).append(i)
        candidates = set()
        def gather(ids,count):
            if len(ids)<2:
                return
            tree = KDTree(len(ids))
            for i in ids:
                tree.insert(p[i],i)
            tree.balance()
            for i in ids:
                for _,j,d in tree.find_n(p[i],min(count,len(ids))):
                    if j!=i and d>1e-7:
                        candidates.add((min(i,j),max(i,j)))
        for ids in buckets.values():
            gather(ids,33)
            pitch = self._size[ids]
            if len(ids)>33 and pitch.max()>2*pitch.min():
                bands = np.floor(np.log2(pitch))
                for band in np.unique(bands):
                    gather(np.asarray(ids)[bands==band].tolist(),17)
        pairs = np.asarray(sorted(candidates),dtype=np.intp).reshape(-1,2)
        i,j = pairs.T
        delta = p[j]-p[i]
        length = np.linalg.norm(delta,axis=1)
        cosine = _dot(n[i],n[j])
        # A chord on curved skin has opposite signed projections onto its
        # endpoint normals. Parallel stacked skins have equal signed projections.
        height = abs(_dot(n[i]+n[j],delta))*.5
        width = np.minimum(self.sizes[i].min(axis=1),self.sizes[j].min(axis=1))
        valid = ((cosine>-.58) & (height<.48*length)
                 & (height<.035*width+.48*length*np.sqrt(np.maximum(0.,1.-cosine))))
        # Separating axes of both rectangles. Allow a modest gap for beveled
        # edges and pre-existing bends, but don't bridge a whole missing tile.
        contact = np.zeros(len(i))
        for a,b in ((i,j),(j,i)):
            projection = abs(np.einsum('nij,ni->nj',self.axes[a],delta))
            support = abs(self.axes[a].transpose(0,2,1) @ self.axes[b])
            reach = .5*(self.sizes[a]+np.einsum('nij,nj->ni',support,self.sizes[b]))
            valid &= np.all(projection<=reach*1.12+width[:,None]*.04,axis=1)
            contact = np.maximum(contact,(projection/reach).max(axis=1))
            # At a sharp crease the footprint must reach the other plane;
            # two unrelated objects can appear adjacent in projection.
            span = abs(np.einsum('nij,ni->nj',self.axes[b],n[a]))
            valid &= abs(_dot(n[a],delta))<=.58*_dot(span,self.sizes[b])+.05*width
        # Avoid bridging to a small decoration sitting inside a broad panel.
        similar = np.maximum(self._size[i],self._size[j])<=2.5*np.minimum(self._size[i],self._size[j])
        valid &= similar | (contact>.76)
        # Separate shells often intersect at the shoulder, feet or trim.
        # Keep angular contacts where the skin actually has an open edge
        # (such as a cylinder cap). A panel already surrounded by a smooth
        # surface should not acquire another set of neighbors behind it.
        smooth = valid & (cosine>.88) & (height<.12*length)
        if np.any(valid & ~smooth):
            neighbors = [[] for _ in p]
            for a,b in pairs[smooth].tolist():
                neighbors[a].append((b,None))
                neighbors[b].append((a,None))
            rim = self._boundary(neighbors)
            valid &= smooth | (rim[i]&rim[j])
        return pairs[valid]

    def _boundary(self,adjacency):
        # On an open edge the projected neighbors occupy only a half plane.
        found = np.ones(len(self.centers),dtype=bool)
        for i,near in enumerate(adjacency):
            if len(near)<3:
                continue
            ids = [j for j,_ in near]
            # Unfold the adjacent plane about its hinge. A cap on a cone
            # can project *behind* its side wall on a simple orthogonal view.
            delta = self.centers[ids]-self.centers[i]
            bisector = self.normals[ids]+self.normals[i]
            uv = (delta-bisector*((delta@self.normals[i])/(bisector@self.normals[i]))[:,None]) @ self.axes[i]
            theta = np.sort(np.arctan2(uv[:,1],uv[:,0]))
            found[i] = np.max(np.diff(theta,append=theta[0]+2*np.pi))>=np.deg2rad(173.)
        return found

    def _selection(self,mask):
        if mask is None:
            return self._all
        selected = np.asarray(mask,dtype=bool)
        if selected.shape != self._all.shape:
            raise ValueError("Surface selection size changed.")
        return selected

    def pins(self,mask=None):
        selected = self._selection(mask)
        rim = self.boundary.copy()
        i,j = self.edges.T
        rim[self.edges[selected[i]!=selected[j]]] = True
        return rim & selected

    def distances(self,index,mask=None):
        """Shortest distances along selected skin. Disconnected pieces stay at infinity."""
        active = self._selection(mask)
        key = (index,active.tobytes())
        if self._dist_cache is not None and self._dist_cache[0]==key:
            return self._dist_cache[1].copy()
        dist = np.full(len(active),np.inf)
        if active[index]:
            self._spread(index,active,dist)
        self._dist_cache = key,dist
        return dist.copy()

    def _spread(self,index,active,dist,owner=None,parent=None):
        dist[index] = 0.
        if owner is not None:
            owner[index] = parent[index] = index
        queue = [(0.,int(index))]
        while queue:
            cost,i = heappop(queue)
            if cost>dist[i]:
                continue
            for j,step in self._adj[i]:
                d = cost+step
                if active[j] and d<dist[j]:
                    dist[j] = d
                    if owner is not None:
                        owner[j],parent[j] = index,i
                    heappush(queue,(d,j))

    def controls(self,density=5,mask=None):
        """Return stable part indices for handles and for the ends of their links."""
        active = self._selection(mask)
        density = max(2,min(15,int(density)))
        key = (density,active.tobytes())
        if self._control_cache is not None and self._control_cache[0]==key:
            return self._control_cache[1]
        chosen = np.flatnonzero(active)
        i,j = self.edges.T
        edges = self.edges[active[i]&active[j]]
        target = len(chosen) if density==15 else min(density*density,len(chosen))
        if target==len(chosen):
            result,paths = (chosen,edges),edges
        else:
            # Incremental geodesic Voronoi cells. Each new handle only revisits
            # vertices closer to itself, and cannot merge separate islands.
            d = np.full(len(active),np.inf)
            d[~active] = -1.
            owner = np.full(len(active),-1,dtype=np.intp)
            parent = owner.copy()
            handles = []
            index = int(chosen[np.argmax(np.linalg.norm(
                self.centers[chosen]-self.centers[chosen].mean(axis=0),axis=1))])
            while len(handles)<target or np.isinf(d[index]):
                # One handle for every island must not consume the density
                # budget for the main surface on a detailed construction.
                if handles and np.isinf(d[index]):
                    target = min(len(chosen),target+1)
                handles.append(index)
                self._spread(index,active,d,owner,parent)
                index = int(np.argmax(d))
            # Join cells at the shortest crossing and trace the route along
            # the skin for the viewport, avoiding chords through a sphere.
            best = {}
            for a,b in edges.tolist():
                u,v = int(owner[a]),int(owner[b])
                if u==v:
                    continue
                k = min(u,v),max(u,v)
                cost = d[a]+d[b]+np.linalg.norm(self.centers[a]-self.centers[b])
                if k not in best or cost<best[k][0]:
                    best[k] = cost,a,b
            routes = set()
            for _,a,b in best.values():
                routes.add((a,b))
                for p in (a,b):
                    while parent[p]!=p:
                        q = int(parent[p])
                        routes.add((min(p,q),max(p,q)))
                        p = q
            links = np.array(sorted(best),dtype=np.intp).reshape(-1,2)
            paths = np.array(sorted(routes),dtype=np.intp).reshape(-1,2)
            result = np.array(handles,dtype=np.intp),links
        self._control_cache = key,result,paths
        return result

    def paths(self,density=5,mask=None):
        """Full-resolution edges tracing the links returned by controls()."""
        self.controls(density,mask)
        return self._control_cache[2]

    def _prepare_fit(self):
        # Cache the linear least-squares displacement gradient in each
        # tangent plane. Thin strips are rank one; the unused axis stays put.
        self._i,self._j = i,j = np.vstack((self.edges,self.edges[:,::-1])).T
        delta = self.centers[j]-self.centers[i]
        uv = np.einsum('ni,nij->nj',delta,self.axes[i])
        self._length = np.linalg.norm(delta,axis=1)
        self._weight = 1./np.maximum(self._length,.2*self.spacing)
        gram = np.zeros((len(self.centers),2,2))
        np.add.at(gram,i,uv[:,:,None]*uv[:,None,:]*self._weight[:,None,None])
        inverse = np.linalg.pinv(gram,rcond=.02,hermitian=True)
        self._coeff = np.einsum('nij,nj->ni',inverse[i],uv)*self._weight[:,None]

    def _frame(self,points):
        displacement = points-self.centers
        i,j = self._i,self._j
        frame = self.axes.copy()
        np.add.at(frame,i,(displacement[j]-displacement[i])[:,:,None]*self._coeff[:,None,:])
        a,b = frame[:,:,0],frame[:,:,1]
        n = _unit(np.cross(a,b),self.normals)
        # The closest rotation to the fitted gradient, weighted by each
        # panel's own aspect ratio to avoid excessive scale on long strips.
        extent = self.sizes**2
        x = _unit(a*extent[:,:1]+np.cross(b,n)*extent[:,1:],self.axes[:,:,0])
        y = _unit(np.cross(n,x),self.axes[:,:,1])
        return np.stack((np.cross(y,n),y,n),axis=2),frame

    def influence(self,index,radius,drag=0.):
        """Local radius in world units. Keep the slider minimum precise."""
        radius = max(float(radius),1.e-8)
        amount = min(1.,max(0.,(radius-.5*self.spacing)/(self.radius-.5*self.spacing)))
        ratio = self._pitch[index]/self.spacing
        local = radius*(ratio if ratio<=1. else 1.+(ratio-1.)*amount)
        # Carry more than one ring on long grabs. Keep short movements local
        # and bound the reach so that the back of the hull stays put.
        extension = min(1.85*abs(float(drag)),4.*self._pitch[index])
        return float(np.hypot(local,extension))

    def _weights(self,index,radius,mask,pin):
        t = np.minimum(1.,self.distances(index,mask)/max(float(radius),1.e-8))
        weights = (1.-t*t)**2
        if pin:
            weights[self.pins(mask)] = 0.
        return weights[:,None]

    def move(self,points,index,delta,radius,mask=None,pin=False):
        """Use a fresh stroke snapshot and the total world drag from press."""
        radius = self.influence(index,radius,np.linalg.norm(delta))
        return np.asarray(points,dtype=float)+self._weights(index,radius,mask,pin)*np.asarray(delta)

    def brush(self,points,index,mode,radius,strength,mask=None,pin=False):
        """One surface-space dab with smooth geodesic falloff."""
        p = np.asarray(points,dtype=float)
        local = self.influence(index,radius)
        offset = np.linalg.norm(p[index]-self.centers[index])
        w = self._weights(index,self.influence(index,radius,offset),mask,pin)*np.clip(strength,0.,1.)
        n = self._frame(p)[0][:,:,2]
        if mode in ('PULL','PUSH'):
            delta = n[index]*(.3*local if mode=='PULL' else -.3*local)
        elif mode in ('INFLATE','EXPAND','SHRINK','DEFLATE'):
            delta = n*(.3*local if mode in ('INFLATE','EXPAND') else -.3*local)
        elif mode=='FLATTEN':
            # Project into the plane through the clicked face at its current tilt.
            delta = ((p[index]-p)@n[index])[:,None]*n[index]
        elif mode=='PINCH':
            delta = p[index]-p
            delta -= _dot(delta,n)[:,None]*n
        elif mode=='SMOOTH':
            # Normal-only Laplacian smooths a ridge without dragging the
            # outline inward around the edges of a flat selection.
            i,j = self._i,self._j
            height = _dot(p[j]-p[i],n[i])
            values = np.zeros(len(p))
            total = np.zeros(len(p))
            np.add.at(values,i,self._weight*height)
            np.add.at(total,i,self._weight)
            delta = n*(values/np.maximum(total,1.e-10))[:,None]
        else:
            raise ValueError("Unknown surface brush.")
        return p+w*delta

    def solve(self,points,fill=True,mask=None,pin=False):
        """Return normals and world deltas for premultiplying the original poses.

        Fit visible faces before accounting for the game's off-center origins.
        A delta contains only a rotation, a uniform scale and a translation.
        """
        p = np.asarray(points,dtype=float)
        if p.shape!=self.centers.shape or not np.isfinite(p).all():
            raise ValueError("The surface points are invalid.")
        active = self._selection(mask).copy()
        if pin:
            active &= ~self.pins(mask)
        # Existing pinned positions still constrain the gradient at the cut.
        # The session preserves their own previously applied transforms.
        frames,gradient = self._frame(p)
        scale = np.ones(len(p))
        if fill:
            # Cover the advected rectangle along both fitted axes. Also
            # account for a peak where opposite gradients cancel at a grip.
            projected = abs(frames[:,:,:2].transpose(0,2,1)@gradient)
            extent = np.einsum('nij,nj->ni',projected,self.sizes)
            scale = np.maximum(scale,(extent/self.sizes).max(axis=1))
            i,j = self._i,self._j
            ratio = np.linalg.norm(p[j]-p[i],axis=1)/self._length
            np.maximum.at(scale,i,ratio)
            # Avoid runaway expansion at nearly coincident panel centers.
            scale = np.minimum(scale,3.)
        original = np.concatenate((self.axes,self.normals[:,:,None]),axis=2)
        linear = (frames @ original.transpose(0,2,1))*scale[:,None,None]
        out = np.tile(np.eye(4),(len(p),1,1))
        moved = active & (np.any(p!=self.centers,axis=1)
                          | (np.max(abs(linear-np.eye(3)),axis=(1,2))>1.e-9))
        out[moved,:3,:3] = linear[moved]
        out[moved,:3,3] = p[moved]-np.einsum('nij,nj->ni',linear[moved],self.centers[moved])
        normals = np.where(moved[:,None],frames[:,:,2],self.normals)
        return normals,out