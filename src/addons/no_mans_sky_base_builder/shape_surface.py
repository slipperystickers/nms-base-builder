"""Editable sculpt surfaces and explicitly reviewed, single-layer native tiling.

The draft mesh has no game ObjectID. Real pieces are left intact until Apply.
QuadriFlow runs for Preview Tiles and committed refills, never for a brush event.
"""
import json
from heapq import heappop, heappush
from math import cos, sin, pi, tau
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import shape_deform, shape_layout, shapes

KEY = 'bbe_shape_mesh_tiles'
CONTROL = 'bbe_sculpt_surface'
PREVIEW = 'bbe_sculpt_preview'
DRAFT = 'bbe_sculpt_draft'
VISIBILITY = 'bbe_sculpt_visibility'
MAX_VERTS = 30000


def snapshot(s):
    values = {k: getattr(s, k, 50.) for k in ('width', 'depth', 'height', 'bend', 'twist', 'pinch', 'dimension', 'pinch_center', 'bend_center', 'twist_center')}
    values['extra_points'] = [list(point) for point in shape_deform.point_values(s)]
    values['bend_plane'] = getattr(s, 'bend_plane', 0.)
    values['pinch_axis'] = getattr(s,'pinch_axis',0)
    values['pinch_axes'] = list(shape_deform.pinch_axes(s))
    values['bend_planes'] = list(shape_deform.bend_planes(s))
    values['tip_offset'] = list(shape_deform.tip_offset(s))
    return values


def unmap(points, settings, *, initial=None):
    """Invert the existing bend/twist/pinch map for local transport, numerically.

    Damped Newton steps also handle a previously sculpted off-axis surface.
    Refuse singular folds instead of silently destroying the draft.
    """
    if not shape_deform.is_deformed(settings):
        return points.copy()
    guess = points.copy() if initial is None else initial.copy()
    eps = min(shape_deform.dimensions(settings)) * 1e-5
    for _ in range(35):
        residual = shape_deform.map_points(guess, settings) - points
        if np.max(abs(residual)) < eps * .02:
            return guess
        jac = np.stack([(shape_deform.map_points(guess + np.eye(3)[i]*eps, settings) -
                         shape_deform.map_points(guess - np.eye(3)[i]*eps, settings))/(2*eps)
                        for i in range(3)], axis=2)
        try:
            step = np.linalg.solve(jac, residual[..., None])[..., 0]
        except np.linalg.LinAlgError as error:
            raise ValueError('This deformation folds through itself. Reduce Bend or Pinch before sculpting.') from error
        length = np.linalg.norm(step, axis=1)
        guess -= step * np.minimum(1., max(shape_deform.dimensions(settings)) / np.maximum(length, 1e-9))[:, None]
    raise ValueError('Cannot transport this folded deformation. Reduce Bend or Pinch before sculpting.')


def transport(points, before, after):
    old = SimpleNamespace(**before)
    if snapshot(old) == snapshot(after):
        return points.copy()
    rest = unmap(points, old)
    ratio = np.array(shape_deform.dimensions(after)) / shape_deform.dimensions(old)
    return shape_deform.map_points(rest * ratio, after)


def control(root):
    return next((o for o in root.children if o.get(CONTROL)), None)


def positions(mesh):
    result = np.empty(len(mesh.vertices)*3)
    mesh.vertices.foreach_get('co', result)
    return result.reshape(-1, 3)


def put(mesh, points):
    mesh.vertices.foreach_set('co', np.asarray(points).ravel())
    mesh.update()


def erase(objects):
    meshes = {o.data for o in objects if o.type == 'MESH'}
    bpy.data.batch_remove(objects)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def clear_preview(root):
    objects = [o for o in root.children if o.get(PREVIEW)]
    erase([child for o in objects for child in o.children_recursive] + objects)
    root.pop('bbe_sculpt_pending', None)


def visibility(root, hide):
    # children_recursive scans every object in the file. Walk the shell once
    # and include only helpers descending from a live native part.
    parts = set(shapes.shape_parts(root))
    for obj in root.children_recursive:
        if obj not in parts:
            if not obj.get(shapes.HELPER):
                continue
            owner = obj.parent
            while owner and owner != root and owner not in parts:
                owner = owner.parent
            if owner not in parts:
                continue
        if hide:
            if VISIBILITY not in obj:
                obj[VISIBILITY] = [obj.hide_get(), obj.hide_render]
            obj.hide_set(True)
            obj.hide_render = True
        elif VISIBILITY in obj:
            hidden, render = obj[VISIBILITY]
            obj.hide_set(hidden)
            obj.hide_render = render
            del obj[VISIBILITY]


