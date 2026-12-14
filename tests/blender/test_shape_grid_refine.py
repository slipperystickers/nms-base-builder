"""Real native panel refinement on a 2D bend and a 3D Surface Grid."""
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Matrix, Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, addon

ctx=bpy.context
shapes,bend,adaptive=map(module,('shapes','shape_bend','shape_grid_refine'))


def records():
    ctx.view_layer.update()
    return addon.BUILDER.serialise(for_save=True)['Objects']


def extras(rig):
    return [o for o in rig.children if adaptive.EXTRA in o]


def check_detail(rig,parents):
    assert extras(rig)
    for o in extras(rig):
        source=parents[o[adaptive.EXTRA]]
        assert o.data==source.data and o['ObjectID']==source['ObjectID']
        assert o['refine_test']==source['refine_test']
        assert shapes.INDEX not in o and 'bbe_grid_slot' not in o and bend.SLOT not in o
        assert np.ptp(np.abs(o.scale))<1.e-4
        assert o.scale.length<adaptive.original(source).to_scale().length*.65
    assert len(records())==len(parents)+len(extras(rig))


ctx.scene.nms_main.new_file()
s=ctx.scene.bbe_shape
s.dimension='D2'
s.outline='RECTANGLE'
s.width=s.depth=10
s.fit=s.filled_2d=s.fill_gaps=True
root=shapes.build(ctx,new=True)
ctx.view_layer.update()
parts=shapes.shape_parts(root)
for i,p in enumerate(parts):
    p['refine_test']=i
pr=bend.prepare(ctx,parts,root.matrix_world.translation,Vector((0,0,1)),columns=5)
rig=bend.commit(ctx,pr)
count=len(parts)
assert adaptive.enabled(rig)
assert bend.refine(ctx,rig)==count
rig[adaptive.LIMIT]=count+6
grid=bend.grid(rig)
g=[p.copy() for p in grid]
g[12]+=Vector((0,0,1.8))
bend.set_grid(ctx,rig,g)
poses=[o.matrix_basis.copy() for o in bend.members(rig)]
assert bend.refine(ctx,rig)==count+6
check_detail(rig,bend.members(rig))
assert bend.refine(ctx,rig)==count+6
bend.set_refine(ctx,rig,False)
assert not extras(rig)
np.testing.assert_allclose([o.matrix_basis for o in bend.members(rig)],poses,atol=1.e-5)
assert bend.set_refine(ctx,rig,True)==count+6
bend.set_grid(ctx,rig,grid)
assert bend.refine(ctx,rig)==count
assert not extras(rig)
bend.set_grid(ctx,rig,g)
assert bend.refine(ctx,rig)==count+6
name=rig.name
path=str(QA/'detail.blend')
bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
rig=ctx.scene.objects[name]
check_detail(rig,bend.members(rig))
released=bend.release(ctx,rig)
assert len(released)==count+6 and all(adaptive.EXTRA not in o for o in released)
assert len(records())==len(released)
print('PASS automatic flat detail, budget, reversibility, save, reload, export and release')

surface=module('shape_grid')
ctx.scene.nms_main.new_file()
s=ctx.scene.bbe_shape
s.dimension='D3'
s.shell='SPHERE'
s.width=s.depth=s.height=10
s.fit=s.fill_gaps=True
root=shapes.build(ctx,new=True)
ctx.view_layer.update()
parts=shapes.shape_parts(root)
for i,p in enumerate(parts):
    p['refine_test']=i
session=surface.Session(ctx,parts,{root})
assert session.count==len(parts)
centers=session.grid.centers
offset=centers-centers.mean(axis=0)
new=centers+session.grid.normals*(np.maximum(offset[:,2:],0.)**2*.15)
session.apply(ctx,new)
session.estimate()
assert len(parts)<session.count<=adaptive.limit({},len(parts))
rig=session.commit(ctx)
assert len(rig.children)==session.count
check_detail(rig,surface.originals(rig))
unsplit=[adaptive.original(o) for o in surface.originals(rig)]
old=np.array([o.matrix_world for o in rig.children])
session=surface.Session(ctx,rig=rig)
session.cancel(ctx)
np.testing.assert_allclose([o.matrix_world for o in rig.children],old,atol=1.e-5)
session=surface.Session(ctx,rig=rig)
session.auto=False
rig=session.commit(ctx)
assert not extras(rig)
np.testing.assert_allclose([o.matrix_basis for o in surface.originals(rig)],unsplit,atol=1.e-4)
assert len(records())==len(parts)
# An imported build contains more than one panel type and non-panel models.
# The latter must neither disable the tool nor qualify by dimensions alone.
parts=surface.originals(rig)
parts[0]['ObjectID']='STORAGEPANEL'
parts[1]['ObjectID']='B_COK_D'
parts[2]['ObjectID']='BASE_CAVE2'
parts[3]['ObjectID']='U_SWITCHWALL'
mask=adaptive.eligible_mask(parts)
assert mask.dtype==np.bool_ and mask.tolist()[:5]==[True,False,False,False,True]
assert adaptive.eligible(parts) and not adaptive.flat_eligible(parts)
assert not adaptive.eligible(parts[1:4])
edit=surface.Session(ctx,rig=rig)
edit.auto=True
edit.estimate()
assert edit.count>len(parts)
edit.cancel(ctx)
print('PASS 3D adaptive preview, cancel, reversible re-edit and mixed eligibility')

# Explicit subdivisions can be a strip or a grid. Full world matrices are
# authoritative even when a previous split is displayed and the rig moved.
rig.location+=Vector((.8,4.,-2.))
rig.rotation_euler=(.12,-.6,.25)
rig.scale=(.7,)*3
ctx.view_layer.update()
full=[o.matrix_world.copy() for o in parts]
full[0].translation+=Vector((2.,.5,0.))
def split(index,n):
    return [full[index] @ Matrix.Translation((k*.125,0,0)) @ Matrix.Scale(1./n,4)
            for k in range(n)]
def validate(patches):
    total=adaptive.apply_patches(ctx,rig,parts,full,patches)
    assert total==len(parts)+sum(len(p)-1 for p in patches.values())==len(rig.children)
    ctx.view_layer.update()
    for i,o in enumerate(parts):
        np.testing.assert_allclose(o.matrix_world,patches.get(i,[full[i]])[0],atol=1.e-5)
        np.testing.assert_allclose(rig.matrix_world@adaptive.original(o),full[i],atol=1.e-5)
    for o in extras(rig):
        index=o[adaptive.EXTRA]
        assert mask[index] and shapes.INDEX not in o and surface.SLOT not in o
        assert o['ObjectID']==parts[index]['ObjectID'] and o.data==parts[index].data
        assert any(np.allclose(p,o.matrix_world,atol=1.e-5) for p in patches[index][1:])
    return {o.session_uid for o in extras(rig)}
first=validate({0:split(0,6),4:split(4,2)})
assert first==validate({0:split(0,6),4:split(4,2)})
assert validate({0:split(0,3)}) < first
before={o.name:o.matrix_world.copy() for o in rig.children}
for bad in ({1:split(1,2)},{len(parts):split(0,2)},{0:[]}):
    try:
        adaptive.apply_patches(ctx,rig,parts,full,bad)
    except ValueError:
        pass
    else:
        raise AssertionError('Unsafe patch was accepted.')
    assert len(before)==len(rig.children)
    for o in rig.children:
        np.testing.assert_allclose(o.matrix_world,before[o.name],atol=1.e-5)
assert not validate({})
print('PASS arbitrary splits on transformed rig, stable identity, safe rejection, clean restoration')