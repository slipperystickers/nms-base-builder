"""Preview selection and native mesh coverage after changing Piece scale."""
import sys,json
from pathlib import Path
import bpy,numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
bpy.context.preferences.use_preferences_save=False
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module,QA,report
shapes=module('shapes');surface=module('shape_surface');studio=module('shape_studio')
edits=module('shape_pieces');deform=module('shape_deform')
ctx=bpy.context
area=next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')

def select(obj):
    for o in ctx.selected_objects:o.select_set(False)
    obj.select_set(True);ctx.view_layer.objects.active=obj

def tree(root):
    verts=[];faces=[]
    for piece in shapes.shape_parts(root):
        for obj,relative in shapes.part_geometry(piece):
            if obj.type!='MESH':continue
            matrix=piece.matrix_basis@relative;offset=len(verts)
            verts.extend(matrix@v.co for v in obj.data.vertices)
            faces.extend(tuple(offset+i for i in p.vertices) for p in obj.data.polygons)
    return BVHTree.FromPolygons(verts,faces)

def coverage(root,points,normals):
    mesh=tree(root)
    # Short local rays cannot accidentally count the opposite side of the shell.
    return np.array([mesh.ray_cast(Vector(p+n*.3),Vector(-n),.6)[0] is not None for p,n in zip(points,normals)])

def resize(root,size):
    g=studio.Gesture(root,'size');g.preview(size);g.commit()

def poses(root):
    return {p[shapes.INDEX]:np.array(p.matrix_basis) for p in shapes.shape_parts(root)}

def unchanged(root,before):
    after=poses(root);assert after.keys()==before.keys()
    for k in before:np.testing.assert_allclose(after[k],before[k],atol=5e-5)

