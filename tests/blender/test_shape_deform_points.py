"""Check independent Shape Studio point edits through save, rebuild, and removal."""
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA

shapes = module('shapes')
studio = module('shape_studio')
deform = module('shape_deform')
surface = module('shape_surface')
context = bpy.context
root = shapes.build(context,new=True)
s = root.bbe_shape
s.studio_tab = 'DEFORM'

def frames():
    return np.array([np.array(p.matrix_basis) for p in shapes.shape_parts(root)])

def action(name):
    area=next(a for a in context.screen.areas if a.type=='VIEW_3D')
    with context.temp_override(area=area):
        assert bpy.ops.bbe.shape_action(action=name) == {'FINISHED'}

def edit(key,value):
    change = studio.Gesture(root,key)
    change.preview(value)
    change.commit()

baseline = frames()
edit('pinch',-25)
egg = frames()
action('ADD_PINCH')
np.testing.assert_allclose(frames(),egg,atol=1e-5)
edit('point_0_center',75)
edit('point_0',32)
narrow = frames()
assert np.max(abs(narrow-egg)) > .1
action('LOCK_POINT')
try:
    studio.Gesture(root,'point_0')
except ValueError:
    pass
else:
    raise AssertionError('Locked point allowed an edit')
action('ADD_BEND')
edit('point_1_center',30)
edit('point_1',35)
action('ADD_BEND')
edit('point_2_center',78)
edit('point_2',-22)
bent = frames()
assert np.max(abs(bent-narrow)) > .1
assert len(bent)==len(baseline)
for dimension in ('D2','D3'):
    snap=surface.snapshot(s)
    snap['dimension']=dimension
    copy=SimpleNamespace(**snap)
    points=np.array([[.2,-3.,1.2],[.4,3.,-1.2],[.7,2.,3.]])
    warped=deform.map_points(points,copy)
    assert np.isfinite(warped).all()
    np.testing.assert_allclose(surface.unmap(warped,copy),points,atol=3e-5)
name=root.name
path=str(QA/'tmp'/'multi-deform-roundtrip.blend')
bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
root=bpy.data.objects[name]
s=root.bbe_shape
assert len(s.deform_points)==3 and s.deform_points[0].locked
shapes.build(context,owner=root)
np.testing.assert_allclose(frames(),bent,atol=4e-5)
for key in ('point_2','point_1','point_0'):
    s.active_point=key
    if studio.locked(s,key):action('LOCK_POINT')
    action('REMOVE_POINT')
np.testing.assert_allclose(frames(),egg,atol=4e-5)
print('PASS: independent pinch and bends, lock, local transport, rebuild, reopen, removal, stable count')