def primitive(s, *, rest_attribute=None):
    """Continuous, welded source topology; native parts never become this mesh."""
    bm = bmesh.new()
    kind = s.shell
    dims = np.array(shape_deform.dimensions(s))
    if kind == 'TORUS':
        rows, cols = 48, 96
        verts = []
        for j in range(rows):
            t = tau*j/rows
            r = 1-s.tube_ratio+s.tube_ratio*cos(t)
            verts.append([bm.verts.new((r*cos(tau*i/cols)*dims[0]/2,
                                       r*sin(tau*i/cols)*dims[1]/2, sin(t)*dims[2]/2)) for i in range(cols)])
        for j in range(rows):
            for i in range(cols):
                bm.faces.new((verts[j][i], verts[j][(i+1)%cols], verts[(j+1)%rows][(i+1)%cols], verts[(j+1)%rows][i]))
    elif kind in shape_layout.POLAR:
        bmesh.ops.create_uvsphere(bm, u_segments=96, v_segments=64, radius=1.)
        if kind == 'DOME':
            bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.z < -1e-6], context='VERTS')
        for v in bm.verts:
            z = max(-1., min(1., v.co.z))
            radius = max(0., 1-z*z)**.5
            if kind == 'SPINDLE' and radius > 1e-9:
                v.co.x *= radius**.8; v.co.y *= radius**.8
            if kind == 'CAPSULE':
                v.co.z = .5*z + (.5 if z > 1e-6 else -.5 if z < -1e-6 else 0)
            if kind == 'DOME':
                v.co.z = 2*z-1
            v.co = Vector(np.asarray(v.co)*dims/2)
    elif kind == 'SUPERELLIPSOID':
        bmesh.ops.create_cube(bm, size=2.)
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=31, use_grid_fill=True)
        for v in bm.verts:
            x,y,z = v.co
            p = np.array((x*np.sqrt(max(0,1-(y*y+z*z)/2+y*y*z*z/3)),
                          y*np.sqrt(max(0,1-(z*z+x*x)/2+z*z*x*x/3)),
                          z*np.sqrt(max(0,1-(x*x+y*y)/2+x*x*y*y/3))))
            v.co = Vector(np.sign(p)*abs(p)**.65*dims/2)
    else:
        n = s.sides if kind == 'PRISM' else 3 if kind == 'WEDGE' else 4 if kind in {'BOX','PYRAMID'} else 64
        ring = shape_layout.ring(kind, n, s.width, s.depth)
        low = [bm.verts.new(p-Vector((0,0,s.height/2))) for p in ring]
        bm.faces.new(tuple(reversed(low)))
        if kind in {'CONE','PYRAMID'}:
            tip = bm.verts.new((0,0,s.height/2))
            for i in range(n):bm.faces.new((low[i], low[(i+1)%n], tip))
        else:
            high = [bm.verts.new(p+Vector((0,0,s.height/2))) for p in ring]
            bm.faces.new(high)
            for i in range(n):bm.faces.new((low[i],low[(i+1)%n],high[(i+1)%n],high[i]))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        # Long triangles on caps need interior samples as well as boundary cuts.
        for _ in range(5):
            long = [e for e in bm.edges if e.calc_length() > min(dims)/20]
            if not long or len(bm.verts)+len(long)*2 > MAX_VERTS:break
            bmesh.ops.subdivide_edges(bm, edges=long, cuts=1, use_grid_fill=True)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    mesh = bpy.data.meshes.new('Sculpt surface (editor only)')
    bm.to_mesh(mesh); bm.free()
    points = positions(mesh)
    if rest_attribute:
        # Retain the undeformed coordinates when a blank changes topology
        # while bent. The resulting fold may have no unique inverse.
        rest = (points / dims).astype(np.float32)
        attr = mesh.attributes.new(rest_attribute, 'FLOAT_VECTOR', 'POINT')
        attr.data.foreach_set('vector', rest.ravel())
        points = rest * dims
    put(mesh, shape_deform.map_points(points, s))
    for face in mesh.polygons:face.use_smooth=True
    return mesh


def begin(context, root):
    if root.get(DRAFT):
        resume(root)
        return
    obj = control(root)
    if obj is None:
        if not shapes.shape_parts(root):
            raise ValueError('Restore at least one piece before sculpting this shape.')
        # Legacy piece offsets do not encode a continuous surface. Keep them
        # intact until the new preview is explicitly applied.
        obj = bpy.data.objects.new('Sculpt surface', primitive(root.bbe_shape))
        root.users_collection[0].objects.link(obj)
        obj.parent = root
        obj[CONTROL] = True
        obj['settings'] = json.dumps(snapshot(root.bbe_shape))
        try:
            exclude_faces(root,obj)
            if root.get('bbe_shape_sculpt'):
                migrate(root, obj)
        except Exception:
            erase([obj])
            raise
        obj['new_draft'] = True
    else:
        put(obj.data, transport(positions(obj.data), json.loads(obj['settings']), root.bbe_shape))
        obj['settings'] = json.dumps(snapshot(root.bbe_shape))
        # Cancel discards a brand-new draft entirely. Only retained meshes
        # require a copy of their previous surface.
        obj['backup'] = obj.data.copy()
        obj['backup_settings'] = obj['settings']
    root[DRAFT] = True
    root.bbe_shape.sculpt_count = max(32, min(shape_layout.MAX_PARTS, len(shapes.shape_parts(root))))
    root.bbe_shape.studio_tab = 'SCULPT'
    if root.bbe_shape.sculpt_brush == 'DETAIL':root.bbe_shape.sculpt_brush = 'SMOOTH'
    resume(root)
    shapes.choose(context, [root])


