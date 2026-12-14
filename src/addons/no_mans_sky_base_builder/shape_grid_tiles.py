"""Resample bent patches of a native hull in their undeformed face coordinates.

Use the same world-space displacement field for both sides of a seam. Cutting
the *stretched* part into parallel rectangles only reproduces the same shelf.
"""
from functools import lru_cache

from mathutils import Matrix
import numpy as np


def _dot(a,b):
    return np.sum(a*b,axis=-1)


def _unit(a,fallback):
    length = np.linalg.norm(a,axis=-1,keepdims=True)
    return np.where(length>1.e-9,a/np.maximum(length,1.e-9),fallback)


def _allocate(grid,points,normals,eligible,changed,budget):
    """Measure new turning and strain on original contacts, including a peaked grip."""
    i,j = grid.edges.T
    # A neighboring fitting or structural corner isn't part of the same sheet.
    good = eligible[i] & eligible[j] & (changed[i] | changed[j])
    good &= _dot(grid.normals[i],grid.normals[j]) > .54
    a,b = i[good],j[good]
    if not len(a):
        return {}
    i,j = np.r_[a,b],np.r_[b,a]
    span = grid.centers[j]-grid.centers[i]
    advected = points[j]-points[i]
    length = np.linalg.norm(span,axis=1)
    stretch = np.linalg.norm(advected,axis=1)/length
    turn = np.linalg.norm((normals[j]-normals[i])-(grid.normals[j]-grid.normals[i]),axis=1)
    # A pulled peak may have an unchanged center normal even though *both*
    # outgoing edges turned steeply. Include the departure from its tangent.
    slope = abs(_dot(advected,normals[i])-_dot(span,grid.normals[i]))/length
    score = np.zeros(len(points))
    np.maximum.at(score,i,np.maximum(turn,.85*slope)+.8*np.maximum(stretch-1.,0.))
    score[~changed] = 0.
    # A flat patch moving as a unit has no reason to consume the part budget.
    candidates = np.flatnonzero(score>.12)
    order = candidates[np.argsort(-score[candidates],kind='stable')]
    # First distribute detail across the bend. Spend remaining budget on the
    # sharpest crests, avoiding a cascade of splits on subsequent edits.
    ids = order[:budget//3]
    divisions = {int(k):2 for k in ids}
    left = budget-3*len(divisions)
    for k in ids:
        if left<5 or score[k]<.77:
            break
        divisions[int(k)] = 3
        left -= 5
    for k in ids:
        if left<7 or score[k]<1.55:
            break
        divisions[int(k)] = 4
        left -= 7
    return divisions


@lru_cache(maxsize=3)
def _samples(n):
    # Sample corners, four edge midpoints and center for each smaller rectangle.
    axis = np.linspace(-.5,.5,2*n+1)
    uv = np.stack(np.meshgrid(axis,axis),axis=-1).reshape(-1,2)
    cells = np.arange(len(uv)).reshape(len(axis),len(axis))
    offsets = cells[:3,:3].ravel()
    return uv,cells[:-1:2,:-1:2].reshape(-1,1)+offsets


def _neighborhood(grid,k,eligible):
    # Two rings on the original topology. Never interpolate across air, even
    # if a second panel layer now lies directly under the cursor.
    near = {k}
    for _ in range(2):
        near.update([j for i in near for j,_ in grid._adj[i]
                     if eligible[j] and grid.normals[k]@grid.normals[j]>.54])
    return sorted(near)


def _sample(grid,ids,neighbors,points,gradient,uv):
    """Blend local affine predictions in world space with exact center interpolation."""
    span = uv[None,:,:]*grid.sizes[ids,None,:]
    q = grid.centers[ids,None,:]+span@grid.axes[ids].transpose(0,2,1)
    d = q[:,:,None,:]-grid.centers[neighbors][:,None,:,:]
    # Weight in the local panel axes so short edges do not drown out the two
    # ends of a long panel. Include normal distance on rounded shells.
    basis = np.concatenate((grid.axes,grid.normals[:,:,None]),axis=2)
    sizes = np.column_stack((grid.sizes,np.sqrt(grid.sizes.prod(axis=1))))
    coords = np.einsum('bcni,bnij->bcnj',d,basis[neighbors])
    dist2 = np.sum((coords/sizes[neighbors][:,None,:,:])**2,axis=-1)
    w = np.maximum(0.,1.-dist2/3.)**3/np.maximum(dist2,1.e-10)
    w *= (neighbors>=0)[:,None,:]
    w /= np.maximum(1.e-14,w.sum(axis=-1,keepdims=True))
    # The tangent planes intersect just *outside* a curved shell. Average
    # halfway to the tangent to approximate the intervening arc.
    prediction = points[neighbors][:,None,:,:] + np.einsum(
        'bcnj,bnij->bcni',coords[:,:,:,:2],gradient[neighbors])
    prediction += .5*coords[:,:,:,2:]*grid.normals[neighbors][:,None,:,:]
    return (prediction*w[:,:,:,None]).sum(axis=2)


def _fit(grid,ids,cells,rest,n,fill):
    """Fit rigid, uniformly scaled pieces to the sampled outer faces."""
    # Average parallel chords on both sides of each cell for a stable tilt.
    a = (cells[:,:,[2,5,8]]-cells[:,:,[0,3,6]]).mean(axis=2)
    b = (cells[:,:,[6,7,8]]-cells[:,:,[0,1,2]]).mean(axis=2)
    z = _unit(np.cross(a,b),grid.normals[ids,None,:])
    # Preserving the long edge avoids inflating an entire row to absorb shear.
    y = _unit(np.cross(z,a),grid.axes[ids,None,:,1])
    x = np.cross(y,z)
    basis = np.stack((x,y,z),axis=-1)
    samples = cells-cells[:,:,4:5,:]
    projected = samples@basis
    hi,lo = projected.max(axis=2),projected.min(axis=2)
    # Center in the enclosing rectangle. Bias depth toward the actual curved
    # midpoint so even a smooth dome follows its crest.
    offset = (hi+lo)*np.array([.5,.5,.28])
    center = cells[:,:,4,:]+np.einsum('bcij,bcj->bci',basis,offset)
    extent = (hi-lo)[:,:,:2]/grid.sizes[ids,None,:]
    scale = np.maximum(extent.max(axis=2),.85/n)*(1.045 if fill else 1.)
    # A near-singular fold cannot be safely covered by a giant plate.
    scale = np.minimum(scale,3./n)
    original = np.concatenate((grid.axes[ids],grid.normals[ids,:,None]),axis=2)
    linear = (basis@original[:,None,:,:].transpose(0,1,3,2))*scale[:,:,None,None]
    pose = np.tile(np.eye(4),(len(ids),n*n,1,1))
    pose[:,:,:3,:3] = linear
    pose[:,:,:3,3] = center-np.einsum('bcij,bj->bci',linear,grid.centers[ids])
    return pose@rest[ids,None,:,:]


def plan(grid,points,normals,eligible,changed,budget,rest,fill=True):
    """Return poses including the reused original, indexed by original slot."""
    if budget<3 or not changed.any():
        return {}
    divisions = _allocate(grid,points,normals,eligible,changed,budget)
    if not divisions:
        return {}
    _,gradient = grid._frame(points)
    patches = {}
    for n in sorted(set(divisions.values())):
        ids = np.array([i for i,count in divisions.items() if count==n])
        near = [_neighborhood(grid,i,eligible) for i in ids]
        neighbors = np.full((len(ids),max(map(len,near))),-1,dtype=int)
        for row,indices in zip(neighbors,near):
            row[:len(indices)] = indices
        uv,cells = _samples(n)
        sampled = _sample(grid,ids,neighbors,points,gradient,uv)
        poses = _fit(grid,ids,sampled[:,cells],rest,n,fill)
        for k,group in zip(ids.tolist(),poses):
            patches[k] = [Matrix(m.tolist()) for m in group]
    return patches