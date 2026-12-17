"""Local-space repairs for the freighter preview library.

Inputs are in native part space (Y up, 8 m grid). The original files stay
untouched. Only prepare() operates on the newly imported base mesh. Each
connection-dependent variant is made on a copy for the preview cache.
"""

from contextlib import contextmanager
from math import pi

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from .hab_doorways import column


_UP = Vector((0, 1, 0))
_X = Vector((1, 0, 0))
_Z = Vector((0, 0, 1))
_DIRECTIONS = {1: _X, 2: -_X, 4: _Z, 8: -_Z}
_STAIRS = {"FRE_CORR_STA", "FRE_CORR_G_STA", "FRE_CORR_STA_B"}
CORRIDOR_PORTS = {
    "FRE_CORR_A": 15, "FRE_CORR_B": 15, "FRE_CORR_A_GLAS": 15, "FREIGHTER_CORE": 15,
    "FRE_CORR_A_T": 7, "FRE_CORR_B_T": 7, "FRE_CORR_GLA_T": 7,
    "FRE_CORR_A_L": 5, "FRE_CORR_B_L": 5, "FRE_CORR_GLA_L": 5,
    "FRE_CORR_A_STR": 12, "FRE_CORR_B_STR": 12, "FRE_CORR_GLA_ST": 12,
    "CORRIDOR_SPACE": 12, "CORRIDORL_SPACE": 5, "CORRIDORT_SPACE": 7,
    "CORRIDORX_SPACE": 15, "CORSTAIRS_SPACE": 3,
    **dict.fromkeys(_STAIRS, 12),
}
_ATTACHMENTS = {"FRE_FACE_WALL", "FRE_FACE_WINDOW"}
PREPARE_IDS = frozenset(CORRIDOR_PORTS) | _ATTACHMENTS | {"FRE_EXT_W_STA", "FRE_EXT_PLATFOR"}

# These flattened assets include the optional end-cap subscenes. Some also
# contain just one instance of a repeated exterior section. Keep an explicit
# source fingerprint: the light B kit has the same geometry with no material
# slots, and some misplaced caps overlap perfectly valid geometry, so neither
# materials nor position alone can reliably separate the subscenes.
# (vertices, faces, cap vertices at start (+) or end (-), missing rotations)
_KIT = {
    "FRE_CORR_A":      (44328, 42784, -4 * 8476, (10060, 364, (1, 2, 3))),
    "FRE_CORR_A_L":    (29262, 29560, -2 * 8476, None),
    "FRE_CORR_A_STR":  (27292, 27328,  2 * 8476, (23306, 3986, (2,))),
    "FRE_CORR_A_T":    (38001, 37645,  3 * 8476, (37543, 364, (3,))),
    "FRE_CORR_B":      (30557, 28154, -4 * 5266, (9129, 364, (1, 2, 3))),
    "FRE_CORR_B_L":    (22912, 22977, -2 * 5266, None),
    "FRE_CORR_B_STR":  (21626, 21104,  2 * 5266, (17640, 3986, (2,))),
    "FRE_CORR_B_T":    (28024, 27071,  3 * 5266, (27566, 364, (3,))),
    "FRE_CORR_GLA_L":  (32609, 33982, -2 * 8476, None),
    "FRE_CORR_GLA_ST": (35001, 36690,  2 * 8476, None),
    "FRE_CORR_GLA_T":  (40902, 41251,  3 * 8476, None),
    "FRE_CORR_STA":    (54971, 58454,  2 * 8476, None),
    "FRE_CORR_G_STA":  (57229, 60138,  2 * 8476, None),
    "FRE_CORR_STA_B":  (43851, 42018,  2 * 5266, None),
    "CORRIDOR_SPACE":  (25270, 26618,  2 * 7855, (21284, 3986, (2,))),
    "CORRIDORL_SPACE": (31288, 33818, -2 * 7855, None),
    "CORRIDORT_SPACE": (39311, 41728,  3 * 7855, (38853, 364, (3,))),
    "CORRIDORX_SPACE": (48938, 51127,  4 * 7855, (31494, 364, (1, 2, 3))),
    "CORSTAIRS_SPACE": (30672, 28320, -2 * 7855, None),
    "FRE_EXT_W_STA":   (31351, 28070,  2 * 1644, None),
    "FRE_EXT_WALKWAY": (15623, 12058, -4 * 1644, None),
}
_KIT["FRE_CORR_A_GLAS"] = _KIT["FREIGHTER_CORE"] = _KIT["FRE_CORR_A"]


