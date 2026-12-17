"""Wall groups in the BBE freighter proxy kits. No changes to placed parts.

Mesh coordinates are native Y-up. Four consecutive side assemblies run
-Z, +X, +Z, -X, followed by fixed trim and four exterior corner fillers.
Only use verified kit layouts. In particular, keep unknown pack revisions
intact rather than guessing which triangles are furniture.
"""
import bpy
import numpy as np
from mathutils import Matrix
from .hab_doorways import column, build_preview

SIDES = (8, 1, 4, 2)
# Family, triangles, first side. Shared variants differ in their furniture.
_KITS = {
    'B': ('legacy', 52584, 7264),
    'TECH': ('tech', 80024, 15108),
    'BIO': ('bio', 96588, 14424),
    'COOK': ('bio', 116390, 34226),
    'PLANT0': ('bio', 98478, 16314),
    'PLANT1': ('bio', 96864, 14700),
    'NPCFAR': ('farm', 82413, 30241),
    'IND': ('industry', 57970, 16224),
    'IND1': ('industry', 57442, 15696),
    'EXTR': ('industry', 84240, 42494),
    'REFINE': ('industry', 91970, 50224),
    'NPCVEH': ('vehicle', 61775, 37477),
    'NPCWEA': ('vehicle', 90046, 65748),
    'VEHICL': ('vehicle', 41254, 16956),
    'DRESS': ('lab', 72955, 32599),
    'FLEET': ('lab', 62038, 21682),
    'NPCBUI': ('lab', 73366, 33010),
    'NPCSCI': ('lab', 72295, 31939),
    'ROCLOC': ('lab', 62094, 21938),
    'SCAN': ('lab', 62294, 21938),
    'SHOP': ('lab', 76684, 36328),
    'TELEPO': ('lab', 62726, 22370),
    **{'STORE' + str(i): ('industry', 84399, 42653) for i in range(10)},
}
# Width in triangles of one wall unit, including exterior and interior.
_WALLS = {
    'legacy': (11254,) * 4,
    'tech': (15306,) * 4,
    'bio': (20233,) * 4,
    'farm': (12757,) * 4,
    'lab': (9529,) * 4,
    'industry': (10351, 10354) * 2,
    'vehicle': (6011, 6014) * 2,
    'simple_ind': (513, 516, 512, 519),
}
ROOMS = frozenset('FRE_ROOM_' + key for key in _KITS)
# These simple FBXs contain only the appliance or station.
_EQUIPMENT = {'NPCBUI', 'NPCWEA', 'EXTR', 'ROCLOC', 'SCAN', 'TELEPO',
              *('STORE' + str(i) for i in range(10))}


