"""Use the same Deform controls as the panel for the global and extra handles."""
from pathlib import Path
import sys
import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module

shapes, studio, deform = map(module, ('shapes','shape_studio','shape_deform'))
ctx = bpy.context
root = shapes.build(ctx,new=True)
s = root.bbe_shape
s.studio_tab = 'DEFORM'
area = next(a for a in ctx.screen.areas if a.type=='VIEW_3D')

def action(name):
    with ctx.temp_override(area=area):
        assert bpy.ops.bbe.shape_action(action=name)=={'FINISHED'}, name

def edit(key,value):
    change = studio.Gesture(root,key)
    change.preview(value)
    change.commit()

def probe(expected):
    actual = deform.map_points(np.array([[1.,1.,0.]]),s)
    np.testing.assert_allclose(actual,[expected],atol=1e-5)

action('PLANES')
assert s.plane_mode
action('PICK_BEND')
action('PLANE_Y')
assert abs(studio.get(s,'bend_plane')-90)<.001
action('PICK_PINCH')
edit('pinch',25)
action('PLANE_X')
probe([.75,1,0])
action('PLANE_Y')
probe([1,.75,0])
action('PLANE_BOTH')
probe([.75,.75,0])
action('ADD_PINCH')
edit('point_0_center',50)
edit('point_0',20)
action('PLANES')
action('PLANE_Y')
probe([.75,.6,0])
action('ADD_BEND')
action('PLANES')
action('PLANE_X')
assert abs(studio.get(s,'point_1_plane'))<.001
assert abs(studio.get(s,'bend_plane')-90)<.001
action('STRENGTH')
assert not s.plane_mode
print('PASS global and per-point pinch and bend plane controls')