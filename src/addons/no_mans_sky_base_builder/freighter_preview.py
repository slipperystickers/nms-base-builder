"""Connection-driven freighter displays. Save IDs and placement frames stay native."""
import bpy
from bpy.app.handlers import persistent
from mathutils import Vector
from mathutils.kdtree import KDTree

from . import base_snapping, freighter_rooms, freighter_proxies, undo_guard
from .utils import curve_pivot

WALKWAY = 'FRE_EXT_WALKWAY'
PLATFORM = 'FRE_EXT_PLATFOR'
ROOMS = freighter_rooms.ROOMS
CORRIDORS = freighter_proxies.CORRIDOR_PORTS
PARTS = ROOMS | freighter_proxies.PREPARE_IDS | {WALKWAY}
REVISION = 'freighter-ports-20261215'
SOURCE = 'bbe_freighter_source'
MASK = 'bbe_freighter_mask'
READY = 'bbe_freighter_ready'
_BITS = {(1, 0, 0): 1, (-1, 0, 0): 2, (0, 0, 1): 4, (0, 0, -1): 8}
_WATCH = {}
_DIRTY = set()


def prepare(mesh, pid):
    if pid not in PARTS or mesh.get(READY) == REVISION:
        return
    if pid in ROOMS:
        freighter_rooms.align(mesh, pid)
    else:
        freighter_proxies.prepare(mesh, pid)
    mesh[READY] = REVISION


def is_module(pid):
    return pid in PARTS or pid in {'BRIDGECONNECTOR', 'STATION_CORE', 'NPCFRIGTERM',
                                   'GARAGE_FREIGHT'} or str(pid).startswith(
        ('FRE_FACE_', 'CUBEROOM', 'S_CONTAINER', 'CORRIDOR', 'CORSTAIRS_'))


def connections(objects, *, occupied=None):
    """Match authored socket planes, including stair landings, in native space.

    One spatial index per refresh. Coincident origins, nearby parallel rows
    and the blocked sides on fixed elbows must never make a connection.
    """
    faces = []
    result = {}
    for obj in objects:
        pid = obj.get('ObjectID')
        ports = base_snapping.freighter_faces(pid)
        if not ports:
            continue
        matrix = base_snapping._native_target(obj)
        basis = matrix.to_3x3()
        up = basis.col[1].normalized()
        for face in ports:
            if face.normal not in _BITS or (face.kind == 'Blocked' and occupied is None):
                continue
            direction = basis @ Vector(face.normal)
            size = direction.length
            if size < 1e-6:
                continue
            faces.append((obj, face, matrix @ Vector(face.position),
                          direction.normalized(), up, size))
    if not faces:
        return result
    tree = KDTree(len(faces))
    for i, row in enumerate(faces):
        tree.insert(row[2], i)
    tree.balance()
    for obj, face, position, outward, up, size in faces:
        if face.kind not in ('FaceCorridor', 'FaceRoom', 'Ext'):
            continue
        others = set()
        for _, j, _ in tree.find_range(position, max(.001, .035 * size)):
            neighbor, other, _, normal, axis, scale = faces[j]
            if (neighbor != obj and outward.dot(normal) < -.999 and up.dot(axis) > .999
                    and abs(scale - size) < .01 * size):
                others.add(other.kind)
        if occupied is not None and others:
            # Even a neighboring closed side takes up the next cell.
            occupied.add((obj, face.position))
        bit = _BITS[face.normal]
        # Explicit wall inserts replace the original opaque wall. The insert
        # remains its own selectable, exported object and blocks the passage.
        panel = others & face.attachments
        door = 'FaceDoor' in panel
        inside = face.kind != 'Ext'
        if (panel or (others & {'FaceRoom', 'FaceCorridor'} if inside else 'Ext' in others)):
            mask = result.get(obj, 0) | bit
            if face.kind == 'FaceRoom':
                if door:
                    mask |= bit << 4
                elif panel:
                    mask |= bit << 12
                elif 'FaceCorridor' in others:
                    mask |= bit << 8
            result[obj] = mask
    return result


def _shape(pid, mask):
    if pid == WALKWAY:
        # A single link extends the original straight in its own local axis.
        return {0: 12, 1: 3, 2: 3, 4: 12, 8: 12}.get(mask, mask)
    return mask


def _build(source, pid, mask):
    ports = mask & 15
    if pid == WALKWAY:
        return freighter_proxies.catwalk(source, ports)
    if pid == PLATFORM and ports:
        return freighter_proxies.platform(source, ports)
    if pid in CORRIDORS and CORRIDORS[pid] & ~ports:
        return freighter_proxies.corridor(source, ports, pid)
    if pid in ROOMS:
        return freighter_rooms.room(source, pid, ports, (mask >> 4) & 15,
                                    (mask >> 8) & 15, mask >> 12)
    return source


