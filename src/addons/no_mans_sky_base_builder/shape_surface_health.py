"""Validate sculpt geometry and redistribute closed surfaces transactionally."""
import bmesh
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def triangles(mesh):
    mesh.calc_loop_triangles()
    return np.array([t.vertices[:] for t in mesh.loop_triangles], dtype=int)


def topology(mesh):
    bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        boundary=sum(e.is_boundary for e in bm.edges)
        invalid=sum(not e.is_manifold and not e.is_boundary for e in bm.edges)
        remaining=set(bm.verts); components=0
        while remaining:
            components+=1; stack=[remaining.pop()]
            while stack:
                for edge in stack.pop().link_edges:
                    for vertex in edge.verts:
                        if vertex in remaining:remaining.remove(vertex);stack.append(vertex)
        return dict(boundary=boundary,invalid=invalid,components=components,
                    euler=len(bm.verts)-len(bm.edges)+len(bm.faces))
    finally:bm.free()


def intersections(points, faces):
    tree=BVHTree.FromPolygons(points,faces,all_triangles=True)
    # Shared edges/vertices are expected contacts in a connected surface.
    return [(a,b) for a,b in tree.overlap(tree) if a<b and not np.any(faces[a,:,None]==faces[b])]


def valid_geometry(mesh):
    faces=triangles(mesh)
    points=np.array([v.co[:] for v in mesh.vertices])
    if not len(faces) or not np.isfinite(points).all():return False
    area=np.linalg.norm(np.cross(points[faces[:,1]]-points[faces[:,0]],
                                 points[faces[:,2]]-points[faces[:,0]]),axis=1)
    if np.min(area)<1e-12:return False
    return not intersections(points,faces)


def maintained_copy(context, obj, span, max_vertices, expected):
    """Work on a disposable copy; a failure cannot leave half-edited topology."""
    work=bpy.data.objects.new('Sculpt mesh maintenance',obj.data.copy())
    context.scene.collection.objects.link(work)
    selected=list(context.selected_objects);active=context.view_layer.objects.active
    result=None
    try:
        for item in selected:item.select_set(False)
        work.select_set(True);context.view_layer.objects.active=work
        # Triangles cannot become non-planar, self-crossing quads on a later
        # stroke. Check the deformed surface before attempting any repair.
        bm=bmesh.new();bm.from_mesh(work.data)
        bmesh.ops.triangulate(bm,faces=list(bm.faces))
        bm.to_mesh(work.data);bm.free();work.data.update()
        if not valid_geometry(work.data):
            raise ValueError('Stroke would fold the surface through itself; it was undone. Use a smaller move or Smooth.')
        if expected['boundary']==0:
            area=sum(face.area for face in work.data.polygons)
            voxel=max(span/60, (area/(max_vertices*.65))**.5)
            with context.temp_override(object=work,active_object=work,selected_objects=[work],selected_editable_objects=[work]):
                work.data.remesh_voxel_size=voxel
                # Volume projection can push neighbouring voxel vertices back
                # through one another near a tight crease. Keep the SDF shell.
                work.data.use_remesh_preserve_volume=False
                if 'FINISHED' not in bpy.ops.object.voxel_remesh():
                    raise ValueError('Could not redistribute the surface. The stroke was undone.')
        else:
            # Voxel remeshing would cap deliberately open shells. Retain their
            # rims and add samples only where their triangles have stretched.
            bm=bmesh.new();bm.from_mesh(work.data)
            try:
                for _ in range(3):
                    long=[edge for edge in bm.edges if edge.calc_length()>span/28]
                    if not long:break
                    if len(bm.verts)+len(long)*3>max_vertices:
                        raise ValueError('This open surface reached its detail limit. The stroke was undone.')
                    bmesh.ops.subdivide_edges(bm,edges=long,cuts=1,use_grid_fill=True)
                bm.to_mesh(work.data)
            finally:bm.free()
        bm=bmesh.new();bm.from_mesh(work.data)
        if expected['boundary']==0:
            bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=span*1e-6)
            bmesh.ops.dissolve_degenerate(bm,edges=list(bm.edges),dist=span*1e-6)
        bmesh.ops.triangulate(bm,faces=list(bm.faces))
        bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
        bm.to_mesh(work.data);bm.free();work.data.update()
        actual=topology(work.data)
        if (len(work.data.vertices)>max_vertices or actual['invalid'] or
                actual['components']!=expected['components'] or actual['euler']!=expected['euler'] or
                (expected['boundary']==0 and actual['boundary']!=0) or
                (expected['boundary']>0 and actual['boundary']==0) or not valid_geometry(work.data)):
            raise ValueError('That stroke would damage or merge the surface. It was undone; use a smaller move.')
        for face in work.data.polygons:face.use_smooth=True
        result=work.data
        return result
    finally:
        data=work.data
        bpy.data.objects.remove(work,do_unlink=True)
        if data!=result and data.users==0:bpy.data.meshes.remove(data)
        for item in selected:
            if item.name in context.view_layer.objects and not item.hide_get():item.select_set(True)
        context.view_layer.objects.active=active
