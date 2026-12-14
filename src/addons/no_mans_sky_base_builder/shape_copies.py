"""Copy a Shape Studio assembly as one controller with its own editable slots."""
import json
from uuid import uuid4

import bpy
from mathutils import Matrix, Vector

from . import shapes
from .utils import mirror_utils

MIRROR = 'bbe_shape_mirror'
FLIP_X = Matrix.Diagonal((-1., 1., 1., 1.))


def partition(selection):
    """Consume a selected controller or all its pieces, including in native Pieces mode."""
    chosen = set(selection)
    roots = {}
    for obj in selection:
        root = obj if obj.get(shapes.ROOT) else obj.parent if shapes.INDEX in obj else None
        if root and root.get(shapes.ROOT):
            roots[root] = None
    assemblies = []
    for root in roots:
        pieces = shapes.shape_parts(root)
        if not pieces or (root not in chosen and not chosen.issuperset(pieces)):
            continue
        if len({p[shapes.INDEX] for p in pieces}) != len(pieces):
            raise ValueError('Use Separate Copies in Shape Studio before copying this shape.')
        assemblies.append((root, pieces))
        chosen.discard(root)
        chosen.difference_update(pieces)
    return assemblies, [obj for obj in selection if obj in chosen]


def clone(root, pieces):
    """Keep the shape data, user offsets, paint and hidden sculpt mesh independent."""
    from . import shape_surface
    control = shape_surface.control(root)
    originals = [root, *pieces]
    if control:
        originals.append(control)
    # Object.children scans the whole file. Walk once, even for many thousands of panels.
    helpers = [o for o in root.children_recursive if o.get(shapes.HELPER)]
    originals.extend(helpers)
    objects, data = {}, {}
    order = len(bpy.data.objects)
    try:
        for source in originals:
            obj = objects[source] = source.copy()
            if source.data:
                if source.data not in data:
                    data[source.data] = source.data.copy()
                obj.data = data[source.data]
            for collection in source.users_collection:
                collection.objects.link(obj)
            if 'GroupID' in obj:
                obj['GroupID'] = uuid4().hex
            if shapes.INDEX in obj:
                obj['order'] = order
                order += 1
        for source, obj in objects.items():
            if source.parent in objects:
                obj.parent = objects[source.parent]
        if control and control.hide_get():
            objects[control].hide_set(True)
        return objects[root], [objects[p] for p in pieces]
    except Exception:
        bpy.data.batch_remove(list(objects.values()))
        raise


def correction_for(root, correction):
    """Compose after the face transform, never on the editable tile coordinates."""
    if root is None or MIRROR not in root:
        return correction
    return correction @ shapes.decode(root[MIRROR])


def mirror_tiles(pieces):
    """Mirror each shared group mesh and its native child cache just once."""
    from .group import Group
    cache, meshes = {}, {}
    for obj in pieces:
        key = obj[Group.PROP_CHILD_CACHE]
        if key not in cache:
            children, _ = Group.extract_cached_data(obj, read_only=True)
            if not children:
                raise ValueError('This group has no native tile data to mirror.')
            # The shape controller already reflects the world placement.
            # Only the child offsets inside the tile need local X reflection.
            cache[key], _ = Group.mirror_cache_data(
                json.dumps(children), Matrix.Identity(4), 'X', Vector())
        if obj.data not in meshes:
            mesh = meshes[obj.data] = obj.data.copy()
            mesh.transform(FLIP_X)
            mesh.flip_normals()
            mesh.update()
    for obj in pieces:
        obj.data = meshes[obj.data]
        obj[Group.PROP_CHILD_CACHE] = cache[obj[Group.PROP_CHILD_CACHE]]
        obj[Group.PROP_DISPLAY_PIVOT_CACHE] = True
        obj[Group.PROP_IS_MIRROR] = not obj.get(Group.PROP_IS_MIRROR, False)
        obj['bbe_shape_reflected_tile'] = not obj.get('bbe_shape_reflected_tile', False)


def mirror(root, pieces, axis, center, builder, names):
    """Reflect the controller once. Compensate each native part's handedness locally.

    Both the stored rest frame and the displayed frame need the same correction.
    Otherwise the next slider gesture interprets the reflection as a hand edit.
    """
    from .part import Part
    source = pieces[0].get('ObjectID')
    twin = Part.get_mirror_part_id(source) if source else None
    swap = bool(twin and twin in names)
    if root.bbe_shape.tile_source:
        mirror_tiles(pieces)
    if MIRROR in root:
        relation = shapes.decode(root[MIRROR]).inverted()
        del root[MIRROR]
    else:
        # The existing part mirror also accounts for off-centre pivots and native twins.
        relation = FLIP_X @ mirror_utils.mirror_matrix_world_universal(
            source, Matrix.Identity(4), 'X', Vector(), mirror_part_exist=swap)
        root[MIRROR] = shapes.encode(relation)
    reflection = Matrix.Identity(4)
    index = 'XYZ'.index(axis)
    reflection[index][index] = -1.
    reflection[index][3] = 2. * center[index]
    root.matrix_world = reflection @ root.matrix_world
    centered_meshes = {}
    for piece in pieces:
        if swap:
            builder.mirror_part(piece, centered_meshes)
        piece.matrix_basis = piece.matrix_basis @ relation
        if shapes.FRAME in piece:
            piece[shapes.FRAME] = shapes.encode(shapes.decode(piece[shapes.FRAME]) @ relation)
    if swap:
        root['bbe_shape_part'] = root.bbe_shape['chosen_part'] = twin


def detach_partial(obj):
    """A separately copied panel cannot own the same slot as its original."""
    if shapes.INDEX not in obj or not obj.parent or not obj.parent.get(shapes.ROOT):
        return
    world = obj.matrix_world.copy()
    obj.parent = None
    obj.matrix_world = world
    for key in (shapes.INDEX, shapes.FRAME, 'bbe_shape_paint_uv'):
        if key in obj:
            del obj[key]
