"""Individual deletion remains an authored opening through shape editing."""
import sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, QA, report

shapes=module('shapes'); studio=module('shape_studio'); edits=module('shape_pieces')
deletion=module('cable_delete'); deform=module('shape_deform'); sculpt=module('shape_sculpt')
c=bpy.context
area=next(a for a in c.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')


def select(*objects):
    for p in c.selected_objects: p.select_set(False)
    for p in objects: p.select_set(True)
    c.view_layer.objects.active=objects[0] if objects else None


def surface(root):
    part=shapes.shape_parts(root)[0]
    planar='bbe_shape_planar_face' in root
    fp,correction=((root['bbe_shape_planar_size'],shapes.decode(root['bbe_shape_planar_face'])) if planar
                   else shapes.part_face(part,root.bbe_shape.face,with_depth=True))
    return deform.surface(root,root.bbe_shape,fp,correction,planar=planar)


def no_refill(root):
    sf=surface(root)
    holes=edits.records(root)
    assert all(p[shapes.INDEX] in sf.slots for p in shapes.shape_parts(root))
    if all(h['layout']!=edits.layout_key(sf) for h in holes):
        assert not edits.overlaps(edits.footprint_frames(sf,edits.reference_frames(sf)),holes).any()


def opening_is_clear(root):
    """Independent check against real part meshes, not the opening classifier."""
    vertices=[]; faces=[]
    for piece in shapes.shape_parts(root):
        for obj,relative in shapes.part_geometry(piece):
            if obj.type!='MESH':continue
            matrix=piece.matrix_basis @ relative
            offset=len(vertices)
            vertices.extend(matrix @ v.co for v in obj.data.vertices)
            faces.extend(tuple(offset+i for i in p.vertices) for p in obj.data.polygons)
    tree=BVHTree.FromPolygons(vertices,faces)
    hole=np.asarray(edits.records(root)[0]['frame'])
    dims=np.array(deform.dimensions(root.bbe_shape))
    point=hole[:3,3]*dims
    normal=hole[:3,2]*dims
    reach=np.linalg.norm(normal)*.5
    normal/=np.linalg.norm(normal)
    assert tree.ray_cast(Vector(point+normal*reach),Vector(-normal),reach*2)[0] is None


results=[]
with c.temp_override(area=area,region=region):
    for kind in ('BOX','SPHERE','RECTANGLE'):
        s=c.scene.bbe_shape
        shapes.set_preset(s,kind)
        root=shapes.build(c,new=True)
        parts=shapes.shape_parts(root); count=len(parts)
        part=parts[len(parts)//2]; slot=part[shapes.INDEX]
        select(part)
        shapes.select_clicked_shape()
        assert c.selected_objects==[part]
        assert studio.valid_root(c)==root
        assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT')=={'FINISHED'}
        assert len(shapes.shape_parts(root))==count-1, (kind,count,len(shapes.shape_parts(root)),[(p.name,len(p.users_scene),len(p.users_collection)) for p in shapes.shape_parts(root) if p[shapes.INDEX]==slot])
        assert studio.valid_root(c)==root
        shapes.select_clicked_shape()
        assert c.selected_objects==[root], 'Deleting one piece must not silently select all others'
        shapes.build(c,owner=root)
        assert len(shapes.shape_parts(root))==count-1
        assert slot not in {p[shapes.INDEX] for p in shapes.shape_parts(root)}
        # Width, density and Fill gaps all rebuild the live shape normally.
        gesture=studio.Gesture(root,'width');gesture.preview(16);gesture.commit()
        no_refill(root)
        for toggle in (False,True):
            root.bbe_shape.fill_gaps=toggle
            gesture=studio.Gesture(root,'size');gesture.preview(.65 if toggle else .8);gesture.commit()
            no_refill(root)
        root.bbe_shape.detail+=1
        shapes.build(c,owner=root,reflow=True)
        no_refill(root)
        opening_is_clear(root)
        select(shapes.shape_parts(root)[0])
        assert bpy.ops.bbe.shape_action(action='WHOLE')=={'FINISHED'}
        assert root in c.selected_objects
        assert set(shapes.shape_parts(root))<=set(c.selected_objects)
        results.append(dict(kind=kind,initial=count,edited=len(shapes.shape_parts(root))))
    # Delete from an already sculpted shell, then sculpt across the opening.
    shapes.set_preset(c.scene.bbe_shape,'SPHERE')
    root=shapes.build(c,new=True)
    patch=sculpt.Patch(root);i=len(patch.tiles)//2
    patch.brush('GRAB',i,patch.points[i],4.,.5,drag=np.array([0.,.5,.8]));patch.commit()
    part=shapes.shape_parts(root)[i];slot=part[shapes.INDEX]
    select(part);bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT')
    # Removed slots do not consume the capacity needed by replacement fill.
    capacity=sculpt.shape_layout.MAX_PARTS
    current=sculpt.Patch(root)
    extra=max([capacity,*current.surface.slots])+1
    current.record(extra,0,current.tiles[0])
    previous=root[sculpt.KEY]
    sculpt.save(root,current.surface,current.records)
    try:
        sculpt.shape_layout.MAX_PARTS=len(current.pieces)+1
        assert len(surface(root).slots)==len(current.pieces)+1
    finally:
        sculpt.shape_layout.MAX_PARTS=capacity
        root[sculpt.KEY]=previous
    patch=sculpt.Patch(root)
    i=min(i,len(patch.tiles)-1)
    patch.brush('GRAB',i,patch.points[i],4.,.5,drag=np.array([.2,.6,.3]));patch.commit()
    assert slot not in {p[shapes.INDEX] for p in shapes.shape_parts(root)}
    poses={p[shapes.INDEX]:np.array(p.matrix_basis) for p in shapes.shape_parts(root)}
    name=root.name
    bpy.ops.wm.save_as_mainfile(filepath=str(QA/'tmp'/'piece-openings.blend'))

bpy.ops.wm.open_mainfile(filepath=str(QA/'tmp'/'piece-openings.blend'))
root=bpy.data.objects[name]
with c.temp_override(area=next(a for a in c.screen.areas if a.type=='VIEW_3D')):
    shapes.build(c,owner=root)
    assert len(shapes.shape_parts(root))==len(poses)
    for p in shapes.shape_parts(root): np.testing.assert_allclose(p.matrix_basis,poses[p[shapes.INDEX]],atol=3e-5)
    assert bpy.ops.bbe.shape_action(action='RESTORE_PIECES')=={'FINISHED'}
    assert edits.KEY not in root
    assert slot in {p[shapes.INDEX] for p in shapes.shape_parts(root)}
    # Selecting every piece without the controller leaves an editable empty shape.
    count=len(shapes.shape_parts(root))
    select(*shapes.shape_parts(root))
    assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT')=={'FINISHED'}
    assert not shapes.shape_parts(root)
    assert studio.valid_root(c)==root
    shapes.build(c,owner=root)
    assert not shapes.shape_parts(root)
    assert bpy.ops.bbe.shape_action(action='RESTORE_PIECES')=={'FINISHED'}
    assert len(shapes.shape_parts(root))==count
    # A whole-shape delete still removes its controller and generated pieces.
    names={root.name,*[p.name for p in shapes.shape_parts(root)]}
    select(root)
    assert bpy.ops.bbe.delete_with_cables('EXEC_DEFAULT',use_global=True)=={'FINISHED'}
    assert not (names & set(bpy.data.objects.keys()))
report('shape_piece_deletion',results)
print('PASS: individual selection, Delete, editable openings, refill, resizing, sculpt, reopen and whole-shape deletion',flush=True)