def _layout(mesh, pid):
    key = pid[9:]
    family, total, start = _KITS[key]
    if key == 'IND1' and len(mesh.polygons) == 4000:
        family, total, start = 'simple_ind', 4000, 1844
    if len(mesh.polygons) != total or len(mesh.loops) != 3 * total:
        return None
    if key == 'ROCLOC':  # This kit omits the four corner fillers entirely.
        return family, start, 0
    corner = 24 if family == 'simple_ind' else 50 if family in ('lab', 'farm', 'vehicle') else 72
    # Verify the order too. Never mask arbitrary user geometry with the same face count.
    for i, (sx, sz) in enumerate(((1, -1), (-1, -1), (-1, 1), (1, 1))):
        pos = mesh.polygons[total - (4-i)*corner + corner//2].center
        if sx * pos.x < 3.95 or sz * pos.z < 3.95:
            return None
    return family, start, corner


def align(mesh, pid):
    """Repair doubly transformed interior subassemblies on a fresh mesh.

    Some older kits baked each wall's child locator in both the parent
    and child frames. The outer shell and the floor are already correct.
    Reconstruct the four inner panels from the first one's local frame.
    """
    layout = _layout(mesh, pid)
    if not layout:
        return False
    family, start, _ = layout
    spans = {
        'lab': ((6, 6518, True),),
        'bio': ((9473, 9929, True),),
        'farm': ((6989, 7301, True),),
        'tech': ((10525, 10531, True),),
        'legacy': ((718, 3132, True), (3132, 3273, False),
                   (3273, 3423, True), (3423, 6479, False)),
    }.get(family)
    if not spans:
        return False
    vertices = column(mesh.vertices, 'co', np.float32, 3)
    loops = column(mesh.loops, 'vertex_index', np.int32)
    normals = column(mesh.corner_normals, 'vector', np.float32, 3)
    width = _WALLS[family][0]
    for begin, end, flipped in spans:
        ref = slice(3*(start + begin), 3*(start + end))
        p, n = vertices[loops[ref]].copy(), normals[ref].copy()
        if flipped:
            if p[:, 2].min() < 0 or p[:, 2].max() > 2.6:
                return False
            p[:, 2] += 2
            p[:, ::2] *= -1
            n[:, ::2] *= -1
        for side in range(4):
            base = start + side * width
            dst = slice(3*(base + begin), 3*(base + end))
            vertices[loops[dst]] = p
            normals[dst] = n
            for values in (p, n):
                values[:, 0], values[:, 2] = -values[:, 2], values[:, 0].copy()
    mesh.vertices.foreach_set('co', vertices.ravel())
    mesh.update()
    if mesh.has_custom_normals:
        mesh.normals_split_custom_set(normals)
    return True


def _frame_mesh(sides, equipment, doors, corridors, panels):
    """Lightweight missing decks, solid simple walls and opening surrounds."""
    verts, faces = [], []

    def block(bounds, side=8):
        x, y, z = bounds
        i = len(verts)
        for k in range(8):
            u, v, w = x[k & 1], y[(k >> 1) & 1], z[k >> 2]
            for _ in range(SIDES.index(side)):
                u, w = -w, u
            verts.append((u, v, w))
        for quad in ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4),
                     (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)):
            faces.append(tuple(i+j for j in quad))

    if equipment:
        block(((-4, 4), (-.28, 0), (-4, 4)))
        block(((-4, 4), (5.25, 5.55), (-4, 4)))
    for bit in SIDES:
        depth = (-4, -3.84)
        if sides & bit:
            block(((-4, 4), (0, 5.3), depth), bit)
        elif panels & bit:
            # Window and wall inserts stop at 4 m. Bridge to the ceiling.
            block(((-4, 4), (4.01, 5.3), depth), bit)
        elif (doors | corridors) & bit:
            w, h = (1.55, 3.15) if doors & bit else (2.58, 3.62)
            for ends in ((-4, -w), (w, 4)):
                block((ends, (0, h), depth), bit)
            block(((-4, 4), (h, 5.3), depth), bit)
    if not faces:
        return None
    mesh = bpy.data.meshes.new('BBE temp room frame')
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    return mesh


def room(source, pid, ports, doors, corridors, panels=0):
    layout = _layout(source, pid)
    keep = np.ones(len(source.polygons), dtype=np.bool_)
    if layout:
        if not ports:
            return source
        family, start, corner = layout
        for bit, width in zip(SIDES, _WALLS[family]):
            if ports & bit:
                keep[start:start+width] = False
            start += width
        start = len(keep) - 4 * corner
        for bits in (9, 10, 6, 5):
            if ports & bits:
                keep[start:start+corner] = False
            start += corner
        sides, equipment = 0, False
    elif source.get('nms_high_res_id') or pid in ('FRE_ROOM_B', 'FRE_ROOM_IND1'):
        return source
    else:
        sides = 15 ^ ports
        equipment = pid[9:] in _EQUIPMENT
    frame = _frame_mesh(sides, equipment, doors, corridors, panels)
    try:
        if frame is None and keep.all():
            return source
        extras = [(frame, Matrix.Identity(4))] if frame is not None else ()
        return build_preview(source, source, pid, keep, (), False, 'BBE room',
                             extras=extras, compact=True)
    finally:
        if frame is not None:
            bpy.data.meshes.remove(frame)
