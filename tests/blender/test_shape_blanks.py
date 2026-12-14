"""Blank solid assembly, retained input geometry, rollback and first native fill."""
import sys
from pathlib import Path
from unittest import mock
import bpy
import numpy as np
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,QA,addon
ctx=bpy.context
ctx.scene.nms_main.new_file()
shapes=module('shapes')
surface=module('shape_surface')
health=module('shape_surface_health')
bl=module('shape_blanks')


def exported():
    ctx.view_layer.update()
    return addon.BUILDER.serialise(for_save=True)['Objects']


def reopen(obj,name):
    original=obj.name
    path=str(QA/'tmp'/(name+'.blend'))
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    return ctx.scene.objects[original]


for kind,label in bl.KINDS:
    assert bpy.ops.bbe.add_blank(kind=kind)=={'FINISHED'}
    assert bl.active(ctx)[bl.BLANK]==kind
    topology=health.topology(ctx.active_object.data)
    assert not topology['boundary'] and not topology['invalid']
assert not exported()
print('PASS all 15 solids cost zero native parts')

# The merge shortcut must respect hidden/locked objects, unrelated meshes
# and the active blank, even with no prior multi-selection.
ctx.scene.nms_main.new_file()
hidden=bl.create(ctx,'SPHERE')
hidden.hide_set(True)
locked=bl.create(ctx,'CYLINDER')
locked.hide_select=True
other=bl.create(ctx,'BOX')
del other[bl.BLANK]
a=bl.create(ctx,'SPHERE')
b=bl.create(ctx,'CYLINDER')
b.location.z=3.
c=bl.create(ctx,'BOX')
c.location.x=2.
ctx.view_layer.update()
assert set(bl.visible(ctx))=={a,b,c}
assert bpy.ops.bbe.select_blanks()=={'FINISHED'}
assert ctx.active_object==c and set(ctx.selected_objects)=={a,b,c}
bl._focus(ctx,[c])
assert bpy.ops.bbe.merge_blanks(all_visible=True)=={'FINISHED'}
assert len(ctx.active_object[bl.SOURCES])==3
assert all(obj.name in ctx.scene.objects for obj in (hidden,locked,other))
restored=bl.unmerge(ctx)
bl._focus(ctx,restored[:2])
assert bpy.ops.bbe.merge_blanks()=={'FINISHED'}
assert len(ctx.active_object[bl.SOURCES])==2 and restored[2].name in ctx.scene.objects
print('PASS visible blanks only, active blank preserved and selected subset after merge all')
ctx.scene.nms_main.new_file()
ctx.scene.cursor.location=(23.5,16.,-1.)
body=bl.create(ctx,'CYLINDER',5,5,7)
head=bl.create(ctx,'SPHERE',5,5,5)
head.location.z+=4.
# Keep a hand-sculpted bump above the head.
for vertex in head.data.vertices:
    vertex.co.z+=max(0.,vertex.co.z-2.)**2
head.data.update()
objs=[body,head]
for sign in (-1,1):
    for x,z,r in [(2.9,.5,sign*.45),(1.2,-4.5,0)]:
        obj=bl.create(ctx,'CYLINDER',1.5,1.5,4.)
        obj.location.x+=x*sign
        obj.location.z+=z
        obj.rotation_euler.y=-r
        obj.scale.x=sign*1.1
        objs.append(obj)
ctx.view_layer.update()
bl._focus(ctx,objs)
before=[np.array(o.matrix_world) for o in objs]
assert bpy.ops.bbe.merge_blanks()=={'FINISHED'}
merged=bl.active(ctx)
assert merged and merged[bl.BLANK]=='MERGED'
assert health.topology(merged.data)==dict(boundary=0,invalid=0,components=1,euler=2)
np.testing.assert_allclose(merged.dimensions.z,13.25,atol=.001)
assert not exported()
merged=reopen(merged,'blanks')
assert len(merged[bl.SOURCES])==6
objs=bl.unmerge(ctx)
for obj,pose in zip(objs,before):
    np.testing.assert_allclose(obj.matrix_world,pose,atol=1.e-4)
