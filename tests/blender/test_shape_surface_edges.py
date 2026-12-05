"""Regression checks for openings, older sculpt files and all supported shells."""
import sys,json
from pathlib import Path
import bpy,bmesh,numpy as np
bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,report,QA
shapes=module('shapes');surface=module('shape_surface');pieces=module('shape_pieces')
legacy=module('shape_sculpt');layout=module('shape_layout')
context=bpy.context
area=next(a for a in context.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')
tested={}
with context.temp_override(area=area,region=region):
    for kind,_ in layout.SHELLS:
        s=context.scene.bbe_shape;s.shell=kind;s.detail=1
        root=shapes.build(context,new=True)
        surface.begin(context,root);root.bbe_shape.sculpt_count=128
        obj=surface.control(root)
        assert len(obj.data.vertices)<surface.MAX_VERTS,kind
        n=surface.preview(context,root)
        assert 4<=n<=4096,(kind,n)
        tested[kind]=n
        surface.cancel(root)
        assert surface.control(root) is None
        assert all(not p.hide_get() for p in shapes.shape_parts(root))
        surface.erase(list(root.children_recursive)+[root])
    # Intentional opening survives layout replacement and subsequent rebuild.
    context.scene.bbe_shape.shell='SPHERE'
    root=shapes.build(context,new=True)
    removed=shapes.shape_parts(root)[len(shapes.shape_parts(root))//2]
    plans=pieces.prepare_delete({removed})
    surface.erase([removed]);pieces.finish_delete(context,plans)
    shapes.choose(context,[root])
    surface.begin(context,root);root.bbe_shape.sculpt_count=200
    n=surface.preview(context,root)
    proposed=json.loads(root['bbe_sculpt_pending'])
    assert n<len(proposed['frames']),(n,len(proposed['frames']))
    surface.apply(context,root)
    shapes.build(context,owner=root)
    assert len(shapes.shape_parts(root))==n
    # Deleting one of the NEW pieces retains a stable opening too.
    removed=shapes.shape_parts(root)[0]
    plans=pieces.prepare_delete({removed})
    surface.erase([removed]);pieces.finish_delete(context,plans)
    shapes.build(context,owner=root)
    assert len(shapes.shape_parts(root))==n-1
    # Save/reopen with an unapplied preview, then cancel restores originals.
    surface.begin(context,root);surface.preview(context,root)
    name=root.name;path=str(QA/'tmp'/'surface-pending.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    root=bpy.data.objects[name]
    surface.cancel(root)
    assert len(shapes.shape_parts(root))==n-1
    assert all(not p.hide_get() for p in shapes.shape_parts(root))
    surface.erase(list(root.children_recursive)+[root])
    # An old tile-offset sculpt migrates without modifying the native build.
    root=shapes.build(context,new=True)
    patch=legacy.Patch(root);i=len(patch.tiles)//2
    patch.brush('GRAB',i,patch.points[i],4.,.5,np.array([1.,0,0]))
    patch.commit()
    before={p.name:p.matrix_basis.copy() for p in shapes.shape_parts(root)}
    surface.begin(context,root)
    assert root.get(legacy.KEY)
    for p in shapes.shape_parts(root):assert p.matrix_basis==before[p.name]
    surface.preview(context,root);surface.apply(context,root)
    assert root.get(surface.KEY) and not root.get(legacy.KEY)
    surface.erase(list(root.children_recursive)+[root])
    # Excluded box face stays an open boundary.
    context.scene.bbe_shape.shell='BOX'
    root=shapes.build(context,new=True)
    root['bbe_shape_excluded']='Top';shapes.build(context,owner=root)
    surface.begin(context,root)
    bm=bmesh.new();bm.from_mesh(surface.control(root).data)
    assert any(e.is_boundary for e in bm.edges);bm.free()
    surface.preview(context,root);surface.apply(context,root)
    frames=json.loads(root[surface.KEY])['frames']
    bad=[m for m in frames if m[2][3]>5.9 and m[2][2]/np.linalg.norm(np.array(m)[:3,2])>.9]
    assert not bad,[(m[0][3],m[1][3],m[2][3]) for m in bad]
report('shape_surface_edges',dict(shells=tested,deleted_openings=True,pending_reopen=True,legacy_migration=True,excluded_faces=True))
