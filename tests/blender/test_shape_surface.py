"""Mesh-first sculpt, reviewed native tiling, persistence and cancellation."""
import sys
import time
from pathlib import Path
import bpy
import numpy as np
from mathutils import Matrix

bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, report
shapes=module('shapes');sculpt=module('shape_surface');studio=module('shape_studio')
context=bpy.context
area=next(a for a in context.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')

def poses(root):
    return {p[shapes.INDEX]:np.array(p.matrix_basis) for p in shapes.shape_parts(root)}

def matches(a,b):
    assert a.keys()==b.keys()
    for k in a:np.testing.assert_allclose(a[k],b[k],atol=5e-5)

with context.temp_override(area=area,region=region):
    root=shapes.build(context,new=True)
    original=poses(root)
    sculpt.begin(context,root)
    obj=sculpt.control(root)
    root.bbe_shape.sculpt_count=512
    assert obj and not obj.get('ObjectID')
    assert all(p.hide_get() for p in shapes.shape_parts(root))
    assert studio.fields(root.bbe_shape)==('sculpt_radius','sculpt_strength','sculpt_count')
    # Repeated broad grabs create a rounded extension, then smooth its neck.
    times=[]
    for step in range(3):
        patch=sculpt.Patch(root)
        i=int(np.argmax(patch.points[:,0]))
        start=time.perf_counter()
        patch.brush('GRAB',i,patch.points[i],4.,1.,np.array([1.5,0.,0.]))
        patch.commit()
        times.append(time.perf_counter()-start)
    patch=sculpt.Patch(root)
    i=int(np.argmax(patch.points[:,0]))
    patch.brush('SMOOTH',i,patch.points[i],5.,.7)
    patch.commit()
    matches(original,poses(root))
    assert max(v.co.x for v in obj.data.vertices)>9
    assert len(obj.data.vertices)<=sculpt.MAX_VERTS
    # Cancel stroke restores precisely and does not alter the original pieces.
    before=sculpt.positions(obj.data)
    patch=sculpt.Patch(root);i=int(np.argmax(patch.points[:,0]))
    patch.brush('SHRINK',i,patch.points[i],3.,.8);patch.cancel()
    np.testing.assert_allclose(before,sculpt.positions(obj.data),atol=1e-6)
    # Save the editable draft for UI/visual checks.
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'surface-draft.blend'))
    start=time.perf_counter();count=sculpt.preview(context,root);preview_time=time.perf_counter()-start
    assert 32<=count<=4096
    matches(original,poses(root))
    assert obj.hide_get()
    # Preview helpers are never exportable parts.
    holder=next(o for o in root.children if o.get(sculpt.PREVIEW))
    assert all('ObjectID' not in o and shapes.INDEX not in o for o in holder.children_recursive)
    exported=context.scene.nms_main.serialise(objects_only=True)
    assert len(exported)==len(original),(len(exported),len(original))
    sculpt.apply(context,root)
    assert len(shapes.shape_parts(root))==count
    assert not root.get(sculpt.DRAFT)
    applied=poses(root)
    shapes.build(context,owner=root);matches(applied,poses(root))
    for frame in applied.values():
        scale=np.linalg.norm(frame[:3,:3],axis=0)
        assert np.ptp(scale)<2e-5
        assert np.linalg.det(frame[:3,:3])>0
    exported=context.scene.nms_main.serialise(objects_only=True)
    assert len(exported)==count
    assert {r['ObjectID'] for r in exported}=={'^CUBEFLOOR'}
    name=root.name
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'surface-applied.blend'))
    sculpt.begin(context,root)
    patch=sculpt.Patch(root);i=0
    patch.brush('EXPAND',i,patch.points[i],3.,.7);patch.commit()
    sculpt.cancel(root);matches(applied,poses(root))
    # A later resize/deform transports both the tiles and the retained mesh.
    for field,value in [('width',16.),('bend',25.)]:
        gesture=studio.Gesture(root,field);gesture.preview(value);gesture.commit()
    resized=poses(root);shapes.build(context,owner=root);matches(resized,poses(root))
    sculpt.begin(context,root);sculpt.cancel(root);matches(resized,poses(root))
    path=str(QA/'tmp'/'surface-roundtrip.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
root=bpy.data.objects[name];matches(resized,poses(root))
assert sculpt.control(root) and root.get(sculpt.KEY)
report('shape_surface',dict(original=len(original),preview=count,stroke_seconds=times,
                           preview_seconds=preview_time,vertices=len(sculpt.control(root).data.vertices),
                           native_export=True,resize=True,reopen=True,cancel=True))
