"""Blender integration checks for Surface Grid topology, brushes and rigid poses."""
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module

Grid = module('shape_grid_geometry').Grid
shapes = module('shapes')
sculpt = module('shape_sculpt')


def check_deltas(grid, points, pin=False, mask=None):
    normals, delta = grid.solve(points,fill=True,mask=mask,pin=pin)
    axes = delta[:,:3,:3]
    scales = np.linalg.norm(axes,axis=1)
    assert np.ptp(scales,axis=1).max() < 1.e-6
    assert (np.linalg.det(axes)>0).all()
    actual = np.einsum('nij,nj->ni',axes,grid.centers)+delta[:,:3,3]
    np.testing.assert_allclose(actual,points,atol=1.e-6)
    np.testing.assert_allclose(np.linalg.norm(normals,axis=1),1.,atol=1.e-6)
    return scales[:,0],delta


# Flat 9x9 patch stacked just above another wall with the same orientation.
def flat():
    xy = np.mgrid[-4:5,-4:5].reshape(2,-1).T
    p = np.column_stack((xy,np.zeros(len(xy))))
    points = np.vstack((p,p+[0.,0.,.10],p+[0.,0.,-.15]))
    normals = np.tile([0.,0.,1.],(len(points),1))
    normals[162:] *= -1.
    grid = Grid(points,normals,np.ones((len(points),2)))
    r = grid.radius
    seed = 40
    assert np.isfinite(grid.distances(seed)).sum()==81
    assert grid.boundary.sum()==3*32
    mask = (np.max(abs(points[:,:2]),axis=1)<=3) & (points[:,2]==0.)
    assert grid.pins(mask).sum()==24
    assert not grid.pins(mask)[seed]
    handles,links = grid.controls(4,mask)
    assert len(handles)==16 and np.all(mask[handles])
    assert np.isin(links,handles).all()
    assert np.all(mask[grid.paths(4,mask)])
    assert len(grid.controls(15,mask)[0])==49
    assert len(grid.controls(2,np.zeros(len(points),dtype=bool))[0])==0
    moved = grid.move(points,seed,(.25,0,1.2),8,mask=mask,pin=True)
    fixed = ~mask | grid.pins(mask)
    np.testing.assert_array_equal(points[fixed],moved[fixed])
    assert moved[seed,2]==1.2
    scale,delta = check_deltas(grid,moved,mask=mask,pin=True)
    np.testing.assert_array_equal(delta[fixed],np.tile(np.eye(4),(fixed.sum(),1,1)))
    assert scale.max()>1.01
    np.testing.assert_array_equal(grid.solve(points)[1],np.tile(np.eye(4),(len(points),1,1)))
    np.testing.assert_allclose(np.linalg.norm(grid.solve(moved,fill=False)[1][:,:3,:3],axis=1),1.)
    # Independent of control density and previous solves.
    grid.controls(6)
    np.testing.assert_allclose(check_deltas(grid,moved,mask=mask,pin=True)[1],delta)
    assert grid.brush(points,seed,'PUSH',r,.5)[seed,2]<0
    assert grid.brush(points,seed,'PULL',r,.5)[seed,2]>0
    assert grid.brush(moved,seed,'SMOOTH',r,.75)[seed,2]<moved[seed,2]
    print("PASS stacked sheets, selected area, pinned border, density, grip and brushes")