@contextmanager
def _edit(mesh, *, copy=False):
    result = mesh.copy() if copy else mesh
    bm = bmesh.new()
    try:
        bm.from_mesh(result)
        yield bm, result
        bm.normal_update()
        bm.to_mesh(result)
        result.update()
    except Exception:
        if copy:
            bpy.data.meshes.remove(result)
        raise
    finally:
        bm.free()


def _kit_matches(mesh, object_id):
    count, faces, offset, _ = _KIT[object_id]
    if (len(mesh.vertices), len(mesh.polygons)) != (count, faces):
        return False
    # Verify the vertex order as well as counts before removing any geometry.
    # Every cap assembly projects past the end of a grid cell. No retained
    # section does, even on the two-deck staircases.
    vertices = column(mesh.vertices, "co", np.float32, 3)
    core, caps = ((vertices[offset:], vertices[:offset]) if offset > 0
                  else (vertices[:offset], vertices[offset:]))
    back = -12.1 if object_id in _STAIRS or object_id == "FRE_EXT_W_STA" else -4.1
    return (np.abs(core[:, 0]).max() <= 4.1 and core[:, 2].min() >= back
            and core[:, 2].max() <= 4.1 and np.abs(caps[:, ::2]).max() > 5.)


def _strip_caps(bm, object_id):
    _, _, caps, section = _KIT[object_id]
    verts = list(bm.verts)
    bmesh.ops.delete(bm, geom=verts[:caps] if caps > 0 else verts[caps:], context="VERTS")
    if section:
        start, length, turns = section
        block = verts[start:start + length]
        geom = (block + list({e for v in block for e in v.link_edges})
                + list({f for v in block for f in v.link_faces}))
        for turn in turns:
            dup = bmesh.ops.duplicate(bm, geom=geom)["geom"]
            bmesh.ops.rotate(bm, verts=[v for v in dup if isinstance(v, bmesh.types.BMVert)],
                             cent=(0, 0, 0), matrix=Matrix.Rotation(turn * pi / 2, 3, "Y"))


def _beam(bm, a, b, width, height, mat):
    """Rectangular rail or trim. Height is vertical on horizontal runs."""
    axis = (b - a).normalized()
    side = axis.cross(_UP)
    if side.length_squared < 1e-8:
        side = _X
    else:
        side.normalize()
    basis = Matrix((axis, side, axis.cross(side))).transposed().to_4x4()
    transform = Matrix.Translation((a + b) * .5) @ basis @ Matrix.Diagonal(((b - a).length, width, height, 1))
    verts = bmesh.ops.create_cube(bm, size=1, matrix=transform, calc_uvs=True)["verts"]
    for face in {f for v in verts for f in v.link_faces}:
        face.material_index = mat


