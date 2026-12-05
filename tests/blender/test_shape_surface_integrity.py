"""Adversarial sculpt strokes must preserve a valid surface or roll back exactly."""
import os,sys,time
from pathlib import Path
import bpy,numpy as np
bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,report,QA
s=module('shape_surface');health=module('shape_surface_health');shapes=module('shapes')
context=bpy.context
area=next(a for a in context.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')
results=[]
with context.temp_override(area=area,region=region):
    root=shapes.build(context,new=True);s.begin(context,root)
    original=[(p.name,tuple(v for row in p.matrix_basis for v in row)) for p in shapes.shape_parts(root)]
    accepted=rejected=limited=0;times=[]
    rng=np.random.default_rng(701)
    for step in range(32):
        patch=s.Patch(root)
        before=patch.points.copy();topology=health.topology(patch.obj.data)
        if step<7:
            seed=int(np.argmax(patch.points[:,0]));mode='GRAB';radius=4.
            drag=np.array([1.5,0.,0.]);repeats=1
        else:
            candidates=np.flatnonzero(patch.points[:,0]>np.max(patch.points[:,0])-3.)
            seed=int(rng.choice(candidates));mode=('EXPAND','SHRINK','PINCH','GRAB','SMOOTH')[step%5]
            radius=2.5;drag=rng.normal(size=3)*5.;repeats=4 if mode!='GRAB' else 1
        t=time.perf_counter()
        for _ in range(repeats):patch.brush(mode,seed,patch.points[seed],radius,1.,drag)
        limited+=bool(getattr(patch,'limited',False))
        try:patch.commit();accepted+=1
        except ValueError:
            rejected+=1
            np.testing.assert_array_equal(s.positions(patch.obj.data),before)
            assert health.topology(patch.obj.data)==topology
        times.append(time.perf_counter()-t)
        current=health.topology(patch.obj.data)
        assert current==dict(boundary=0,invalid=0,components=1,euler=2),(step,current)
        assert health.valid_geometry(patch.obj.data),f'Crossing or collapsed faces after {mode} {step}'
        assert len(patch.obj.data.vertices)<=s.MAX_VERTS
    assert accepted>=10,(accepted,rejected)
    assert max(v.co.x for v in s.control(root).data.vertices)>12,'Stretching must remain usable'
    assert original==[(p.name,tuple(v for row in p.matrix_basis for v in row)) for p in shapes.shape_parts(root)]
    # Force a nonlocal collision past the interactive limiter to exercise the
    # transactional commit check and exact rollback, including temporary IDs.
    patch=s.Patch(root);before=patch.points.copy()
    bad=before.copy();bad[np.argmax(bad[:,0])]=[-10.,0.,0.]
    s.put(patch.obj.data,bad)
    assert not health.valid_geometry(patch.obj.data)
    object_count=len(bpy.data.objects);mesh_count=len(bpy.data.meshes)
    try:patch.commit()
    except ValueError:pass
    else:raise AssertionError('A crossing surface was accepted')
    np.testing.assert_array_equal(s.positions(patch.obj.data),before)
    assert len(bpy.data.objects)==object_count and len(bpy.data.meshes)==mesh_count
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'stress-surface.blend'))
    results.append(dict(kind='SPHERE',accepted=accepted,rejected=rejected,limited=limited,
                        max_stroke_seconds=max(times),vertices=len(s.control(root).data.vertices),rollback=True))
    s.cancel(root);s.erase(list(root.children_recursive)+[root])
    for kind in ('TORUS','DOME'):
        context.scene.bbe_shape.shell=kind
        root=shapes.build(context,new=True);s.begin(context,root)
        patch=s.Patch(root);initial=patch.topology
        boundary=patch.points[list(patch.boundary)].copy()
        seed=int(np.argmax(patch.points[:,2]))
        patch.brush('GRAB',seed,patch.points[seed],3.,.5,np.array([0.,0.,.6]))
        patch.commit()
        current=health.topology(patch.obj.data)
        assert current['euler']==initial['euler'] and current['components']==initial['components']
        assert not current['invalid'] and bool(current['boundary'])==bool(initial['boundary'])
        assert health.valid_geometry(patch.obj.data)
        if len(boundary):
            after=s.positions(patch.obj.data)
            for point in boundary:assert np.min(np.linalg.norm(after-point,axis=1))<1e-6
        results.append(dict(kind=kind,topology=current))
        s.cancel(root);s.erase(list(root.children_recursive)+[root])
report('shape_surface_integrity',results)
