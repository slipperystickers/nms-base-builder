"""Adaptive native panel detail shared by Bend and Surface Grid.

One bounded pass over original panel contacts. A split reuses its original
for one section and adds siblings. Every reevaluation starts from the
unsplit transform, so detail cannot multiply across consecutive edits.
"""
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Matrix, Vector

from .shape_layout import MAX_PARTS

AUTO = 'bbe_grid_auto_detail'
LIMIT = 'bbe_grid_part_limit'
EXTRA = 'bbe_grid_extra'
_QUADRANT = 'bbe_grid_quadrant'
_ORIGINAL = 'bbe_grid_full_pose'


def enabled(rig):
    return bool(rig.get(AUTO, True))


def limit(rig, count, *, cap=120):
    default = count + min(cap, 3*max(1, count//12))
    return max(count, min(MAX_PARTS, int(rig.get(LIMIT, default))))


def original(obj):
    data = obj.get(_ORIGINAL)
    if data is None:
        return obj.matrix_basis.copy()
    return Matrix([data[i:i+4] for i in range(0,16,4)])


def release(rig):
    for obj in rig.children:
        for key in (EXTRA, _QUADRANT, _ORIGINAL):
            obj.pop(key,None)


# A thin bounding box alone also accepts switches, decals, cockpit displays
# and dozens of other functional parts. Restrict generated copies to passive
# rectangular building panels. Openings, triangular tiles and light floors
# cannot be resampled like an opaque rectangle.
_PANELS = {
    'BUILDFLATPANEL', 'BUILDSIDEPANEL', 'STORAGEPANEL', 'SHELFPANEL',
    'CUBEFLOOR', 'CUBEWALL', 'PANEL_GLASS', 'ROOMFLOOR', 'WALL', 'WALLTALL',
} | {prefix+'_'+kind for prefix in 'BCFMSTW' for kind in (
    'FLOOR','FLOOR_Q','GFLOOR','WALL','WALLB','WALLM','WALLT','WALL_H',
    'WALL_Q','WALL_Q1','WALL_Q_H','WALL_Q_H1')}


def eligible_mask(parts):
    """Only the individual panel being split must be a safe source.

    Imported builds routinely contain foliage and machinery alongside the
    hull. Avoid Object.children in this loop, which scans the whole scene.
    """
    allowed = np.zeros(len(parts),dtype=bool)
    attached = {o.parent for o in bpy.data.objects
                if o.parent and (o.get('ObjectID') or o.get('GroupID') or o.get('PresetID'))}
    thin_mesh = {}
    for index,obj in enumerate(parts):
        if (obj.type!='MESH' or str(obj.get('ObjectID','')).lstrip('^') not in _PANELS
                or obj in attached or EXTRA in obj or obj.constraints or obj.animation_data
                or obj.library or obj.override_library or obj.get('GroupID') or obj.get('PresetID')
                or (obj.parent and (obj.parent.get('ObjectID') or obj.parent.get('GroupID')
                                    or obj.parent.get('PresetID')))):
            continue
        if obj.data not in thin_mesh:
            thin,short,long = sorted(np.ptp(np.asarray(obj.bound_box),axis=0))
            thin_mesh[obj.data] = short>=1.e-6 and thin<=.56*short and long<=8*short
        allowed[index] = thin_mesh[obj.data]
    return allowed


def eligible(parts):
    return bool(eligible_mask(parts).any())


def flat_eligible(parts):
    # Flat grids share a common orientation and a single subdivision policy.
    return len({o.get('ObjectID') for o in parts})==1 and bool(eligible_mask(parts).all())


def _patches(rig,parts,grid,points,normals,deltas,changed,keep=None):
    """Fit normal derivatives in the local tangent frame at edited tiles."""
    budget = (limit(rig,len(parts))-len(parts))//3
    if keep is None and (not budget or not enabled(rig)):
        return {}
    allowed = eligible_mask(parts) if keep is None else np.ones(len(parts),dtype=bool)
    edges = np.asarray(grid.edges,dtype=int)
    if not len(edges):
        return {}
    moved = np.asarray(changed,dtype=bool) & allowed
    if keep is None and not moved.any():
        return {}
    normals = np.asarray(normals,dtype=float)
    linear = np.asarray(deltas)[:,:3,:3]
    axes = linear @ np.asarray(grid.axes)
    scales = np.linalg.norm(axes,axis=1)
    axes /= np.maximum(scales[:,None,:],1.e-9)
    sizes = np.asarray(grid.sizes)*scales
    centers = np.einsum('nij,nj->ni',linear,grid.centers)+np.asarray(deltas)[:,:3,3]

    # Use only contacts on the same side of the hull. A ridge turning through
    # a right angle is a feature, not an invitation to bridge the corner.
    a,b = edges.T
    valid = (np.sum(normals[a]*normals[b],axis=1)>.54) & allowed[a] & allowed[b]
    a,b = a[valid],b[valid]
    i,j = np.r_[a,b],np.r_[b,a]
    mask = moved[i] if keep is None else np.isin(i,list(keep))
    i,j = i[mask],j[mask]
    span = np.einsum('ni,nij->nj',centers[j]-centers[i],axes[i])
    slope = np.einsum('ni,nij->nj',normals[i]-normals[j],axes[i])
    # Regularized least squares also works for a one-tile-wide ribbon.
    weight = 1./np.maximum(1.e-12,np.sum(span**2,axis=1))
    moments = np.tile(.08*np.eye(2),(len(parts),1,1))
    rhs = np.zeros_like(moments)
    terms = weight[:,None,None]*span[:,:,None]
    np.add.at(moments,i,terms*span[:,None,:])
    np.add.at(rhs,i,terms*slope[:,None,:])
    curvature = np.linalg.solve(moments,rhs)
    curvature = .5*(curvature+curvature.transpose(0,2,1))
    # Rank by the predicted change in normal across the entire face.
    score = np.linalg.norm(curvature*sizes[:,:,None],axis=(1,2))
    ids = keep
    if ids is None:
        ids = [int(k) for k in np.argsort(-score,kind='stable')
               if score[k]>.18 and min(sizes[k])>1.e-5][:budget]
    return {k:(centers[k],normals[k],axes[k],sizes[k],
               curvature[k]*min(1.,1.1/max(score[k],1.e-6))) for k in ids}


def estimate(rig,parts,grid,points,normals,deltas,changed):
    return len(parts)+3*len(_patches(rig,parts,grid,points,normals,deltas,changed))


def _divide(pose,center,normal,axes,size,curvature):
    """Fit four tangents to a quadratic patch, allowing for off-center pivots."""
    result = []
    n = Vector(normal)
    for signs in ((-1,-1),(1,-1),(-1,1),(1,1)):
        uv = .25*size*signs
        gradient = curvature @ uv
        target = Vector(normal-axes@gradient).normalized()
        rotation = n.rotation_difference(target).to_matrix()
        # Enclose the full quarter rectangle projected into the tangent plane.
        # This tiny overlap keeps both center seams covered even on a crest.
        coverage = np.abs(np.linalg.inv(axes.T @ np.asarray(rotation) @ axes))
        grow = max(1.,np.max((coverage@size)/size))*1.03
        transform = (rotation*(.5*grow)).to_4x4()
        height = .5*float(uv@gradient)
        transform.translation = Vector(center+axes@uv+height*normal)-transform.to_3x3()@Vector(center)
        result.append(transform@pose)
    return result


def apply_patches(context,rig,parts,matrices,patches):
    """Apply world-space tile fits using unsplit world poses for every source.

    The first pose in each patch goes on the source itself. An empty patches
    dictionary restores full tiles, including after a save and reload. The
    caller controls density and budget. Arbitrary rectangular splits are OK.
    """
    if len(matrices)!=len(parts) or any(o.parent!=rig or EXTRA in o for o in parts):
        raise ValueError('Surface Grid needs one full pose for every original part.')
    count = len(parts)+sum(len(group)-1 for group in patches.values())
    if count>MAX_PARTS:
        raise ValueError('This subdivision exceeds the Shape Studio part budget.')
    if patches:
        safe = eligible_mask(parts)
        if any(not isinstance(k,(int,np.integer)) or not 0<=k<len(parts) or
               not safe[k] or not len(group) for k,group in patches.items()):
            raise ValueError('Only eligible surface panels can be subdivided.')

    world = rig.matrix_world.inverted()
    poses,local = [],{}
    for k,obj in enumerate(parts):
        inverse = obj.matrix_parent_inverse.inverted() @ world
        poses.append(inverse @ matrices[k])
        if k in patches:
            local[k] = [inverse @ matrix for matrix in patches[k]]
    if not np.isfinite(np.asarray(poses)).all() or any(
            not np.isfinite(np.asarray(group)).all() for group in local.values()):
        raise ValueError('Invalid Surface Grid placement.')
    return _apply(context,rig,parts,poses,local,apply_all=True)


def _apply(context,rig,parts,poses,patches,*,apply_all=False):
    """Stage siblings before deleting obsolete generated objects."""
    old = {}
    for obj in rig.children:
        if EXTRA in obj:
            key = obj[EXTRA],obj[_QUADRANT]
            if key in old or not 0 <= key[0] < len(parts):
                raise ValueError('The detail pieces changed. Release the surface before editing.')
            old[key] = obj
    if not apply_all and not patches and not old and not any(_ORIGINAL in p for p in parts):
        return len(parts)
    discard = []
    snapshots = []
    children = []
    changes = []
    new = []
    try:
        for index,seed in enumerate(parts):
            local = poses[index]
            if index not in patches:
                if _ORIGINAL in seed or (apply_all and local!=seed.matrix_basis):
                    changes.append((seed,local,None))
                continue
            group = patches[index]
            changes.append((seed,group[0],local))
            for q,pose in enumerate(group[1:],1):
                obj = old.pop((index,q),None)
                if obj is not None and (obj.data!=seed.data or obj.get('ObjectID')!=seed.get('ObjectID')
                        or obj.get('UserData')!=seed.get('UserData')
                        or obj.matrix_parent_inverse!=seed.matrix_parent_inverse):
                    discard.append(obj)
                    obj = None
                if obj is None:
                    obj = seed.copy()
                    new.append(obj)
                    for key in ('bbe_grid_slot','bbe_bend_slot','bbe_bend_rest',
                                'bbe_shape_slot','bbe_shape_frame','bbe_shape_paint_uv',_ORIGINAL):
                        obj.pop(key,None)
                    obj[EXTRA],obj[_QUADRANT] = index,q
                    for collection in seed.users_collection:
                        collection.objects.link(obj)
                children.append((obj,pose,None))
        snapshots = [(obj,obj.matrix_basis.copy(),list(obj.get(_ORIGINAL,())))
                     for obj,_,_ in changes+children]
        for obj,pose,base in changes+children:
            if base is None:
                obj.pop(_ORIGINAL,None)
            else:
                obj[_ORIGINAL] = [v for row in base for v in row]
            obj.matrix_basis = pose
        context.view_layer.update()
        discard.extend(old.values())
        if discard:
            bpy.data.batch_remove(discard)
    except Exception:
        for obj,pose,base in snapshots:
            obj.matrix_basis = pose
            if base:
                obj[_ORIGINAL] = base
            else:
                obj.pop(_ORIGINAL,None)
        if new:
            bpy.data.batch_remove(new)
        raise
    return len(parts)+len(children)


def update(context,rig,parts,grid,points,normals,deltas,changed,*,final=True):
    """Apply to freshly posed originals. No scene changes during a 3D preview."""
    if not final:
        return estimate(rig,parts,grid,points,normals,deltas,changed)
    patches = _patches(rig,parts,grid,points,normals,deltas,changed)
    matrices = [o.matrix_world.copy() for o in parts]
    groups = {k:_divide(matrices[k],*patch) for k,patch in patches.items()}
    return apply_patches(context,rig,parts,matrices,groups)


def bend_update(context,rig,parts,poses,layout,rest,*,final):
    """Reuse existing siblings while dragging. Only add or remove on release."""
    previous = {index for index,part in enumerate(parts) if _ORIGINAL in part}
    if not final and not previous:
        return
    patches = {}
    if enabled(rig) and (previous or final) and layout['pairs'] and (not final or flat_eligible(parts)):
        axes,sizes,centers = [],[],[]
        n = np.array(layout['normal'])
        for polygon in layout['polygons']:
            p = np.asarray(polygon)
            edges = np.roll(p,-1,axis=0)-p
            x = edges[np.argmax(np.sum(edges**2,axis=1))]
            x = x/max(1.e-9,np.linalg.norm(x))
            basis = np.column_stack((x,np.cross(n,x)))
            low,high = (p@basis).min(axis=0),(p@basis).max(axis=0)
            centers.append(basis@((low+high)*.5)+n*(p[0]@n))
            axes.append(basis)
            sizes.append(high-low)
        grid = SimpleNamespace(centers=np.asarray(centers),axes=np.asarray(axes),
                               sizes=np.asarray(sizes),edges=layout['pairs'])
        deltas = np.asarray(poses) @ np.linalg.inv(np.asarray(rest))
        normals = deltas[:,:3,:3] @ n
        normals /= np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1.e-9)
        changed = np.asarray(layout.get('convex',[True]*len(parts)))
        patches = _patches(rig,parts,grid,None,normals,deltas,changed,None if final else previous)
    groups = {k:_divide(poses[k],*patch) for k,patch in patches.items()}
    return _apply(context,rig,parts,poses,groups)