def _plate(bm, center, normal, half_w, half_h, thickness, chamfer, mat):
    # Chamfered freighter deck / bulkhead with a solid return around the rim.
    a = _X if normal == _UP else _UP.cross(normal)
    b = normal.cross(a)
    w, h, c = half_w, half_h, chamfer
    outline = ((w-c, h), (-w+c, h), (-w, h-c), (-w, -h+c),
               (-w+c, -h), (w-c, -h), (w, -h+c), (w, h-c))
    rings = [[bm.verts.new(center + a*x + b*y + normal*d) for x, y in outline]
             for d in (-thickness/2, thickness/2)]
    bottom, top = rings
    faces = [bm.faces.new(bottom[::-1]), bm.faces.new(top)]
    for i in range(8):
        faces.append(bm.faces.new((bottom[i-1], bottom[i], top[i], top[i-1])))
    uv = bm.loops.layers.uv.active
    for index, face in enumerate(faces):
        face.material_index = mat
        if uv:
            if index >= 2:
                for loop, xy in zip(face.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
                    loop[uv].uv = xy
            else:
                for loop in face.loops:
                    p = loop.vert.co - center
                    loop[uv].uv = (.5 + p.dot(a)/(2*w), .5 + p.dot(b)/(2*h))


def _base_material(mesh):
    return next((i for i, mat in enumerate(mesh.materials)
                 if mat and mat.name.startswith("DualFreighterBaseMAT")), 0)


def _align_attachment(mesh, object_id, shape):
    # Both placement sockets are at z=0. The detailed wall and frame are
    # room-side subassemblies with most of their trim offset into the room.
    # The old simple window is an exterior section with the two deck skirts.
    if object_id == "FRE_FACE_WINDOW" and shape == (296, 184):
        if min(v.co.z for v in mesh.vertices) < 1.89:
            return False
        transform = Matrix.Diagonal((1., 4.023/7.81, .21, 1.))
        transform.translation = Vector((0., 1.861*4.023/7.81, -3.05*.21))
    elif ((object_id == "FRE_FACE_WINDOW" and shape == (4489, 4152)) or
          (object_id == "FRE_FACE_WALL" and shape in ((4351, 4012), (4339, 4000)))):
        if max(v.co.z for v in mesh.vertices) < 2.65:
            return False
        transform = Matrix.Diagonal((1., 1., .155, 1.))
        transform.translation = Vector((0., 0., -1.12*.155))
    else:
        return False
    mesh.transform(transform)
    mesh.update()
    return True


def _align_legacy(mesh, object_id, shape):
    # Legacy FBX straight was along X. The elbow and T were centered
    # on (-2,0,0) and (0,0,4), facing the opposite way to the snap frames.
    if object_id == "CORRIDOR_SPACE" and shape == (134, 134):
        if max(v.co.x for v in mesh.vertices) < 4.1:
            return False
        transform = Matrix.Rotation(pi / 2, 4, "Y")
    elif object_id == "CORRIDORL_SPACE" and shape == (146, 149):
        if min(v.co.x for v in mesh.vertices) > -5.2:
            return False
        transform = Matrix.Rotation(-pi / 2, 4, "Y") @ Matrix.Translation(2*_X)
    elif object_id == "CORRIDORT_SPACE" and shape == (228, 238):
        if max(v.co.z for v in mesh.vertices) < 7.1:
            return False
        transform = Matrix.Rotation(pi, 4, "Y") @ Matrix.Translation(-4*_Z)
    else:
        return False
    mesh.transform(transform)
    mesh.update()
    return True


def prepare(mesh, object_id):
    """Repair a fresh library mesh once. Unknown or already clean inputs pass through."""
    if object_id not in PREPARE_IDS:
        return False
    shape = len(mesh.vertices), len(mesh.polygons)
    if object_id in _ATTACHMENTS:
        return _align_attachment(mesh, object_id, shape)
    # Embedded projects may only have the sealed 88-vertex placeholder.
    # Fresh loads use the full A junction supplied by the library instead.
    if object_id == "FREIGHTER_CORE" and shape == (88, 94):
        if not 4.09 < max(v.co.x for v in mesh.vertices) < 4.11:
            return False
        with _edit(mesh) as (bm, _):
            bm.clear()
            for y in (-.1, 3.72):
                _plate(bm, y*_UP, _UP, 4, 4, .2, 1.32, 0)
            for x in (-1, 1):
                for z in (-1, 1):
                    _beam(bm, Vector((x*2.6, 1.81, z*3.92)), Vector((x*3.92, 1.81, z*2.6)),
                          .19, 3.62, 0)
        return True
    if object_id == "FRE_EXT_PLATFOR":
        # The small legacy FBX is a T catwalk under the platform ID.
        if shape != (870, 579) or not -2.05 < min(v.co.z for v in mesh.vertices) < -1.95:
            return False
        with _edit(mesh) as (bm, _):
            bm.clear()
            _plate(bm, -.49 * _UP, _UP, 4, 4, .98, 1.55, 0)
            _plate(bm, -1.47 * _UP, _UP, 3.25, 3.25, 1, 1.42, 0)
            _platform_rails(bm, 0, 0)
    else:
        if not _kit_matches(mesh, object_id):
            return _align_legacy(mesh, object_id, shape)
        with _edit(mesh) as (bm, _):
            _strip_caps(bm, object_id)
    return True


def corridor(mesh, ports, object_id):
    """Cap disconnected sockets. The upper stair outlet is one cell up and back."""
    closed = CORRIDOR_PORTS[object_id] & ~ports
    if not closed:
        return mesh.copy()
    xyz = column(mesh.vertices, "co", np.float32, 3)
    # Never stamp bulkheads on an unrelated mesh from an older project.
    expected = CORRIDOR_PORTS[object_id]
    for bit, n in _DIRECTIONS.items():
        if expected & bit:
            end = 12 if bit == 8 and object_id in _STAIRS else 4
            i = 0 if n.x else 2
            if not len(xyz) or abs((xyz[:, i] * n[i]).max() - end) > .22:
                return mesh.copy()
    full = xyz[:, 1].max() > 5 and object_id != "CORSTAIRS_SPACE"
    width, height, center = (3.46, 3.93, 2.) if full else (2.69, 2.31, 1.38)
    if object_id.endswith("_SPACE") and not full:
        width, height, center = 3.08, 1.67, 1.65
    mat = _base_material(mesh)
    with _edit(mesh, copy=True) as (bm, result):
        for bit, normal in _DIRECTIONS.items():
            if not bit & closed:
                continue
            upper = bit == 8 and object_id in _STAIRS
            pos = normal * (11.88 if upper else 3.88) + _UP * (center + (8 if upper else 0))
            if object_id == "CORSTAIRS_SPACE" and bit == 2:
                pos += 4*_UP
            _plate(bm, pos, normal, width, height, .21, 1.24 if full else .84, mat)
            _plate(bm, pos, normal, 2.21, min(1.82, height-.22), .23, .69, mat)
    return result


def _platform_rails(bm, ports, mat):
    for bit, normal in _DIRECTIONS.items():
        t = normal.cross(_UP)
        point = 3.55 * normal + .94 * _UP
        spans = ((-2.4, -1.55), (1.55, 2.4)) if bit & ports else ((-2.4, 2.4),)
        for lo, hi in spans:
            _beam(bm, point + t * lo, point + t * hi, .2, .094, mat)
            for x in (lo + .07, hi - .07):
                top = point + t*x
                _beam(bm, top + normal*.22 - _UP*.99, top, .16, .14, mat)
        _beam(bm, point + t*2.4, 2.4*normal + t*3.55 + _UP*.94, .2, .094, mat)


def platform(mesh, ports):
    """Provide a clear opening in the perimeter at each connected walkway."""
    if not ports or (len(mesh.vertices), len(mesh.polygons)) not in ((11472, 8076), (160, 116)):
        return mesh.copy()
    mat = _base_material(mesh)
    with _edit(mesh, copy=True) as (bm, result):
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.y > .25], context="VERTS")
        for bit, normal in _DIRECTIONS.items():
            if bit & ports:
                # Lower the kick plate across the opening, retaining deck detail.
                t = normal.cross(_UP)
                for v in bm.verts:
                    if v.co.y > .001 and v.co.dot(normal) > 3.2 and abs(v.co.dot(t)) < 1.69:
                        v.co.y = .001
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        _platform_rails(bm, ports, mat)
    return result


