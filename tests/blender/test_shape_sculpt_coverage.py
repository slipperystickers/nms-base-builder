"""Sculpt regression: ray-test actual native meshes across a stretched patch."""
import sys
import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes=module('shapes'); sculpt=module('shape_sculpt'); fill=module('shape_sculpt_fill')
context=bpy.context
area=next(a for a in context.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')


def mesh_tree(root):
    vertices=[]; faces=[]
    for piece in shapes.shape_parts(root):
        for obj,relative in shapes.part_geometry(piece):
            if obj.type!='MESH': continue
            matrix=piece.matrix_basis @ relative
            offset=len(vertices)
            vertices.extend(matrix @ v.co for v in obj.data.vertices)
            faces.extend(tuple(offset+i for i in p.vertices) for p in obj.data.polygons)
    return BVHTree.FromPolygons(vertices,faces)


def hits(tree,points,normals,reach):
    return np.array([tree.ray_cast(Vector(p+n*reach),Vector(-n),2*reach)[0] is not None
                     for p,n in zip(points,normals)])


results=[]
with context.temp_override(area=area,region=region):
    for toggle in (False,True):
        s=context.scene.bbe_shape
        s.shell='SPHERE'; s.detail=3; s.fill_gaps=toggle
        root=shapes.build(context,new=True)
        patch=sculpt.Patch(root)
        seed=int(np.argmax(patch.points[:,0]+patch.points[:,2]*.3))
        initial=len(patch.pieces)
        original_tree=mesh_tree(root)
        patch.brush('GRAB',seed,patch.points[seed],3.,.7,drag=np.array([2.4,0.,1.]))
        face_offsets=patch.to_piece @ np.linalg.inv(patch.surface.correction)
        before=patch.tiles @ face_offsets; after=patch.output @ face_offsets
        old,points,old_n,normals,*_=fill.samples(patch,before,after)
        # Real mesh rays, not the rectangle coverage predicate being tested.
        reach=min(patch.footprint)*np.median(patch.scales)*.3
        eligible=hits(original_tree,old,old_n,reach)
        missing=eligible & ~hits(mesh_tree(root),points,normals,reach)
        assert missing.sum()>20, 'Reproduction did not create a visible hole'
        points=points[missing]; normals=normals[missing]
        patch.commit()
        repaired=hits(mesh_tree(root),points,normals,reach)
        assert repaired.mean()>.95, (toggle,repaired.mean())
        assert len(shapes.shape_parts(root))>initial
        assert root.bbe_shape.fill_gaps==toggle
        for piece in shapes.shape_parts(root):
            assert piece['ObjectID']=='CUBEFLOOR'
            scale=np.linalg.norm(np.array(piece.matrix_basis)[:3,:3],axis=0)
            assert np.ptp(scale)<1e-5
        results.append(dict(fill_gaps=toggle,before=initial,after=len(shapes.shape_parts(root)),
                            exposed_samples=len(points),repaired_samples=int(repaired.sum())))
        # An over-budget release must leave metadata untouched and cancel cleanly.
        retry=sculpt.Patch(root)
        saved=root[sculpt.KEY]
        matrices=[p.matrix_basis.copy() for p in retry.pieces]
        retry.brush('GRAB',seed,retry.points[seed],3.,.7,drag=np.array([3.,0.,1.]))
        limit=sculpt.shape_layout.MAX_PARTS
        try:
            sculpt.shape_layout.MAX_PARTS=len(retry.pieces)
            try: retry.commit()
            except ValueError: retry.cancel()
            else: raise AssertionError('Expected part-budget rejection')
        finally: sculpt.shape_layout.MAX_PARTS=limit
        assert root[sculpt.KEY]==saved
        for piece,m in zip(retry.pieces,matrices):
            np.testing.assert_allclose(piece.matrix_basis,m,atol=3e-5)
        # A fresh build must keep count and transforms, including new filler slots.
        saved_matrices={p[shapes.INDEX]:np.array(p.matrix_basis) for p in shapes.shape_parts(root)}
        shapes.build(context,owner=root)
        assert len(saved_matrices)==len(shapes.shape_parts(root))
        for p in shapes.shape_parts(root):
            np.testing.assert_allclose(p.matrix_basis,saved_matrices[p[shapes.INDEX]],atol=3e-5)
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'sculpt-coverage.blend'))
    # Reproduce a saved sculpt made by the previous fixed-count implementation.
    root=shapes.build(context,new=True)
    legacy=sculpt.Patch(root)
    seed=int(np.argmax(legacy.points[:,0]+legacy.points[:,2]*.3))
    legacy.brush('GRAB',seed,legacy.points[seed],3.,.7,drag=np.array([2.4,0.,1.]))
    for i in legacy.changed:
        legacy.record(legacy.surface.slots[i],i,legacy.output[i])
        legacy.pieces[i][shapes.FRAME]=(legacy.output[i] @ legacy.to_frame[i]).ravel().tolist()
    sculpt.save(root,legacy.surface,legacy.records)
    data=json.loads(root[sculpt.KEY]); data.pop('fill'); root[sculpt.KEY]=json.dumps(data)
    repair=sculpt.Patch(root)
    assert repair.surface.needs_refill
    repair.brush('GRAB',seed,repair.points[seed],3.,.1,drag=np.array([.001,0.,0.]))
    repair.commit()
    assert len(shapes.shape_parts(root))>len(legacy.pieces)
    assert not sculpt.Patch(root).surface.needs_refill
    assert hits(mesh_tree(root),points,normals,reach).mean()>.95
report('sculpt_coverage',results)
print('PASS: actual mesh gap coverage with both toggle states, native rigid parts, budget rollback and rebuild',flush=True)