results=[]
with ctx.temp_override(area=area,region=region):
    shapes.set_preset(ctx.scene.bbe_shape,'SPHERE')
    root=shapes.build(ctx,new=True);surface.begin(ctx,root)
    obj=surface.control(root);root.bbe_shape.sculpt_count=180
    patch=surface.Patch(root);i=int(np.argmax(patch.points[:,0]))
    patch.brush('GRAB',i,patch.points[i],4.,1.,np.array([2.,0.,0.]));patch.commit()
    points=surface.positions(obj.data)[::7]
    normals=np.array([tuple(v.normal) for v in obj.data.vertices])[::7]
    # Reproduction: the visible sculpt mesh, not the empty root, was selected.
    select(obj)
    count=surface.preview(ctx,root)
    assert studio.valid_root(ctx)==root and ctx.active_object==root
    assert studio.BBE_GGT_shape_studio.poll(ctx)
    holder=next(o for o in root.children if o.get(surface.PREVIEW))
    clone=holder.children[0];assert not clone.hide_select
    select(clone);assert studio.valid_root(ctx)==root
    assert bpy.ops.bbe.sculpt_surface(action='RESUME')=={'FINISHED'}
    assert studio.valid_root(ctx)==root and not obj.hide_get()
    select(obj);surface.preview(ctx,root)
    assert bpy.ops.bbe.sculpt_surface(action='APPLY')=={'FINISHED'}
    before=coverage(root,points,normals)
    root.bbe_shape.fill_gaps=False;resize(root,.5)
    sparse=coverage(root,points,normals)
    assert len(shapes.shape_parts(root))==count
    assert sparse.mean()<before.mean()*.65,(sparse.mean(),before.mean())
    assert bpy.ops.bbe.shape_option(field='fill_gaps',step=1)=={'FINISHED'}
    filled=coverage(root,points,normals);fine=len(shapes.shape_parts(root))
    print('COVERAGE',before.mean(),sparse.mean(),filled.mean(),count,fine,flush=True)
    assert fine>count*2
    assert filled.mean()>.92 and filled.mean()>sparse.mean()+.4
    assert np.mean(filled[before & ~sparse])>.92
    mesh_before=surface.positions(obj.data)
    saved=poses(root);shapes.build(ctx,owner=root);unchanged(root,saved)
    # Oversized requests must reject before touching the saved layout or pieces.
    metadata=root[surface.KEY]
    try:resize(root,.02)
    except ValueError:pass
    else:raise AssertionError('Missing fill budget limit')
    assert root[surface.KEY]==metadata and abs(root.bbe_shape.size-.5)<1e-6
    unchanged(root,saved)
    # Density is anchored, not multiplied by approximate remesher results.
    resize(root,1.);coarse=len(shapes.shape_parts(root))
    assert coarse<fine*.5
    resize(root,.5);assert len(shapes.shape_parts(root))==fine
    np.testing.assert_array_equal(surface.positions(obj.data),mesh_before)
    # A deliberately removed piece remains an opening during a fresh retile.
    select(shapes.shape_parts(root)[len(shapes.shape_parts(root))//2])
    assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT')=={'FINISHED'}
    resize(root,.6)
    fp,correction=shapes.part_face(shapes.shape_parts(root)[0],root.bbe_shape.face,with_depth=True)
    sf=deform.surface(root,root.bbe_shape,fp,correction)
    assert not edits.overlaps(edits.footprint_frames(sf,edits.reference_frames(sf)),edits.records(root)).any()
    assert all(p.get('ObjectID')=='CUBEFLOOR' for p in shapes.shape_parts(root))
    results.append(dict(kind='SCULPT',before=count,filled=fine,coverage_before=float(before.mean()),sparse=float(sparse.mean()),filled_coverage=float(filled.mean())))
    name=root.name;expected=poses(root)
    path=str(QA/'tmp'/'preview-fill.blend');bpy.ops.wm.save_as_mainfile(filepath=path)
    for kind in ('SPHERE','BOX','RECTANGLE'):
        shapes.set_preset(ctx.scene.bbe_shape,kind)
        ctx.scene.bbe_shape.fill_gaps=True
        root=shapes.build(ctx,new=True);initial=len(shapes.shape_parts(root))
        if kind=='RECTANGLE':
            a=np.linspace(-root.bbe_shape.width*.48,root.bbe_shape.width*.48,37)
            b=np.linspace(-root.bbe_shape.depth*.48,root.bbe_shape.depth*.48,37)
            samples=np.array([(x,y,0.) for x in a for y in b])
            directions=np.tile((0.,0.,1.),(len(samples),1))
        else:
            mesh=surface.primitive(root.bbe_shape)
            samples=surface.positions(mesh)[::5]
            directions=np.array([tuple(v.normal) for v in mesh.vertices])[::5]
            bpy.data.meshes.remove(mesh)
        resize(root,.5);small=len(shapes.shape_parts(root))
        assert small>initial*2,(kind,initial,small)
        regular_before=coverage(root,samples,directions)
        root.bbe_shape.fill_gaps=False;resize(root,.3)
        assert len(shapes.shape_parts(root))==small
        regular_sparse=coverage(root,samples,directions)
        assert bpy.ops.bbe.shape_option(field='fill_gaps',step=1)=={'FINISHED'}
        assert len(shapes.shape_parts(root))>small
        regular_filled=coverage(root,samples,directions)
        print('REGULAR',kind,regular_before.mean(),regular_sparse.mean(),regular_filled.mean(),flush=True)
        assert regular_filled.mean()>.92 and regular_filled.mean()>regular_sparse.mean()+.25
        results.append(dict(kind=kind,before=initial,half_scale=small,refilled=len(shapes.shape_parts(root)),
                            sparse=float(regular_sparse.mean()),filled_coverage=float(regular_filled.mean())))
bpy.ops.wm.open_mainfile(filepath=path)
root=bpy.data.objects[name];unchanged(root,expected)
report('shape_preview_fill',dict(cases=results,selection=True,preview_pickable=True,openings=True,budget_rollback=True,reopen=True))
