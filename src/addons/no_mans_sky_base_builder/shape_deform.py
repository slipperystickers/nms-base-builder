"""Transport rigid native parts over a deformed shape without remeshing them."""
from math import cos, sin
from mathutils import Euler, Matrix, Vector


def dimensions(settings):
    return (settings.width,settings.depth,settings.height)


def point_values(s):
    """Material-space coordinates shared by live controls and saved sculpt snapshots."""
    if hasattr(s, 'deform_points'):
        return [(p.effect, p.center, p.strength) for p in s.deform_points if p.strength]
    return getattr(s, 'extra_points', ())


def bend_planes(s):
    if hasattr(s, 'deform_points'):
        return [getattr(p, 'plane', 0.) for p in s.deform_points if p.effect == 'bend' and p.strength]
    return getattr(s, 'bend_planes', ())


def pinch_axes(s):
    if hasattr(s,'deform_points'):
        return [getattr(p,'pinch_axis',0) for p in s.deform_points if p.effect=='pinch' and p.strength]
    return getattr(s,'pinch_axes',())


def tip_offset(s):
    if s.dimension == 'D3' and getattr(s, 'shell', 'CONE') == 'CONE':
        return getattr(s, 'tip_offset', (0.,)*3)
    return (0.,)*3


def is_deformed(s):
    return bool(s.pinch or s.bend or s.twist or point_values(s) or any(tip_offset(s)))


def needs_cone_fill(root):
    s = root.bbe_shape
    if s.dimension != 'D3' or s.shell != 'CONE':
        return False
    from . import shape_cone
    return shape_cone.enabled(root,s) and shape_cone.KEY not in root


def map_points(points,s):
    offset = tip_offset(s)
    if any(offset):
        from . import shape_cone
        return shape_cone.pull(points, s, offset, _map_controls)
    return _map_controls(points,s)


def _map_controls(points,s):
    import numpy as np
    axial=2 if s.dimension=='D3' else 1
    side=1 if axial==2 else 2
    span=s.height if axial==2 else s.depth
    out=points.copy()
    extra = point_values(s)
    if not (s.pinch or s.twist or s.bend or extra):return out
    bends = [(center / 100 - .5, strength) for effect, center, strength in extra if effect == 'bend']
    # Carry each hinge through the same preceding transforms as its surrounding tiles.
    if bends:
        pivots = np.zeros((len(bends),3))
        pivots[:,axial] = [center * span for center, _ in bends]
        out = np.concatenate((out,pivots))
    position=out[:,axial].copy()
    fraction=position/span
    # Each side spans half the effect, with its own length to the selected center.
    def centered(effect):
        center = getattr(s, effect + '_center', 50.) / 100. - .5
        distance = fraction - center
        half_span = np.where(distance < 0, .5 + center, .5 - center)
        return distance / (2 * half_span), half_span, center

    pinch_position, _, _ = centered('pinch')
    # 0 preserves the original radial pinch. XZ and YZ narrow one axis.
    x,y = out[:,0].copy(),out[:,side].copy()
    def squeeze(factor,axis):
        if axis != 2:
            x[:] *= factor
        if axis != 1:
            y[:] *= factor
    squeeze(1-s.pinch*np.maximum(0.,1-(2*pinch_position)**2)**2,
            getattr(s,'pinch_axis',0) if axial==2 else 0)
    axes = iter(pinch_axes(s) if axial==2 else ())
    for effect, center, strength in extra:
        if effect == 'pinch':
            distance = fraction - (center / 100 - .5)
            radius = np.where(distance < 0, min(.25,center/100), min(.25,1-center/100))
            squeeze(1-strength*np.maximum(0.,1-(distance/radius)**2)**2,next(axes,0))
    angle=s.twist*centered('twist')[0]
    ca,sa=np.cos(angle),np.sin(angle)
    out[:,0]=x*ca-y*sa
    out[:,side]=x*sa+y*ca
    if abs(s.bend)>1e-6:
        plane = getattr(s, 'bend_plane', 0.) if axial == 2 else 0.
        cx, cy = cos(plane), sin(plane)
        transverse = out[:,0]*cx + out[:,side]*cy
        bend_position, half_span, center = centered('bend')
        angle=s.bend*bend_position
        radius=2*half_span*span/s.bend
        # Half-angle form stays accurate close to zero bend.
        delta=2*(radius-transverse)*np.sin(angle/2)**2
        out[:,0]+=cx*delta
        out[:,side]+=cy*delta
        out[:,axial]=center*span+(radius-transverse)*np.sin(angle)
    planes = bend_planes(s) if axial == 2 else ()
    for index, (center, strength) in enumerate(bends):
        # A smooth local hinge. Beyond its transition the rest of the limb rotates rigidly.
        t = np.clip((fraction - center) / .30 + .5, 0, 1)
        angle = strength * t*t*(3-2*t)
        c, sn = np.cos(angle), np.sin(angle)
        plane = planes[index] if index < len(planes) else 0.
        cx, cy = cos(plane), sin(plane)
        pivot_x, pivot_y, pivot_z = out[len(points)+index,[0,side,axial]]
        dx = (out[:,0]-pivot_x)*cx + (out[:,side]-pivot_y)*cy
        dz = out[:,axial]-pivot_z
        delta = (c-1)*dx + sn*dz
        out[:,0] += cx*delta
        out[:,side] += cy*delta
        out[:,axial] = pivot_z - sn*dx + c*dz
    return out[:len(points)]