assert not exported()
print('PASS translated mirrored humanoid, closed union, reopen, restore inputs')
merged=bl.merge(ctx)
merged.scale=(1.3,.8,1.1)
merged.rotation_euler.y=.55
merged.location.y-=5.
merged.bbe_shape.sculpt_count=180
ctx.view_layer.update()
bounds=np.array([merged.matrix_world@v.co for v in merged.data.vertices])
merged.bbe_shape.part_id='BBE_UNKNOWN_PART_01234'
objects=set(ctx.scene.objects)
try:bl.populate(ctx)
except ValueError:pass
else:raise AssertionError('Invalid part should fail safely')
assert set(ctx.scene.objects)==objects and bl.active(ctx)==merged and not exported()
assert bpy.ops.bbe.apply_shape_pick(owner=merged.name,part='STORAGEPANEL')=={'FINISHED'}
assert not exported()
assert bpy.ops.bbe.populate_blank()=={'FINISHED'}
root=shapes.selected_root(ctx)
count=root['bbe_shape_count']
assert count>30 and len(exported())==count
assert all(obj['ObjectID']=='STORAGEPANEL' for obj in shapes.shape_parts(root))
control=surface.control(root)
after=np.array([control.matrix_world@v.co for v in control.data.vertices])
np.testing.assert_allclose(bounds,after,atol=.0001)
root=reopen(root,'populated')
surface.begin(ctx,root)
patch=surface.Patch(root)
i=np.argmax(patch.points[:,2])
patch.brush('GRAB',i,patch.points[i],2.,.5,np.array([0.,0.,.3]))
patch.commit()
surface.cancel(root)
assert len(exported())==count
print('PASS rollback, native part choice, first fill, retained sculpt, reload, export',count)

# Both entry points should work on the same model, including the retained
# hidden sculpt surface after saving, reloading and cancelling a sculpt.
grid=module('shape_grid')
area=next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')
shapes.choose(ctx,[root])
with ctx.temp_override(area=area,region=region):
    session=grid.Session(ctx,*grid.targets(ctx))
    assert len(session.parts)==count
    session.cancel(ctx)
    assert surface.control(root) and len(exported())==count
    session=grid.Session(ctx,*grid.targets(ctx))
    seed=int(np.argmax(session.points[:,2]))
    session.apply(ctx,session.grid.brush(session.points,seed,'PULL',session.grid.radius,.5))
    session.estimate()
    assert session.changed().any()
    rig=session.commit(ctx)
    assert len(rig.children)==session.count and len(exported())==session.count
    assert not any(o.get(surface.CONTROL) for o in ctx.scene.objects)
print('PASS populated sculpt to Surface Grid, cancel and edit, export',session.count)


# Recreate a pre-cleanup file, including a broad hand-sculpted bend. Repair
# should follow the edited surface while leaving the three archived blanks alone.
ctx.scene.nms_main.new_file()
ctx.scene.cursor.location = (16, -25, 1)
body=bl.create(ctx,'CYLINDER')
top=bl.create(ctx,'SPHERE')
bottom=bl.create(ctx,'SPHERE')
top.location.z+=3
bottom.location.z-=3
ctx.view_layer.update()
bl._focus(ctx,[top,body,bottom])
with mock.patch.object(bl,'_smooth_surface',side_effect=lambda context,raw,expected:raw.copy()):
    old=bl.merge(ctx)
points=surface.positions(old.data)
points[:,0]+=.6*np.exp(-points[:,2]**2)
surface.put(old.data,points)
old=reopen(old,'old-merge')
before=np.array(old.matrix_world)
assert bpy.ops.bbe.blank_smooth_seams()=={'FINISHED'}
assert health.valid_geometry(old.data) and health.topology(old.data)['components']==1
rebuilt=surface.positions(old.data)
assert rebuilt[np.abs(rebuilt[:,2])<.15,0].max()>3.52
np.testing.assert_allclose(old.matrix_world,before,atol=1.e-5)
assert not exported()
assert len(bl.unmerge(ctx))==3
print('PASS Smooth seams on a saved pre-fix union preserves the bend and all inputs')

# Force a failed cleanup to check that the repair is transactional.
with mock.patch.object(bl,'_fit_surface',return_value=False):
    before=set(bpy.data.meshes),set(bpy.data.objects),set(ctx.selected_objects)
    assert bpy.ops.bbe.merge_blanks()=={'CANCELLED'}
    assert (set(bpy.data.meshes),set(bpy.data.objects),set(ctx.selected_objects))==before
print('PASS failed cleanup leaves the inputs selected with no leaked scratch meshes')
