"""Check live freighter kits and snap-plane openings in isolated Blender."""
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).parent))
from test_support import module, report

builder = module("builder_v2")
snap = module("base_snapping")
proxies = module("freighter_proxies")
DIRECTIONS = {1: (1, 0, 0), 2: (-1, 0, 0), 4: (0, 0, 1), 8: (0, 0, -1)}
STATS = dict(simple=0, detailed=0, walks=0, platforms=0, corridors=0)


def coords(mesh):
    xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", xyz)
    assert np.isfinite(xyz).all()
    return xyz.reshape(-1, 3)


def bvh(mesh):
    return BVHTree.FromPolygons([v.co[:] for v in mesh.vertices], [f.vertices[:] for f in mesh.polygons])


def check_variant(source, variant):
    assert source != variant
    assert list(source.materials) == list(variant.materials)
    assert set(source.uv_layers.keys()).issubset(variant.uv_layers.keys())
    assert len(variant.polygons) and np.isfinite(coords(variant)).all()


def walk(source):
    for mask in (3, 12, 5, 10, 6, 9, 7, 11, 13, 14, 15):
        variant = proxies.catwalk(source, mask)
        check_variant(source, variant)
        tree, xyz = bvh(variant), coords(variant)
        for bit, axis in DIRECTIONS.items():
            end = 4 if mask & bit else 2
            assert abs((xyz @ axis).max() - end) < .025, (source.name, mask, axis)
            for d in (0, .36, 1.1, end - .4):
                origin = Vector(axis)*d + Vector((.001, 1.1, .004))
                hit = tree.ray_cast(origin, (0, -1, 0))[0]
                expected = .987 if end == 2 and d > 1.5 else 0
                assert hit is not None and abs(hit.y - expected) < .1, (source.name, mask, axis, d, hit)
        bpy.data.meshes.remove(variant)
        STATS["walks"] += 1


def platform(source):
    for mask in (0, 1, 2, 4, 8, 15):
        variant = proxies.platform(source, mask)
        check_variant(source, variant)
        tree = bvh(variant)
        for bit, axis in DIRECTIONS.items():
            origin = Vector(axis)*3.55 + Vector((.002, 1.1, .003))
            hit = tree.ray_cast(origin, (0, -1, 0))[0]
            assert hit is not None and (hit.y < .3) == bool(mask & bit), (source.name, mask, axis, hit)
        bpy.data.meshes.remove(variant)
        STATS["platforms"] += 1


def corridor(source, pid):
    ports = {bit: f for f in snap.freighter_faces(pid) if f.kind == "FaceCorridor"
             for bit, axis in DIRECTIONS.items() if f.normal == axis}
    assert sum(ports) == proxies.CORRIDOR_PORTS[pid]
    xyz = coords(source)
    assert xyz[:, 1].max() < max(f.position[1] for f in ports.values()) + 6.1
    for bit, axis in DIRECTIONS.items():
        extent = max(4, *(Vector(f.position).dot(Vector(axis)) for f in ports.values()))
        assert (xyz @ axis).max() < extent + .2, pid
    for mask in (0, min(ports), 15):
        variant = proxies.corridor(source, mask, pid)
        check_variant(source, variant)
        tree = bvh(variant)
        for bit, face in ports.items():
            normal = Vector(face.normal)
            origin = Vector(face.position) - normal*2 + Vector((0, 1.73, 0))
            hit = tree.ray_cast(origin, normal)[0]
            assert (hit is None) == bool(mask & bit), (pid, mask, bit, hit)
        bpy.data.meshes.remove(variant)
        STATS["corridors"] += 1


assets = builder.get_asset_index()
for pid in sorted(proxies.PREPARE_IDS | {"FRE_EXT_WALKWAY"}):
    for detailed in (False, True):
        if detailed and pid not in assets:
            continue
        mesh = builder.load_high_res_mesh(pid, assets, force=True) if detailed else builder.load_proxy_mesh(pid)
        assert mesh is not None, (pid, detailed)
        before, count = coords(mesh), len(mesh.polygons)
        assert not proxies.prepare(mesh, pid), pid
        if pid == "FRE_EXT_WALKWAY":
            walk(mesh)
        elif pid == "FRE_EXT_PLATFOR":
            platform(mesh)
        elif pid in proxies.CORRIDOR_PORTS:
            corridor(mesh, pid)
        elif pid == "FRE_EXT_W_STA":
            assert np.allclose(before[:, (1, 2)].max(0), (9, 4), atol=.05)
            assert abs(before[:, 2].min() + 12) < .05
        else:
            assert pid in {"FRE_FACE_WALL", "FRE_FACE_WINDOW"}
            assert np.abs(before[:, 2]).max() < .25
            hit = bvh(mesh).ray_cast((.012, 2., -3.), (0, 0, 1))[0]
            assert (hit is None) == (pid == "FRE_FACE_WINDOW")
        assert count == len(mesh.polygons) and np.array_equal(before, coords(mesh))
        STATS["detailed" if detailed else "simple"] += 1

report("freighter_proxies", STATS)
