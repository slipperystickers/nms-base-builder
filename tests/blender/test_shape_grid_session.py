"""Surface Grid sessions on real generated shells and grouped native parts."""
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, addon

ctx = bpy.context
grid, shapes, detail = map(module, ('shape_grid','shapes','shape_grid_refine'))
Group = module('group').Group
builder = module('builder_v2')


def check_export(count):
    ctx.view_layer.update()
    records = addon.BUILDER.serialise(for_save=True)['Objects']
    assert len(records)==count, (count,len(records))
    for record in records:
        assert all(np.isfinite(record[k]).all() for k in ('Position','Up','At'))


def poses(parts):
    ctx.view_layer.update()
    return {obj.name:np.array(obj.matrix_world) for obj in parts}


def compare(parts,expected):
    actual = poses(parts)
    assert expected.keys()==actual.keys()
    for k in expected:
        np.testing.assert_allclose(actual[k],expected[k],atol=.0001,err_msg=k)


def start(objects):
    shapes.choose(ctx,objects)
    area = next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
    region = next(r for r in area.regions if r.type=='WINDOW')
    with ctx.temp_override(area=area,region=region):
        return grid.Session(ctx,*grid.targets(ctx))


def stroke(edit):
    p = edit.grid.centers
    seed = int(p[:,0].argmax())
    edit.mask[:] = p[:,0]>np.median(p[:,0])
    edit.pin = True
    pinned = edit.grid.pins(edit.mask)
    assert pinned.any() and not pinned[seed]
    pts = edit.grid.brush(p,seed,'INFLATE',edit.grid.radius,.65,edit.mask,edit.pin)
    edit.apply(ctx,pts)
    assert edit.changed()[seed] and not edit.changed()[~edit.mask|pinned].any()
    edit.estimate()


ctx.scene.nms_main.new_file()
s = ctx.scene.bbe_shape
s.dimension = 'D3'
s.shell = 'SPHERE'
s.fit = s.fill_gaps = True
s.width = s.depth = s.height = 16.
root = shapes.build(ctx,new=True)
root.location = (2.5,4.,-2.)
root.rotation_euler = (.35,.25,.45)
parts = shapes.shape_parts(root)
count = len(parts)
initial = poses(parts)
edit = start([root])
assert edit.auto and len(edit.parts)==count
compare(edit.parts,initial)
stroke(edit)
edit.cancel(ctx)
compare(parts,initial)
assert all(obj.parent==root and shapes.INDEX in obj for obj in parts)
check_export(count)
print('PASS bind, paint, pin, sculpt, cancel restores source sphere',flush=True)

edit = start([parts[0]])
stroke(edit)
estimate = edit.count
assert count<estimate<=detail.limit({},count)
whole = poses(parts)
rig = edit.commit(ctx)
assert len(rig.children)==estimate
assert len(grid.originals(rig))==count
check_export(estimate)
split = poses(rig.children)
reopened = grid.Session(ctx,rig=rig)
assert reopened.auto and reopened.pin
compare(reopened.parts,whole)
assert all(o.hide_get() for o in rig.children if detail.EXTRA in o)
reopened.cancel(ctx)
compare(rig.children,split)
assert all(not o.hide_get() for o in rig.children)
print('PASS commit, estimated and exported detail count',count,estimate,flush=True)

def roundtrip(rig,tag):
    name = rig.name
    path = str(QA/'tmp'/('surface-grid-'+tag+'.blend'))
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    return ctx.scene.objects[name]


rig = roundtrip(rig,'adaptive')
compare(rig.children,split)
edit = grid.Session(ctx,rig=rig)
assert edit.pin and edit.auto and not edit.mask.all()
edit.auto = False
edit.estimate()
assert edit.count==count
rig = edit.commit(ctx)
assert not detail.enabled(rig) and len(rig.children)==count
compare(rig.children,whole)
check_export(count)
rig = roundtrip(rig,'fixed')
edit = grid.Session(ctx,rig=rig)
assert not edit.auto and edit.count==count
edit.cancel(ctx)
released = list(rig.children)
grid.release(ctx,rig)
assert all(not o.parent and grid.SLOT not in o and detail.EXTRA not in o for o in released)
compare(released,whole)
check_export(count)
print('PASS adaptive save/reload, fixed mode, save/reload, release and export',flush=True)

ctx.scene.nms_main.new_file()
parts = [builder.add_part('STORAGEPANEL',high_res=False).object for i in range(9)]
for o in parts:
    o.rotation_euler = (0.,0.,0.)
ctx.view_layer.update()
for i,o in enumerate(parts):
    o.location = (o.dimensions.x*(i%3),4.,o.dimensions.z*(i//3))
ctx.view_layer.update()
group = Group.group_objects(parts)
ctx.view_layer.update()
edit = start([group])
assert len(edit.parts)==9 and group.hide_get()
original = np.array(sorted(tuple(m.translation) for m in edit.rest))
edit.cancel(ctx)
assert not group.hide_get()
check_export(9)
edit = start([group])
rig = edit.commit(ctx)
assert len(rig.children)==9
actual = np.array(sorted(tuple(o.matrix_world.translation) for o in rig.children))
np.testing.assert_allclose(original,actual,atol=.0001)
check_export(9)
print('PASS grouped part cancel, bind, commit, export',flush=True)