def exclude_faces(root, obj):
    """Carry explicit shell-face exclusions into the editable surface boundary."""
    excluded=set(root.get('bbe_shape_excluded','').split('|'))-{''}
    if not excluded:return
    from mathutils.kdtree import KDTree
    s=root.bbe_shape
    footprint,_=shapes.part_face(shapes.shape_parts(root)[0],s.face,with_depth=True)
    groups=[]
    cells=shape_layout.placements(s,footprint,groups)
    points=shape_deform.map_points(np.array([tuple(c[0]) for c in cells]),s)
    tree=KDTree(len(points))
    for i,p in enumerate(points):tree.insert(p,i)
    tree.balance()
    bm=bmesh.new();bm.from_mesh(obj.data)
    remove=[]
    centers=np.array([tuple(f.calc_center_median()) for f in bm.faces])
    raw=unmap(centers,s)
    for face,point,rest in zip(bm.faces,centers,raw):
        if s.shell in shape_layout.FACETED and abs(rest[2]-s.height/2)<1e-5:
            blocked='Top' in excluded
        elif s.shell in shape_layout.FACETED and abs(rest[2]+s.height/2)<1e-5:
            blocked='Bottom' in excluded
        else:blocked=groups[tree.find(point)[1]] in excluded
        if blocked:remove.append(face)
    bmesh.ops.delete(bm,geom=remove,context='FACES')
    bm.to_mesh(obj.data);bm.free();obj.data.update()


def migrate(root, obj):
    """Interpolate legacy displacement, excluding old gap-fill and split copies."""
    from mathutils.kdtree import KDTree
    piece = shapes.shape_parts(root)[0]
    footprint, correction = shapes.part_face(piece, root.bbe_shape.face, with_depth=True)
    old = shape_deform.surface(root, root.bbe_shape, footprint, correction)
    original = shape_deform.Surface([(p,u,n,scale) for p,u,n,scale in zip(old.points,old.u,old.n,old.scales)], old.dims, footprint, correction)
    base = original.matrices(root.bbe_shape, tiles=True)
    deformed = old.matrices(root.bbe_shape, tiles=True)
    pairs = [(i, old.base_slots.index(slot)) for i,slot in enumerate(old.slots) if slot in old.base_slots]
    tree = KDTree(len(pairs))
    for k,(_,j) in enumerate(pairs):tree.insert(base[j,:3,3], k)
    tree.balance()
    points = positions(obj.data)
    for k, p in enumerate(points):
        nearby = tree.find_n(p, min(6,len(pairs)))
        weights = np.array([1/max(d,.01)**2 for _,_,d in nearby]); weights /= sum(weights)
        for weight,(_,idx,_) in zip(weights, nearby):
            i,j = pairs[idx]
            points[k] += weight*(deformed[i,:3,3]-base[j,:3,3])
    put(obj.data, points)


def resume(root):
    clear_preview(root)
    obj = control(root)
    obj.hide_set(False); obj.hide_viewport=False; obj.hide_render=True
    obj.hide_select = False
    visibility(root, True)


def cancel(root):
    clear_preview(root)
    obj = control(root)
    if obj:
        backup = obj.get('backup')
        if backup:
            old = obj.data; obj.data=backup; del obj['backup']
            if old.users == 0:bpy.data.meshes.remove(old)
            obj['settings'] = obj.pop('backup_settings')
        if obj.get('new_draft'):
            erase([obj])
        else:obj.hide_set(True)
    visibility(root, False)
    root.pop(DRAFT, None)
    root.bbe_shape.studio_tab='HOME'