def shell(kind):
    ctx = bpy.context
    ctx.scene.nms_main.new_file()
    s = ctx.scene.bbe_shape
    s.dimension='D3'
    s.shell=kind
    s.fit=s.fill_gaps=True
    s.width=s.depth=s.height=16.
    root=shapes.build(ctx,new=True)
    ctx.view_layer.update()
    patch=sculpt.Patch(root)
    p=patch.points
    grid=Grid(p,patch.normals,patch.scales[:,None]*patch.footprint,patch.axes)
    handles,_=grid.controls(5)
    print(kind,len(p),'edges',len(grid.edges),'pins',grid.boundary.sum(),'reachable',
          np.isfinite(grid.distances(0)).sum(),'handles',len(handles),'paths',len(grid.paths(5)))
    assert len(handles)==min(25,len(p))
    assert np.isfinite(grid.distances(0)).all()
    assert not grid.boundary.any(), 'Artificial open rim on closed surface'
    _,at_rest=check_deltas(grid,p)
    np.testing.assert_array_equal(at_rest,np.tile(np.eye(4),(len(p),1,1)))
    seed=int(p[:,0].argmax())
    far=int(p[:,0].argmin())
    inflated=grid.brush(p,seed,'INFLATE',grid.radius,.6)
    assert np.linalg.norm(inflated[seed]-p[seed])>.1
    np.testing.assert_array_equal(inflated[far],p[far])
    check_deltas(grid,inflated)
    flattened=grid.brush(p,seed,'FLATTEN',grid.radius,.8)
    if kind=='SPHERE':
        assert np.max(abs(flattened-p))>.01
    check_deltas(grid,flattened)
    print('PASS',kind,'unchanged at rest, inflate and flatten')


def mixed_hull():
    """A dense tiny decal must not set the brush pitch or hide the hull's neighbors."""
    uv = np.mgrid[-5:6,-8:9].reshape(2,-1).T
    body = np.column_stack((uv*[1.75,.74],np.zeros(len(uv))))
    xy = np.mgrid[-11:12,-11:12].reshape(2,-1).T
    detail = np.column_stack((xy*.1,np.full(len(xy),.14)))
    # An unrelated wall intersects the otherwise smooth outer face.
    points = np.vstack((body,detail,[.45,0,.24]))
    normals = np.tile([0.,0.,1.],(len(points),1))
    normals[-1] = (1.,0.,0.)
    sizes = np.vstack((np.tile([1.80,.75],(len(body),1)),
                       np.full((len(detail),2),.1),[.65,.65]))
    grid = Grid(points,normals,sizes)
    seed = len(body)//2
    default = grid.radius
    tiny = grid.spacing*.5
    assert default<.5 and grid.influence(seed,default)>3.
    assert grid.influence(seed,tiny)==tiny
    assert np.all(np.diff([grid.influence(seed,r) for r in np.linspace(tiny,6.,40)])>0.)
    assert np.isfinite(grid.distances(seed)).sum()==len(body)
    dragged = grid.move(points,seed,(0.,0.,4.),default)
    small = grid.move(points,seed,(0.,0.,.01),tiny)
    assert np.count_nonzero((small!=points).any(axis=1))==1
    assert np.count_nonzero((dragged!=points).any(axis=1))>30
    assert dragged[seed,2]==4.
    assert np.max(np.linalg.norm(np.diff(dragged[:len(body)].reshape(11,17,3),axis=1),axis=2))<1.4
    assert grid.influence(seed,default,4.)>grid.influence(seed,default)
    _,deltas = check_deltas(grid,dragged)
    np.testing.assert_array_equal(deltas[len(body):],np.tile(np.eye(4),(len(detail)+1,1,1)))
    inflated = grid.brush(points,seed,'INFLATE',default,.3)
    assert np.count_nonzero((inflated!=points).any(axis=1))>10
    np.testing.assert_array_equal(inflated[len(body):],points[len(body):])

    # Named shapes stay independent even at perfectly flush contacts.
    groups = np.where(points[:,0]<0,'left','right')
    named = Grid(points,normals,sizes,groups=groups)
    assert not np.isfinite(named.distances(seed)[groups=='left']).any()
    # Many disconnected details must not consume the main surface's handles.
    dots = np.arange(30.)[:,None]*[2.,0.,0.]+[0.,0.,30.]
    isolated = Grid(np.vstack((body,dots)),normals[:len(body)+len(dots)],sizes[:len(body)+len(dots)])
    handles,_ = isolated.controls(5)
    assert np.sum(handles<len(body))>=20
    print("PASS tiny dense overlay, intersecting wall, mixed brush radius and long pulls")


mixed_hull()

flat()
shell('SPHERE')
shell('CYLINDER')
shell('CONE')