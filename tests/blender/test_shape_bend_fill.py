"""Exercise Bend Existing Parts on real, exportable game panels."""
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, addon

ctx=bpy.context
shapes,bend,geo=map(module,('shapes','shape_bend','shape_bend_geometry'))


def poses(rig):
    return np.array([o.matrix_basis for o in bend.members(rig)])


def misses(rig):
    """Probe the warped surface against actual panel footprints in their tilted planes."""
    layout=bend.surface(rig)
    uv=np.linspace(.005,.995,128)
    a,b=np.meshgrid(uv,uv)
    points=geo.samples(np.array(bend.local_grid(rig)).reshape(5,5,3),a.ravel(),b.ravel())[0]
    normal=layout['normal']
    covered=np.zeros(len(points),dtype=bool)
    for shape,pose,rest in zip(layout['polygons'],poses(rig),bend.rest_matrices(rig)):
        inverse=np.asarray(rest) @ np.linalg.inv(pose)
        local=points@inverse[:3,:3].T+inverse[:3,3]
        p=np.array(shape)
        center=p.mean(axis=0)
        # Same physical distance limit for both fits, independent of scale.
        near=(np.abs((local-center)@normal)<.25*np.linalg.norm(inverse[:3,0])) & ~covered
        edges=np.roll(p,-1,axis=0)-p
        outward=np.cross(edges,normal)
        inside=(local[near]-center)@outward.T <= np.sum((p-center)*outward,axis=1)+1.e-7
        covered[near]=inside.all(axis=1)
    return int((~covered).sum())


ctx.scene.nms_main.new_file()
s=ctx.scene.bbe_shape
s.dimension='D2'
s.outline='RECTANGLE'
s.width=s.depth=10
s.fit=s.filled_2d=s.fill_gaps=True
root=shapes.build(ctx,new=True)
ctx.view_layer.update()
parts=shapes.shape_parts(root)
pr=bend.prepare(ctx,parts,root.matrix_world.translation,Vector((0,0,1)),columns=5)
rig=bend.commit(ctx,pr)
assert rig[bend.FILL]
rest=poses(rig)
grid=bend.grid(rig)
print('Original',len(rest),'panels, uncovered',misses(rig))

def test_joint_fit(rig,grid,original_poses):
    """Measure the fitted planes at both ends of each shared seam on a saddle."""
    layout=bend.surface(rig)
    rest=np.array(layout['grid']).reshape(5,5,3)
    g=rest.copy()
    g[:,:,2]=[[1.8,1.25,1.2,1,.4],[.3,.55,.12,.15,.2],[0,-.3,-.8,-.45,.65],[.35,-.15,-.45,.3,.9],[1.1,.25,-.45,-.9,-1.4]]
    g[0,-1]+=[1,1,0]
    g[-1,0]+=[-.6,.7,0]
    g[-1,-1]+=[-.9,.4,0]
    bend.set_grid(ctx,rig,[rig.matrix_world@Vector(p) for p in g.reshape(-1,3)])
    np.testing.assert_allclose(bend.local_grid(rig),g.reshape(-1,3),atol=1.e-5)
    assert len(bend.members(rig))==64
    transforms=poses(rig)@np.linalg.inv(np.array(bend.rest_matrices(rig)))
    normals=transforms[:,:3,:3]@np.array(layout['normal'])
    normals/=np.linalg.norm(normals,axis=1,keepdims=True)
    centers=np.einsum('nij,nj->ni',transforms[:,:3,:3],layout['centers'])+transforms[:,:3,3]
    i,j=np.asarray(layout['pairs']).T
    a,b=np.asarray(layout['seams']).transpose(1,0,2)
    lengths=np.linalg.norm(a-b,axis=1)
    fractions=np.array([.05,.35,.65,.95])[None,:,None]
    points=a[:,None]*(1-fractions)+b[:,None]*fractions
    probes=geo.samples(g,*geo.coordinates(layout,points.reshape(-1,3)))[0].reshape(points.shape)
    def heights(idx):
        return np.einsum('nki,ni->nk',probes-centers[idx,None],normals[idx])
    steps=np.abs(heights(i)-heights(j))
    rms=np.sqrt(np.average((steps**2).mean(axis=1),weights=lengths))
    uncovered=misses(rig)
    print('Saddle seam RMS',rms,'worst',steps.max(),'uncovered',uncovered)
    # Before fitting neighbors together these measured .0695 and .339.
    assert rms<.05 and steps.max()<.22 and uncovered<10
    bend.set_grid(ctx,rig,grid)
    np.testing.assert_allclose(poses(rig),original_poses,atol=1.e-4)