class Surface(shape_deform.Surface):
    """Saved native frames transported through subsequent dimension/deform edits."""
    def __init__(self, root, s, footprint, correction, *, stored=None):
        stored = json.loads(root[KEY]) if stored is None else stored
        if stored['shell'] != s.shell or s.dimension != 'D3':
            raise ValueError('Reset sculpt before changing this shape to a different shell.')
        if root.get('bbe_shape_excluded','') != stored.get('excluded',''):
            raise ValueError('Reset sculpt before changing which shell faces are populated.')
        from .shape_copies import correction_for
        correction = correction_for(root, correction)
        frames = np.asarray(stored['frames'])
        scales = np.linalg.norm(frames[:,:3,0], axis=1)
        super().__init__([(m[:3,3],m[:3,0]/a,m[:3,2]/a,a) for m,a in zip(frames,scales)],
                         stored['dims'], footprint, correction)
        self.reference = snapshot(SimpleNamespace(**stored['settings']))
        self.raw = frames
        self.fill_scale = stored['size']
        self.slots = list(range(stored['start'], stored['start']+len(frames)))
        self.base_slots = self.slots.copy()
        self.groups = ['Surface']*len(frames)

    def matrices(self, s, *, tiles=False):
        out = self.raw.copy()
        if snapshot(s) != self.reference:
            eps = max(min(self.dims)*1e-4, 1e-6)
            center = transport(self.points, self.reference, s)
            du = (transport(self.points+self.u*eps, self.reference, s)-transport(self.points-self.u*eps, self.reference, s))/(2*eps)
            dv = (transport(self.points+self.v*eps, self.reference, s)-transport(self.points-self.v*eps, self.reference, s))/(2*eps)
            u = du / np.maximum(np.linalg.norm(du,axis=1)[:,None],1e-9)
            n = np.cross(du,dv); n /= np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-9)
            v = np.cross(n,u)
            # Fit the full transported cell, including shear and curvature;
            # tangent lengths alone leave cracks after bend/twist edits.
            dot=lambda a,b:np.einsum('ij,ij->i',a,b)
            scale=self.scales*np.maximum(abs(dot(du,u))+abs(dot(dv,u))/self.aspect,
                                        abs(dot(dv,v))+abs(dot(du,v))*self.aspect)
            if s.fill_gaps and s.fit:
                for su,sv in ((1,1),(1,-1),(-1,1),(-1,-1)):
                    corner=self.points+self.u*(su*self.scales*self.footprint[0]/2)[:,None]+self.v*(sv*self.scales*self.footprint[1]/2)[:,None]
                    offset=transport(corner,self.reference,s)-center
                    scale=np.maximum(scale,2*abs(dot(offset,u))/self.footprint[0])
                    scale=np.maximum(scale,2*abs(dot(offset,v))/self.footprint[1])
            out[:,:3,:3]=np.stack((u,v,n),axis=2)*scale[:,None,None]
            out[:,:3,3]=center
        if hasattr(self,'piece_indices'):out=out[self.piece_indices]
        if tiles:return out
        from mathutils import Euler
        local=Matrix.LocRotScale(Vector(s.offset),Euler(s.turn).to_quaternion(),Vector((s.size/self.fill_scale,)*3))
        return out @ np.asarray(local) @ self.correction


class Patch:
    """A stroke changes only vertices; graph falloff stays on the hit sheet."""
    def __init__(self, root):
        from . import shape_surface_health as health
        self.root=root
        self.obj=control(root)
        self.points=positions(self.obj.data)
        self.output=self.points.copy()
        self.tiles=self.points  # Read-only baseline for stroke change detection.
        self.changed=set()
        self.limited=False
        self.faces=health.triangles(self.obj.data)
        self.topology=health.topology(self.obj.data)
        self.boundary=set()
        if self.topology['boundary']:
            bm=bmesh.new();bm.from_mesh(self.obj.data);bm.verts.ensure_lookup_table()
            self.boundary={v.index for e in bm.edges if e.is_boundary for v in e.verts}
            bm.free()
        self.index=range(len(self.points))
        normals=np.empty(len(self.points)*3)
        self.obj.data.vertices.foreach_get('normal',normals)
        self.normals=normals.reshape(-1,3)
        self.edges=[[] for _ in self.points]
        indices = np.empty((len(self.obj.data.edges),2), dtype=np.int32)
        self.obj.data.edges.foreach_get('vertices',indices.ravel())
        lengths = np.linalg.norm(self.points[indices[:,0]]-self.points[indices[:,1]],axis=1)
        for (a,b),d in zip(indices.tolist(),lengths.tolist()):
            self.edges[a].append((b,d)); self.edges[b].append((a,d))

    def weights(self, seed, radius, hit):
        dist={seed:np.linalg.norm(self.points[seed]-hit)}
        queue=[(dist[seed],seed)]
        while queue:
            d,i=heappop(queue)
            if d!=dist[i] or d>=radius:continue
            for j,step in self.edges[i]:
                cost=d+step
                if cost<min(radius,dist.get(j,float('inf'))):
                    dist[j]=cost; heappush(queue,(cost,j))
        # A soft flat centre makes a rounded extension, rather than a needle.
        return {i:1-(t*t*(3-2*t)) for i,d in dist.items() if d<radius and i not in self.boundary
                for t in [max(0.,min(1.,(d/radius-.2)/.8))]}

    def brush(self, mode, seed, hit, radius, amount, drag=None):
        weights=self.weights(seed,radius,hit)
        indices=np.array(list(weights),dtype=int)
        if not len(indices):return
        w=np.array(list(weights.values()))[:,None]
        previous=self.output.copy()
        if mode=='GRAB':
            drag=drag*min(1.,radius*1.5/max(np.linalg.norm(drag),1e-9))
            self.output[indices]=self.points[indices]+drag*amount*w
        elif mode in {'SMOOTH','DETAIL'}:
            for _ in range(3):
                before=self.output.copy()
                for i,weight in weights.items():
                    near=[j for j,_ in self.edges[i]]
                    if near:self.output[i]+=(before[near].mean(axis=0)-before[i])*amount*weight*.8
        elif mode=='PINCH':
            direction=hit-self.output[indices]
            direction-=self.normals[indices]*np.sum(direction*self.normals[indices],axis=1)[:,None]
            self.output[indices]+=direction*amount*w*.35
        else:
            self.output[indices]+=self.normals[indices]*radius*(.3 if mode=='EXPAND' else -.3)*amount*w
        self.output=self.safe_step(previous,self.output,indices)
        self.changed.update(indices)
        put(self.obj.data,self.output)

    def safe_step(self, previous, proposed, indices=None):
        """Backtrack steep moves before a face collapses, flips or stretches thin."""
        faces=self.faces
        # Only triangles incident to this dab can have changed. Check them
        # against the original stroke, including their untouched neighbours.
        if indices is not None:
            active = np.zeros(len(self.points), dtype=bool)
            active[indices] = True
            faces = faces[active[faces].any(axis=1)]
            if not len(faces):
                return previous
        # Bound strain over the entire stroke, not just each mouse event.
        a=self.points[faces[:,1]]-self.points[faces[:,0]]
        b=self.points[faces[:,2]]-self.points[faces[:,0]]
        reference=np.cross(a,b)
        area=np.linalg.norm(reference,axis=1)
        edges=np.stack((a,b,b-a),axis=1)
        lengths=np.maximum(np.linalg.norm(edges,axis=2),1e-9)
        delta=proposed-previous
        for fraction in (1.,.5,.25,.125,.0625,.03125,.015625):
            candidate=previous+delta*fraction
            u=candidate[faces[:,1]]-candidate[faces[:,0]]
            v=candidate[faces[:,2]]-candidate[faces[:,0]]
            cross=np.cross(u,v)
            size=np.linalg.norm(cross,axis=1)
            stretch=np.linalg.norm(np.stack((u,v,v-u),axis=1),axis=2)/lengths
            if (np.isfinite(candidate).all() and np.all(size>area*.2) and
                    np.all(np.sum(cross*reference,axis=1)>size*area*.25) and
                    np.max(stretch)<2.5 and np.min(stretch)>.25):
                self.limited |= fraction<1.
                return candidate
        self.limited=True
        return previous

    def cancel(self):put(self.obj.data,self.points)

    def commit(self):
        from . import shape_surface_health as health
        try:
            result=health.maintained_copy(bpy.context,self.obj,
                min(shape_deform.dimensions(self.root.bbe_shape)),MAX_VERTS,self.topology)
        except (ValueError,RuntimeError):
            self.cancel()
            raise
        previous=self.obj.data
        self.obj.data=result
        if previous.users==0:bpy.data.meshes.remove(previous)


