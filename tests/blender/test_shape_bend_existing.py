"""Existing native panels can bend, refine locally, reopen, and release on export."""
from pathlib import Path
import sys

import bpy
from mathutils import Vector, Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, addon, module

ctx = bpy.context
bend = module('shape_bend')
geom = module('shape_bend_geometry')
refine = module('shape_bend_refine')
Group = module('group').Group
builder = module('builder_v2')


def records():
    ctx.view_layer.update()
    return sorted(addon.BUILDER.serialise(for_save=True)['Objects'],
                  key=lambda r: tuple(round(p, 3) for p in r['Position']))


def check_equal(left, right):
    assert len(left)==len(right)
    for a,b in zip(left,right):
        for key in a:
            if key in ('Position','Up','At'):
                v, w = Vector(a[key]), Vector(b[key])
                if key == 'At':
                    # Merged group records also carry scale in At; game orientation uses its direction.
                    v.normalize()
                    w.normalize()
                assert (v-w).length < .0003, (key,a,b)
            else:
                assert a[key]==b[key], (key,a,b)


def run(grouped):
    ctx.scene.nms_main.new_file()
    objects = [builder.add_part('STORAGEPANEL',high_res=False).object for _ in range(6)]
    # Slight overlap at each seam as on the hand-built tail.
    for i,obj in enumerate(objects):
        obj.rotation_euler = (0,0,0)
        obj.scale = (.7,)*3
    ctx.view_layer.update()
    for i,obj in enumerate(objects):
        obj.location = (2 + i*obj.dimensions.x*.94, 4, 7)
    ctx.view_layer.update()
    original = records()
    displayed = [objects[0].matrix_world @ Vector(corner) for corner in objects[0].bound_box]
    side = min(v.y for v in displayed)
    origin,normal=geom.points_plane([(2,side,7), (3,side,7),(2,side,8)])
    selected = [Group.group_objects(objects)] if grouped else objects
    ctx.view_layer.update()
    names = set(o.name for o in ctx.scene.objects)
    preview = bend.prepare(ctx,selected,origin,normal,Vector((1,0,0)))
    assert names == set(o.name for o in ctx.scene.objects)
    check_equal(original,records())
    rig=bend.commit(ctx,preview)
    check_equal(original,records())
    assert len(bend.members(rig))==6
    assert len(bend.surface(rig)['seams'])>=5
    grid=bend.grid(rig)
    start=[Vector(p) for p in grid[:2]]
    bend.set_pin(rig,'START')
    length=(Vector(grid[-2])-Vector(grid[0])).length
    for i in range(2,len(grid)):
        t=(i//2)/(len(grid)//2-1)
        # Convex on the selected side; middle rows show a measurable swept bend.
        bend.set_point(ctx,rig,i,Vector(grid[i])+Vector((-.16*length*t*t, -.4*length*t*t, 0)))
    assert max((Vector(a)-b).length for a,b in zip(bend.grid(rig),start))<.0001
    bent = records()
    assert len(bent)==len(original)
    assert any((Vector(a['At'])-Vector(b['At'])).length>.02 or
               (Vector(a['Up'])-Vector(b['Up'])).length>.02 for a,b in zip(original,bent))
    plan = refine.preview(ctx,rig,2)
    assert (plan.before_count,plan.after_count)==(6,9) and plan.segments
    check_equal(bent,records())
    refine.apply(ctx,rig,plan)
    assert len(bend.members(rig))==9
    refined=records()
    assert len(refined)==9
    name=rig.name
    path=str(QA/'tmp'/('bend-sheet-group.blend' if grouped else 'bend-sheet-loose.blend'))
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    rig=bpy.data.objects[name]
    check_equal(refined,records())
    released=bend.release(ctx,rig)
    assert len(released)==9
    check_equal(refined,records())
    print('PASS Group' if grouped else 'PASS Loose', '-> surface -> bend -> refinement -> reopen -> release', flush=True)

for grouped in (False,True):
    run(grouped)