def _side(bm, normal, ports, full, mat):
    """Replace the trimmed branch by a fascia with a continuous handrail."""
    t = normal.cross(_UP)
    rail = 1.55 if full else 1.58
    lo, hi = -rail, rail
    posts = [-rail, rail]
    for bit, direction in _DIRECTIONS.items():
        if direction == t:
            if bit & ports:
                hi = 4.
                posts.append(3.64)
            else:
                posts.remove(rail)  # the adjoining side owns this corner
        elif direction == -t and bit & ports:
            lo = -4.
            posts.append(-3.64)
    height = 1.16 if full else .6
    center = normal*1.9 + _UP*(.185 - height/2)
    _beam(bm, center - 2*t, center + 2*t, .2, height, mat)
    point = rail*normal + .94*_UP
    _beam(bm, point + lo*t, point + hi*t, .2, .094, mat)
    for x in posts:
        _beam(bm, normal*1.88 + t*x + _UP*.09, point + t*x, .16, .14, mat)


def catwalk(mesh, ports):
    """Derive a straight, elbow, T or crossing from the supplied cross kit."""
    full = _kit_matches(mesh, "FRE_EXT_WALKWAY")
    if not full and (len(mesh.vertices), len(mesh.polygons)) != (2653, 4796):
        return mesh.copy()
    mat = _base_material(mesh)
    closed = [n for bit, n in _DIRECTIONS.items() if not bit & ports]
    with _edit(mesh, copy=True) as (bm, result):
        if full:
            _strip_caps(bm, "FRE_EXT_WALKWAY")
        else:
            # The light X has a diamond-shaped hole in its walking surface.
            _beam(bm, -1.18*_X - .16*_UP, 1.18*_X - .16*_UP, 2.36, .31, mat)
        if closed:
            bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.y > .29 and
                                       any(v.co.dot(n) > 1.4 for n in closed)], context="VERTS")
            for n in closed:
                bmesh.ops.bisect_plane(bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
                                       plane_co=2*n, plane_no=n, clear_outer=True, dist=.0002)
            bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
            for n in closed:
                _side(bm, n, ports, full, mat)
    return result