def pick(root, origin, direction):
    obj=control(root)
    if not obj or not root.get(DRAFT) or root.get('bbe_sculpt_pending'):return None
    inverse=root.matrix_world.inverted_safe()
    # Blender reuses the mesh's native acceleration tree between hover events
    # and invalidates it on mesh.update(). Avoid copying the entire draft.
    hit,point,normal,index=obj.ray_cast(inverse@origin,(inverse.to_3x3()@direction).normalized())
    if not hit or not 0 <= index < len(obj.data.polygons):return None
    seed=min(obj.data.polygons[index].vertices,key=lambda i:(obj.data.vertices[i].co-point).length_squared)
    return seed, root.matrix_world@point, (inverse.to_3x3().transposed()@normal).normalized()


def quad_frames(mesh, footprint):
    """One rigid panel per remeshed cell, no additive gap-filler pass."""
    frames=[]
    for face in mesh.polygons:
        p=np.array([mesh.vertices[i].co[:] for i in face.vertices])
        center=p.mean(axis=0); n=np.array(face.normal)
        if np.linalg.norm(n)<1e-8:continue
        # Opposing edges average away isolated edge noise. Pick the axis that
        # best matches a rectangular part, keeping every tile uniformly scaled.
        u=(p[1]-p[0]+p[2]-p[3]) if len(p)==4 else p[1]-p[0]
        u-=n*(n@u);u/=max(np.linalg.norm(u),1e-9)
        v=np.cross(n,u)
        extent=lambda a:2*max(abs((p-center)@a))
        scale=max(extent(u)/footprint[0],extent(v)/footprint[1])
        alt=max(extent(v)/footprint[0],extent(u)/footprint[1])
        if alt < scale*.98:u,v,scale=v,-u,alt
        frame=np.eye(4);frame[:3,:3]=np.column_stack((u,v,n))*scale*1.012
        frame[:3,3]=center
        frames.append(frame)
    return np.array(frames)