def _source(mesh, pid, cache):
    original = mesh.get(SOURCE, mesh)
    if not isinstance(original, bpy.types.Mesh):
        return None
    # A newly painted simple variant may have a private flat material.
    # Carry that material when another junction shape is required.
    painted = (original != mesh and not mesh.get('nms_high_res_id') and
               list(mesh.materials) != list(original.materials))
    if original.get(READY) == REVISION and curve_pivot.CURVE_OFFSET not in original and not painted:
        return original
    # Old projects may have no asset pack mounted. Work on a copy of
    # their embedded kit. Don't touch free-modelled meshes or shape keys.
    if original.shape_keys or not any(tag in original for tag in (
            'nms_high_res_id', 'nms_proxy_id', 'bbe_import_proxy', 'nms_proxy_placement')):
        return None
    key = mesh if painted else original
    if key not in cache:
        from mathutils import Matrix
        root = original.copy()
        if painted:
            root.materials.clear()
            for mat in mesh.materials:
                root.materials.append(mat)
        if curve_pivot.CURVE_OFFSET in root:
            root.transform(Matrix.Translation(Vector(root[curve_pivot.CURVE_OFFSET])))
            del root[curve_pivot.CURVE_OFFSET]
        prepare(root, pid)
        cache[key] = root
    return cache[key]


def refresh(scene):
    if not undo_guard.history_ready():
        return 0
    objects = [o for o in scene.objects if o.type == 'MESH' and
               'ObjectID' in o and is_module(o.get('ObjectID'))]
    _WATCH[scene.session_uid] = bool(objects)
    if not objects:
        return 0
    masks = connections(objects)
    variants, roots, shifted = {}, {}, {}
    for obj in objects:
        mesh = obj.data
        if (mesh.get(READY) == REVISION and mesh.get(SOURCE) and MASK in mesh
                and curve_pivot.CURVE_OFFSET not in mesh
                and (mesh.get('nms_high_res_id') or
                     list(mesh.materials) == list(mesh[SOURCE].materials))):
            variants[mesh[SOURCE], mesh[MASK]] = mesh
    changed = 0
    unused = set()
    for obj in objects:
        pid = obj.get('ObjectID')
        if pid not in PARTS or obj.mode != 'OBJECT' or obj.library or obj.data.library:
            continue
        old = obj.data
        mask = _shape(pid, masks.get(obj, 0))
        if old.get(READY) == REVISION:
            if old.get(MASK) == mask:
                continue
            if SOURCE not in old and (pid not in ROOMS and pid not in CORRIDORS and
                                      pid != WALKWAY and (pid != PLATFORM or not mask)):
                continue
        source = _source(old, pid, roots)
        if source is None:
            continue
        key = (source, mask)
        if key not in variants:
            preview = _build(source, pid, mask)
            if preview != source:
                preview.name = f'BBE {pid} {mask:03x}'
                preview[SOURCE] = source
                preview[MASK] = mask
                preview.use_fake_user = False
            variants[key] = preview
        display = variants[key]
        if display == old or (display == source and SOURCE not in old
                              and old.get(READY) == REVISION and curve_pivot.CURVE_OFFSET in old):
            continue
        undo_guard.track_generated_preview()
        if SOURCE in old and curve_pivot.CURVE_OFFSET not in old:
            unused.add(old)
        curve_pivot.assign_mesh(obj, display, shifted)
        changed += 1
    # A centered follower uses a shifted copy, so its intermediate unshifted
    # variant can have no real users. Don't let those build up on each edit.
    unused.update(mesh for mesh in variants.values() if SOURCE in mesh)
    unused.update(roots.values())
    for mesh in unused:
        if not mesh.users:
            bpy.data.meshes.remove(mesh)
    return changed


def _timer():
    if not undo_guard.history_ready():
        return .15
    if any(op and op.bl_idname.startswith('TRANSFORM_OT_')
           for window in bpy.context.window_manager.windows for op in window.modal_operators):
        return .12
    dirty = _DIRTY.copy()
    _DIRTY.clear()
    for scene in bpy.data.scenes:
        if None in dirty or scene.session_uid in dirty:
            refresh(scene)
    return .12 if _DIRTY else None


def _schedule():
    if _DIRTY and not bpy.app.timers.is_registered(_timer):
        bpy.app.timers.register(_timer, first_interval=.12)


@persistent
def _changed(scene, graph):
    if not undo_guard.history_ready() or scene.session_uid in _DIRTY:
        return
    # Changes to collections include deletes and unlinks, which have no
    # longer-lived object ID. Ignore unrelated transforms and UI redraws.
    relevant = _WATCH.get(scene.session_uid) and graph.id_type_updated('COLLECTION')
    if not relevant and graph.id_type_updated('OBJECT'):
        # Bound the work per event for bulk moves. The timer coalesces large
        # batches and resolves the final placement after the drag.
        for i, update in enumerate(graph.updates):
            if i >= 32 or (isinstance(update.id, bpy.types.Object) and is_module(update.id.get('ObjectID'))):
                relevant = True
                break
    if relevant:
        _DIRTY.add(scene.session_uid)
        _schedule()


@persistent
def _reload(*_):
    _WATCH.clear()
    _DIRTY.clear()
    _DIRTY.add(None)  # Access to bpy.data is restricted during registration.
    _schedule()


def _callbacks():
    handlers = bpy.app.handlers
    return ((handlers.depsgraph_update_post, _changed), (handlers.load_post, _reload),
            (handlers.undo_post, _reload), (handlers.redo_post, _reload))


def register():
    for handlers, callback in _callbacks():
        if callback not in handlers:
            handlers.append(callback)
    _reload()


def unregister():
    for handlers, callback in _callbacks():
        if callback in handlers:
            handlers.remove(callback)
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    _DIRTY.clear()
    _WATCH.clear()