class Surface:
    """Rest surface sampled once per gesture. All pieces share one vectorized map."""
    def __init__(self,cells,dims,footprint,correction):
        import numpy as np
        self.dims=np.array(dims,dtype=float)
        self.points=np.array([tuple(c[0]) for c in cells]).reshape(-1,3)
        self.u=np.array([tuple(c[1]) for c in cells]).reshape(-1,3)
        self.n=np.array([tuple(c[2]) for c in cells]).reshape(-1,3)
        self.v=np.cross(self.n,self.u)
        self.scales=np.array([c[3] for c in cells])
        self.footprint=footprint
        self.protected=False
        self.match=None
        self.fill_scale=None
        self.aspect=footprint[0]/footprint[1]
        self.correction=np.asarray(correction,dtype=float)

    def matrices(self,s,*,tiles=False):
        import numpy as np
        if not len(self.points):return np.empty((0,4,4))
        dims=np.array(dimensions(s))
        ratio=dims/self.dims
        if s.dimension=='D2':ratio[2]=1
        def deform(points):
            return map_points(points*ratio,s)

        count=len(self.points)
        matrices=np.zeros((count,4,4))
        matrices[:,3,3]=1.
        if (not is_deformed(s) and np.all(ratio==1)):
            pos,u,v,n,scale=self.points,self.u,self.v,self.n,self.scales
        else:
            eps=max(min(self.dims)*.00001,1e-8)
            pos=deform(self.points)
            du=(deform(self.points+self.u*eps)-deform(self.points-self.u*eps))/(2*eps)
            dv=(deform(self.points+self.v*eps)-deform(self.points-self.v*eps))/(2*eps)
            def normalize(rows,fallback):
                norms=np.linalg.norm(rows,axis=1)[:,None]
                return np.where(norms>1e-8,rows/np.maximum(norms,1e-8),fallback)
            u=normalize(du,self.u)
            n=normalize(np.cross(du,dv),self.n)
            v=normalize(np.cross(n,u),self.v)
            scale=self.scales
            if self.protected:
                # Inscribe the rigid tile in its transported cell during a drag.
                # The area divided by each projected extent gives the clearance
                # between opposite sides, including shear from bend or twist.
                dot=lambda a,b: np.einsum('ij,ij->i',a,b)
                area=np.linalg.norm(np.cross(du,dv),axis=1)
                # Inverse of [du dv] in the local u,v frame, applied to the
                # four corners of a tile with the original width/height ratio.
                across_u=abs(dot(dv,v))+abs(dot(dv,u))/self.aspect
                across_v=abs(dot(du,u))+self.aspect*abs(dot(du,v))
                scale=self.scales*area/np.maximum(np.maximum(across_u,across_v),1e-9)
            elif s.fit or self.fill_scale is not None:
                # A twisted cell is a parallelogram. Fit the rigid tile around
                # both edges rather than losing coverage along the shear.
                dot=lambda a,b: np.einsum('ij,ij->i',a,b)
                def fit_width(x,y):
                    return np.maximum(abs(dot(du,x))+abs(dot(dv,x))/self.aspect,
                                      abs(dot(dv,y))+abs(dot(du,y))*self.aspect)
                stretch=fit_width(u,v)
                alt_v=normalize(dv,v);alt_u=normalize(np.cross(alt_v,n),u)
                other=fit_width(alt_u,alt_v)
                # Keep orientations continuous. Blend the two candidate frames
                # across the transition instead of flipping at equal cost.
                weight=np.clip(.5+(stretch-other)/(stretch+other+1e-8)*4,0,1)[:,None]
                u=normalize(u*(1-weight)+alt_u*weight,u)
                v=normalize(np.cross(n,u),v)
                scale=self.scales*np.maximum(fit_width(u,v),.001)
                if self.fill_scale is not None and is_deformed(s):
                    # The tangent at the centre can underestimate a tile on a curved
                    # surface. Include the four transported corners in the fitted span.
                    half_w=self.scales*self.footprint[0]/2
                    half_h=self.scales*self.footprint[1]/2
                    for sign_u,sign_v in ((1,1),(1,-1),(-1,1),(-1,-1)):
                        corner=deform(self.points+self.u*(sign_u*half_w[:,None])+self.v*(sign_v*half_h[:,None]))-pos
                        scale=np.maximum(scale,2*abs(dot(corner,u))/self.footprint[0])
                        scale=np.maximum(scale,2*abs(dot(corner,v))/self.footprint[1])
            if hasattr(self,'wall') and self.wall.any() and is_deformed(s):
                from . import shape_cone
                scale=scale.copy()
                shape_cone.fit(self,deform,pos,u,v,n,scale)
        matrices[:,:3,0]=u*scale[:,None]
        matrices[:,:3,1]=v*scale[:,None]
        matrices[:,:3,2]=n*scale[:,None]
        matrices[:,:3,3]=pos
        if hasattr(self,'sculpt_indices'):
            matrices=matrices[self.sculpt_indices] @ self.sculpt_offsets
        elif hasattr(self,'piece_indices'):
            matrices=matrices[self.piece_indices]
        if self.match is not None:
            from .shape_match import curvature_at_scale, wrap_frames
            wrap_frames(matrices,curvature_at_scale(self.match,s),self.footprint[2]*s.size/(self.fill_scale or 1.))
        if hasattr(self,'layers'):
            from .shape_layers import separate
            separate(self,matrices,s)
        if tiles:return matrices
        local=Matrix.LocRotScale(Vector(s.offset),Euler(s.turn).to_quaternion(),Vector((s.size/(self.fill_scale or 1.),)*3))
        return matrices @ (np.asarray(local) @ self.correction)