def _surface_samples(mesh, pitch):
    points = positions(mesh)
    normals = np.empty((len(points), 3), dtype=np.float32)
    mesh.vertices.foreach_get('normal', normals.ravel())
    # A long straight segment can have vertices only at its ends. Include
    # intermediate surface samples without subdividing the editable mesh.
    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.edges.foreach_get('vertices', edges.ravel())
    lengths = np.linalg.norm(points[edges[:,0]] - points[edges[:,1]], axis=1)
    cuts = np.floor(lengths / (.65*pitch)).astype(np.int64)
    ends = np.cumsum(cuts)
    if ends[-1]:
        # Do not allocate one point per cut on a pathological high-aspect
        # mesh. Sample uniformly from the conceptual list of all cuts.
        steps = np.linspace(0, ends[-1]-1, min(ends[-1], MAX_VERTS), dtype=np.int64)
        ids = np.searchsorted(ends, steps, side='right')
        t = ((steps - ends[ids] + cuts[ids] + 1) / (cuts[ids]+1))[:,None]
        a, b = edges[ids].T
        samples = points[a]*(1-t) + points[b]*t
        directions = normals[a]*(1-t) + normals[b]*t
        directions /= np.maximum(np.linalg.norm(directions, axis=1)[:,None], 1.e-8)
    if len(points) > MAX_VERTS:
        # Blender's own dynamic topology can exceed the studio mesh limit.
        ids = np.linspace(0, len(points)-1, MAX_VERTS, dtype=np.int64)
        points, normals = points[ids], normals[ids]
    if ends[-1]:
        points = np.vstack((points, samples))
        normals = np.vstack((normals, directions))
    return points, normals


def _repair_thin_regions(mesh, frames, footprint, pitch, limit):
    """Check the authored shell in the reverse direction as well.

    A remesher can drop entire limbs. Measure distance to the finite faces
    so large fitted panels still count even far from their centres.
    """
    points, normals = _surface_samples(mesh, pitch)
    half_u = frames[:, :3, 0] * (.5 * footprint[0])
    half_v = frames[:, :3, 1] * (.5 * footprint[1])
    corners = np.stack([frames[:, :3, 3] + u * half_u + v * half_v
                        for u, v in ((-1,-1), (1,-1), (1,1), (-1,1))], axis=1)
    tiles = BVHTree.FromPolygons(corners.reshape(-1,3), np.arange(4*len(frames)).reshape(-1,4))
    tolerance = .27*pitch
    gaps = []
    for i, (p, n) in enumerate(zip(points, normals)):
        _, normal, _, distance = tiles.find_nearest(p)
        if distance < tolerance:
            # A nearby tile on the opposite side of a thin leg doesn't
            # cover this side. Look for one facing towards the sample.
            if normal.dot(n) > .25 or any(hit[1].dot(n) > .25
                                          for hit in tiles.find_nearest_range(p, tolerance)):
                continue
        if n @ n > .9:
            # Keep the distances ordered even near a joint. A flat minimum
            # score makes ties depend on vertex order between mirrored legs.
            gaps.append((i, distance + tolerance))
    if not gaps:
        return frames
    ids, score = zip(*gaps)
    ids = np.asarray(ids)
    points = points[ids]
    normals = normals[ids].astype(float)
    normals /= np.linalg.norm(normals, axis=1)[:,None]
    score = np.asarray(score)
    extra = []
    width = 1.1*pitch
    scale = width / max(footprint[:2])
    while len(extra) < limit:
        # The most distant uncovered sample goes first, so the budget is
        # distributed across all islands even on a low-detail preview.
        i = np.argmax(score)
        if score[i] <= 0:
            break
        p, n = points[i], normals[i]
        delta = points - p
        distance = np.linalg.norm(delta, axis=1)
        # Align the long edge to the direction with the least change in
        # surface normal, e.g. along a narrow tube rather than across it.
        local = normals[distance < 1.25*pitch]
        _, axes = np.linalg.eigh(local.T @ local)
        u = axes[:,0] - (n @ axes[:,0])*n
        u = u/np.linalg.norm(u) if np.linalg.norm(u) > .1 else np.array(Vector(n).orthogonal().normalized())
        v = np.cross(n, u)
        frame = np.eye(4)
        frame[:3,:3] = np.column_stack((u,v,n)) * scale
        frame[:3,3] = p
        extra.append(frame)
        # Count coverage only where a short outward normal intersects
        # this finite panel. Never credit the opposite side of a leg.
        facing = normals @ n
        height = (delta @ n) / np.maximum(facing, .1)
        projected = delta - normals*height[:,None]
        near = ((abs(projected @ u) <= .5*scale*footprint[0]) &
                (abs(projected @ v) <= .5*scale*footprint[1]) &
                (abs(height) <= .45*width) & (facing > .3))
        score[near] = 0
        score = np.minimum(score, distance+.35*width*(1-facing))
    return np.concatenate((frames, extra))


def calculate_frames(context, root, mesh, count, footprint):
    """Plan a fitted layout without changing the authored mesh or native pieces."""
    if count > shape_layout.MAX_PARTS:
        raise ValueError('This fill exceeds the 4,096-part limit. Increase Piece scale to use fewer parts.')
    frames = _layout_frames(context, root, mesh, count, footprint)
    if len(frames) > shape_layout.MAX_PARTS:
        # QuadriFlow's count is approximate. Rebalance the full layout near
        # the hard limit instead of truncating the newly recovered extremities.
        revised = max(32, int(.90 * count * shape_layout.MAX_PARTS / len(frames)))
        frames = _layout_frames(context, root, mesh, revised, footprint)
    if len(frames) > shape_layout.MAX_PARTS:
        raise ValueError('Tile layout exceeds 4,096 pieces. Increase Piece scale or lower Target pieces.')
    return frames


