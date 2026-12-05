"""Repair only exact legacy hab skeletons embedded in older projects."""
import hashlib
import numpy as np
import bpy
from . import simple_library

LEGACY = {
    'B_HAB_A': (3804, 2208, '55e974cac650656007c005e8ffddd6b76c1ad2a573027565f6850a6e7b6161ba'),
    'B_HAB_B': (144, 132, '05163168aa2d12ae5d6b869182cbb6bfebf9d8cce373357687df9ed95bbd2dac'),
    'B_HAB_C': (9457, 9106, 'f229960885468da125b6f93e89791b10e6d5b2f913e07427cd1eae2c4bbdc5aa'),
    'B_HAB1_A': (5830, 3385, 'ce093e72f2c40046b4c729b39178bbb7384951b9fe3734dfd9f81d683fdc8072'),
    'B_HAB1_B': (38390, 30613, '6f78a6ddfcdf6e4081d12d83bf00f1f026fe65e764718b623fcf271855d01577'),
    'B_HAB1_C': (3027, 3166, '51e3901917e48247d99e1347aeebff86a5aa1fdd39a0519d149a3b0a60840d89'),
}


def geometry_digest(mesh):
    digest = hashlib.sha256()
    for collection, prop, dtype, width in ((mesh.vertices, 'co', np.float32, 3),
                                         (mesh.loops, 'vertex_index', np.int32, 1),
                                         (mesh.polygons, 'loop_total', np.int32, 1)):
        data = np.empty(len(collection) * width, dtype=dtype)
        collection.foreach_get(prop, data)
        digest.update(data.tobytes())
    return digest.hexdigest()


def closed_source(source, pid):
    spec = LEGACY.get(pid)
    if (not spec or source.library or 'nms_high_res_id' in source
            or source.get('nms_asset_revision') == simple_library.HAB_REVISIONS[pid]
            or (len(source.vertices), len(source.polygons)) != spec[:2]
            or len(source.materials) > 1 or source.shape_keys
            or geometry_digest(source) != spec[2]):
        return source
    # Reuse a repaired counterpart when several placements share one source.
    for mesh in bpy.data.meshes:
        if mesh.get('bbe_repaired_hab_source') == source:
            return mesh
    repaired = simple_library.load_mesh(pid)
    if repaired is None:
        return source
    repaired.name = source.name + ' closed'
    for key, value in source.items():
        repaired[key] = value
    repaired.materials.clear()
    for mat in source.materials:
        repaired.materials.append(mat)
    repaired['nms_asset_revision'] = simple_library.HAB_REVISIONS[pid]
    repaired['bbe_repaired_hab_source'] = source
    return repaired