def surface(root,s,footprint,correction,*,refined=None,reflow=False,planar=False,budgeted=False,sculpt=False,refit_turn=False):
    if root is not None and root.get('bbe_shape_mesh_tiles'):
        from . import shape_surface, shape_pieces
        result=(shape_surface.refill(root,s,footprint,correction) if reflow and s.fill_gaps and s.fit
                else shape_surface.Surface(root,s,footprint,correction))
        shape_pieces.apply_openings(root,result,s)
        return result
    from types import SimpleNamespace
    from . import shape_layout
    protected = s.fit and (s.filled_2d if s.dimension=='D2' else s.preserve_edges and s.shell in shape_layout.FACETED)
    # Recompute round caps at the new aspect ratio, even without a fitted fill.
    refit_bounds = (protected or shape_layout.custom_ellipse(s)
                    or (s.dimension=='D3' and s.shell=='CONE' and s.fit and s.fill_gaps))
    dims=tuple(root.get('bbe_shape_rest_dims',dimensions(s))) if root and not (reflow and refit_bounds and not root.get('bbe_shape_sculpt')) else dimensions(s)
    layout=SimpleNamespace(width=dims[0],depth=dims[1],height=dims[2],
        **{key:getattr(s,key) for key in ('dimension','outline','shell','detail','sides','flat','fit','filled_2d','preserve_edges','tube_ratio','pole_taper')})
    fill_scale=root.get('bbe_shape_fill_scale') if root is not None else None
    layout.planar=planar
    layout.profile_mode=getattr(s,'profile_mode','AUTO')
    layout.profile=tuple(getattr(s,'profile',(0.,)*4))
    layout.edge_detail=s.edge_detail
    layout.rim_layout=planar and (budgeted or root is None or root.get('bbe_shape_rim_layout',False))
    layout.edge_quality=s.edge_quality
    # Reconstruct old saved rest cells until the first refit.
    layout.part_limit=s.part_limit if budgeted or root is None or root.get('bbe_shape_budgeted') else shape_layout.MAX_PARTS
    if root is None or reflow:
        if not s.fit:fill_scale=None
        elif s.fill_gaps:fill_scale=s.size
    if fill_scale is not None:
        layout.detail=s.detail/fill_scale
        # Fail before allocating ring coordinates for a sub-millimetre size.
        if s.dimension=='D2' and (planar or not s.filled_2d):
            layout.detail=min(layout.detail,layout.part_limit)
        elif layout.detail>(512 if s.dimension=='D2' else 128):
            raise ValueError('This fill exceeds the 4,096-part limit. Increase Piece scale to use fewer parts.')
    turn = 0.
    if s.dimension == 'D3' and s.fit:
        turn = root.get(shape_layout.FILL_TURN, 0.) if root else 0.
        if (root is None or reflow or refit_turn) and s.fill_gaps and not (root and root.get('bbe_shape_sculpt')):
            turn = shape_layout.fill_turn(s)
        if turn:
            # Keep the native pivot correction and final Euler rotation. Only
            # the fitted cell and the row spacing change with the part's spin.
            native = footprint
            footprint = shape_layout.turned_footprint(native, turn)
            axis = 1 if s.shell in shape_layout.POLAR or s.shell == 'TORUS' else 0
            layout.tile_density = native[axis] / footprint[axis]
            if layout.detail * layout.tile_density > 128:
                raise ValueError('This rotation needs too many pieces. Increase Piece scale or choose a wider outside face.')
    tile=getattr(s,"tile_source",None)
    if tile:layout.part_limit=max(1,layout.part_limit//tile.get("part_count",1))
    groups=[]
    if refined is None:refined=root is None or bool(root.get('bbe_shape_refined'))
    from . import shape_layers
    layers=shape_layers.specs(root) if root and s.dimension=='D2' else None
    layout.rim_flags=[]
    if layers:
        all_cells,slots,groups=shape_layers.compose(layout,footprint,layers)
    else:
        all_cells=shape_layout.placements(layout,footprint,groups,refined=refined)
    courses=None
    if s.dimension=='D3' and s.shell=='CONE':
        from . import shape_cone
        courses=shape_cone.expand(root,s,all_cells,groups,footprint,root is None or reflow or refit_turn)
    excluded=set(root.get('bbe_shape_excluded','').split('|')) if root else set()
    if not layers:
        slots=[i for i,group in enumerate(groups) if group not in excluded]
        all_visible=[all_cells[i] for i in slots]
    else:
        all_visible=all_cells
    from .shape_copies import correction_for
    result=Surface(all_visible,dims,footprint,correction_for(root,correction))
    if courses or (s.dimension=='D3' and s.shell=='CONE' and s.fit and s.fill_gaps
                   and not (root and root.get('bbe_shape_sculpt'))):
        # A straight or legacy cone has no extra courses yet. Fit its existing
        # panels during the first drag, then add stretched courses on release.
        import numpy as np
        result.courses, fractions = courses or (None, [1.]*len(groups))
        result.wall=np.array([groups[i]=='Wall' for i in slots])
        result.fraction=np.array([fractions[i] for i in slots if groups[i]=='Wall'])[:,None]
    if layers:
        result.layers=layers
        result.layer_counts=layout.layer_counts
    if planar:
        flags=layout.rim_flags
        result.rim=flags if layers else [bool(flags and flags[i]) for i in slots]
    if root is not None and s.dimension=='D2':
        from .shape_match import KEY
        result.match=root.get(KEY)
    result.protected=protected and not planar
    result.fill_scale=fill_scale
    result.fill_turn=turn
    result.slots=slots
    result.groups=groups
    result.base_slots=slots
    if sculpt or (root is not None and root.get('bbe_shape_sculpt')):
        from . import shape_sculpt
        shape_sculpt.restore(result,root,all_cells)
    from . import shape_pieces
    shape_pieces.apply_openings(root,result,s)
    if len(result.slots)>shape_layout.MAX_PARTS:
        raise ValueError('This shell and its local detail exceed the 4,096-piece limit.')
    return result