def _euler(mesh):
    return len(mesh.vertices) - len(mesh.edges) + len(mesh.polygons)


def _quad_layout(mesh, count):
    result = bpy.ops.object.quadriflow_remesh(use_mesh_symmetry=False, use_preserve_sharp=False,
        use_preserve_boundary=True, preserve_attributes=False, smooth_normals=True,
        mode='FACES', target_faces=count, seed=0)
    return 'FINISHED' in result and len(mesh.polygons) >= 4


def _layout_frames(context, root, mesh, count, footprint):
    work=bpy.data.objects.new('Tile layout calculation',mesh.copy())
    root.users_collection[0].objects.link(work)
    old_active=context.view_layer.objects.active
    selected=list(context.selected_objects)
    try:
        for o in selected:o.select_set(False)
        work.select_set(True);context.view_layer.objects.active=work
        with context.temp_override(object=work,active_object=work,selected_objects=[work],selected_editable_objects=[work]):
            # Long sculpt strokes stretch the source parameter grid. Uniform
            # voxel sampling makes the layout independent of that old density.
            # Keep open rims intact (voxel remeshing would close them).
            bm=bmesh.new();bm.from_mesh(work.data)
            closed=all(e.is_manifold for e in bm.edges);bm.free()
            ready = False
            if closed:
                area = sum(p.area for p in work.data.polygons)
                if not area or not count:
                    raise ValueError('The sculpture needs a nonempty surface and a positive piece count.')
                work.data.remesh_voxel_size = max((area/count)**.5/4, .005)
                work.data.use_remesh_preserve_volume = False
                # A thin ankle can disappear in the voxel grid, disconnecting
                # the foot. Reject changes in topology before fitting the quads.
                try:
                    result = bpy.ops.object.voxel_remesh()
                    if 'FINISHED' in result and _euler(work.data) == _euler(mesh):
                        ready = _quad_layout(work.data, count)
                except RuntimeError:
                    # QuadriFlow can also reject inconsistent voxel normals.
                    pass
                if not ready:
                    discarded = work.data
                    work.data = mesh.copy()
                    if not discarded.users:
                        bpy.data.meshes.remove(discarded)
            if not ready:
                ready = _quad_layout(work.data, count)
        if not ready:
            raise ValueError('The surface could not be tiled. Smooth folded or intersecting areas and try again.')
        frames=quad_frames(work.data,footprint)
        # Some remesher boundary configurations can bridge an open rim. Such
        # cells are not on the authored surface and must never become parts.
        tree=BVHTree.FromPolygons(positions(mesh),[tuple(p.vertices) for p in mesh.polygons])
        keep=[]
        for frame in frames:
            point,normal,_,distance=tree.find_nearest(frame[:3,3])
            scale=np.linalg.norm(frame[:3,2])
            if point is not None and distance<scale*min(footprint[:2])*.4 and normal.dot(Vector(frame[:3,2]))>scale*.3:
                keep.append(frame)
        frames=np.array(keep)
        if not len(frames):raise ValueError('No tiles fit this surface. Smooth the shape and try again.')
        if closed:
            # Use spare capacity when the remesher undershoots the target.
            # Bound the repair pass on pathological inputs and skip open rims.
            # Explicit piece deletions are still filtered later.
            spare = min(count - len(frames), round(count * .35))
            budget = max(8, round(count * .15), spare)
            frames = _repair_thin_regions(mesh, frames, footprint, (area/count)**.5, budget)
        return frames
    finally:
        erase([work])
        for o in selected:
            if o.name in context.view_layer.objects and not o.hide_get():o.select_set(True)
        context.view_layer.objects.active=old_active


def refill(root, s, footprint, correction):
    """Retile the retained mesh, keeping stable coordinates for deleted openings.

    Density is anchored to the first applied layout, so repeated scale changes
    don't compound QuadriFlow's approximate output counts. Publish only after
    shapes.build has successfully allocated the replacement native pieces.
    """
    stored=json.loads(root[KEY])
    # Validate the shell/exclusions even when a fresh layout will be calculated.
    current=Surface(root,s,footprint,correction,stored=stored)
    if abs(stored['size']-s.size)<1e-6:
        return current
    obj=control(root)
    if obj is None:
        raise ValueError('The saved sculpt surface is missing. Restore it before refilling this shape.')
    density_count=stored.get('density_count',len(stored['frames']))
    density_size=stored.get('density_size',stored['size'])
    count=max(32,round(density_count*(density_size/s.size)**2))
    if count>shape_layout.MAX_PARTS:
        raise ValueError('This fill exceeds the 4,096-part limit. Increase Piece scale to use fewer parts.')
    mesh=obj.data.copy()
    try:
        # The control may have been resumed at a newer width/bend. Map it back
        # to the layout's material coordinates so saved openings still line up.
        put(mesh,transport(positions(mesh),json.loads(obj['settings']),SimpleNamespace(**stored['settings'])))
        frames=calculate_frames(bpy.context,root,mesh,count,footprint)
    finally:
        bpy.data.meshes.remove(mesh)
    stored.update(frames=frames.tolist(),size=s.size,count=len(frames),
                  density_count=density_count,density_size=density_size,
                  start=max([100000,*[p[shapes.INDEX]+shape_layout.MAX_PARTS for p in shapes.shape_parts(root)]]))
    result=Surface(root,s,footprint,correction,stored=stored)
    result.pending_layout=json.dumps(stored,separators=(',',':'))
    return result