test_joint_fit(rig,grid,rest)
for lift in (0,2):
    deformed=grid.copy()
    deformed[-1]=grid[-1]+(grid[-1]-grid[-5])*.3+Vector((0,0,lift))
    deformed[12]=grid[12]+Vector((0,0,lift*.6))
    bend.set_grid(ctx,rig,deformed)
    fitted=poses(rig)
    ratios=np.linalg.norm(fitted[:,:3,:3],axis=1)/np.linalg.norm(rest[:,:3,:3],axis=1)
    assert ratios.max()>1.2 and np.max(np.ptp(ratios,axis=1))<1.e-4
    after=misses(rig)
    bend.set_fill(ctx,rig,False)
    before=misses(rig)
    print('Lift',lift,'uncovered out of 16384',before,'->',after,'max scale',ratios.max())
    assert before>50 and after<before*.25
    rigid=poses(rig)
    np.testing.assert_allclose(np.linalg.norm(rigid[:,:3,:3],axis=1),
                               np.linalg.norm(rest[:,:3,:3],axis=1),atol=1.e-5)
    bend.set_fill(ctx,rig,True)
    np.testing.assert_allclose(poses(rig),fitted,atol=1.e-5)
bend.set_pin(rig,'START')
bend.set_fill(ctx,rig,False)
np.testing.assert_allclose(poses(rig),rigid,atol=1.e-5)
bend.set_fill(ctx,rig,True)
bend.resize_grid(ctx,rig,6,7)
saved=poses(rig)
name=rig.name
path=str(QA/'bend-fill.blend')
bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
rig=ctx.scene.objects[name]
assert rig[bend.FILL] and len(bend.grid(rig))==42
bend.set_grid(ctx,rig,bend.grid(rig))
np.testing.assert_allclose(poses(rig),saved,atol=1.e-4)
assert len(addon.BUILDER.serialise(for_save=True)['Objects'])==len(rest)
print('PASS rescale, pin, resize, reopen and export')

# Mix different meshes, native origins and starting scales with the broad faces flush.
ctx.scene.nms_main.new_file()
builder=module('builder_v2')
objects=[]
end=0.
for i,asset in enumerate(('STORAGEPANEL','BUILDFLATPANEL')*3):
    obj=builder.add_part(asset,high_res=False).object
    obj.rotation_euler=(0,0,0)
    obj.scale=(.65+.05*i,)*3
    ctx.view_layer.update()
    box=np.array([obj.matrix_world@Vector(c) for c in obj.bound_box])
    lo,hi=box.min(axis=0),box.max(axis=0)
    obj.location+=Vector((end-lo[0],-lo[1],-(lo[2]+hi[2])*.5))
    end+=.96*(hi[0]-lo[0])
    objects.append(obj)
pr=bend.prepare(ctx,objects,Vector((0,0,0)),Vector((0,-1,0)),Vector((1,0,0)),columns=5)
rig=bend.commit(ctx,pr)
assert not rig[bend.FILL]
original=poses(rig)
stretch=[Vector((p.x*1.3,p.y,p.z)) for p in bend.grid(rig)]
bend.set_grid(ctx,rig,stretch)
rigid=poses(rig)
bend.set_fill(ctx,rig,True)
scaled=poses(rig)
ratios=np.linalg.norm(scaled[:,:3,:3],axis=1)/np.linalg.norm(original[:,:3,:3],axis=1)
np.testing.assert_allclose(ratios,1.3,atol=.001)
for polygon,pose,matrix in zip(bend.surface(rig)['polygons'],scaled,original):
    center=(np.min(polygon,axis=0)+np.max(polygon,axis=0))*.5
    actual=(pose@np.linalg.inv(matrix)@np.append(center,1))[:3]
    np.testing.assert_allclose(actual,center*[1.3,1,1],atol=.001)
bend.set_fill(ctx,rig,False)
np.testing.assert_allclose(poses(rig),rigid,atol=1.e-4)
assert set(bend.members(rig))==set(objects)
del rig[bend.FILL]
bend.set_grid(ctx,rig,stretch)
np.testing.assert_allclose(poses(rig),rigid,atol=1.e-4)
print('PASS mixed panel assets and scales, old grids retain rigid fit')