def preview(context, root):
    clear_preview(root)
    obj=control(root)
    try:
        template=shapes.shape_parts(root)[0]
        footprint,correction=shapes.part_face(template,root.bbe_shape.face,with_depth=True)
        frames=calculate_frames(context,root,obj.data,root.bbe_shape.sculpt_count,footprint)
        # Store a complete proposal before making any display-only instances.
        start=max([100000,*[p[shapes.INDEX]+shape_layout.MAX_PARTS for p in shapes.shape_parts(root)]])
        pending=dict(shell=root.bbe_shape.shell,excluded=root.get('bbe_shape_excluded',''),settings=snapshot(root.bbe_shape),dims=list(shape_deform.dimensions(root.bbe_shape)),
                     size=root.bbe_shape.size,start=start,frames=frames.tolist())
        surf=Surface(root,root.bbe_shape,footprint,correction,stored=pending)
        from . import shape_pieces
        shape_pieces.apply_openings(root,surf,root.bbe_shape)
        display=surf.matrices(root.bbe_shape)
        if not len(display):raise ValueError('All preview pieces are inside intentionally deleted openings.')
        tile = root.bbe_shape.tile_source
        if tile and len(display) * tile['part_count'] > shape_layout.MAX_PARTS:
            raise ValueError('This tile preview exceeds 4,096 game parts. Lower Target pieces and preview again.')
        holder=bpy.data.objects.new('Tile preview (not exported)',None)
        root.users_collection[0].objects.link(holder);holder.parent=root;holder[PREVIEW]=True
        sources=(template, *(h for h in template.children_recursive if h.get(shapes.HELPER)))
        for frame in display:
            remap={}
            for source in sources:
                clone=source.copy()
                for key in list(clone.keys()):del clone[key]
                root.users_collection[0].objects.link(clone)
                clone.hide_viewport=False;clone.hide_render=False;clone.hide_set(False);clone.hide_select=False
                remap[source]=clone
                clone.parent=holder if source==template else remap[source.parent]
                if source==template:clone.matrix_basis=Matrix(frame)
        pending['count']=len(display)
        root['bbe_sculpt_pending']=json.dumps(pending,separators=(',',':'))
        obj.hide_set(True)
        return len(display)
    except Exception:
        clear_preview(root)
        obj.hide_set(False)
        raise
    finally:
        # The active mesh is now hidden. Keep the selection-driven editor open;
        # preview pieces also remain pickable and resolve to this same root.
        shapes.choose(context,[root])


def apply(context, root):
    pending=root.get('bbe_sculpt_pending')
    if not pending:raise ValueError('Preview the tiles before applying them.')
    previous=root.get(KEY)
    legacy=root.get('bbe_shape_sculpt')
    root[KEY]=pending
    root.pop('bbe_shape_sculpt',None)
    visibility(root,False)
    try:shapes.build(context,owner=root)
    except Exception:
        if previous is None:root.pop(KEY,None)
        else:root[KEY]=previous
        if legacy is not None:root['bbe_shape_sculpt']=legacy
        visibility(root,True)
        raise
    clear_preview(root)
    obj=control(root)
    backup=obj.pop('backup',None)
    if backup and backup.users==0:bpy.data.meshes.remove(backup)
    obj.pop('backup_settings',None);obj.pop('new_draft',None)
    obj.hide_set(True)
    root.pop(DRAFT,None)
    root.bbe_shape.studio_tab='HOME'


class BBE_OT_sculpt_surface(bpy.types.Operator):
    bl_idname='bbe.sculpt_surface'
    bl_label='Sculpt surface'
    bl_description='Sculpt the surface, review a fresh tile layout, then apply or cancel'
    bl_options={'UNDO'}
    action:bpy.props.EnumProperty(items=[(k,k.title(),'') for k in ('BEGIN','PREVIEW','RESUME','APPLY','CANCEL')])

    def execute(self,context):
        root=shapes.selected_root(context)
        if not root:return {'CANCELLED'}
        try:
            if self.action=='BEGIN':begin(context,root)
            elif self.action=='PREVIEW':preview(context,root)
            elif self.action=='RESUME':resume(root)
            elif self.action=='APPLY':apply(context,root)
            else:cancel(root)
        except (ValueError,RuntimeError) as error:
            self.report({'WARNING'},str(error));return {'CANCELLED'}
        shapes.choose(context,[root])
        if context.area:context.area.tag_redraw()
        return {'FINISHED'}
