"""Native transform hierarchy and whole-row translation for editable paths."""
import uuid
import bpy
from mathutils import Matrix
from . import curve_links
from .utils import collection_utils

FRAME = 'bbe_curve_transform_frame'
# Only selected, complete rows need a previous pose. Keep values, never RNA references.
_previous = {}


def ensure_path(guide):
    """Without Path Animation Blender keeps a 'valid' Follow Path at the origin."""
    if not guide.data.use_path and not guide.data.library:
        guide.data.use_path = True


def _named(collection, name):
    return collection.name == name or collection.get('_nms_collection_name') == name


def linked_collections():
    # Blender names are global. An import in another scene, or a new visible
    # collection alongside a hidden one, can use a numbered name.
    return [c for c in bpy.context.scene.collection.children_recursive
            if _named(c, collection_utils.LINKED_CURVE_OBJ_COL)]


def _available(name):
    pending = list(bpy.context.view_layer.layer_collection.children)
    while pending:
        layer = pending.pop()
        collection = layer.collection
        if not layer.visible_get() or collection.hide_select or collection.library:
            continue
        if _named(collection, name):
            yield collection
        pending.extend(layer.children)


def destination(*, linked):
    """Route a new row into an editable collection in the active view layer."""
    name = (collection_utils.LINKED_CURVE_OBJ_COL if linked
            else collection_utils.UNLINKED_CURVE_OBJ_COL)
    collection = next(_available(name), None)
    if collection is None:
        collection = bpy.data.collections.new(name)
        collection['_nms_collection_name'] = name
        bpy.context.scene.collection.children.link(collection)
    return collection


def extension_collection(parts):
    """Grow an organized row alongside its last copy when that owner is editable."""
    if parts:
        owners = parts[-1].users_collection
        if len(owners) == 1 and owners[0] in _available(owners[0].name):
            return owners[0]
    return destination(linked=True)


def route_followers(parts, *, linked):
    """Switch BBE's collection links only. Keep the builder's own organization."""
    previous = (collection_utils.UNLINKED_CURVE_OBJ_COL if linked
                else collection_utils.LINKED_CURVE_OBJ_COL)
    managed = {c for c in bpy.context.scene.collection.children_recursive
               if not c.library and _named(c, previous)}
    dest = None
    for obj in parts:
        sources = managed.intersection(obj.users_collection)
        if not sources:
            continue
        if dest is None:
            dest = destination(linked=linked)
        if obj.name not in dest.objects:
            dest.objects.link(obj)
        for source in sources:
            source.objects.unlink(obj)


def blocked_sources():
    return set(linked_collections()).difference(_available(collection_utils.LINKED_CURVE_OBJ_COL))


def prepare_edit(guide, parts=None):
    """Reopen only this row, without unhiding unrelated collections or rows."""
    ensure_path(guide)
    blocked = blocked_sources()
    if not blocked:
        return
    if parts is None:
        parts = [obj for collection in blocked for obj in collection.objects
                 if curve_links.parent_name(obj) == guide.name
                 and any(c.type == 'FOLLOW_PATH' and c.target == guide for c in obj.constraints)]
    dest = None
    moved = {}
    for obj in parts:
        for source in blocked:
            if obj.library or source.library or obj.name not in source.objects:
                continue
            if dest is None:
                dest = destination(linked=True)
            if obj.name not in dest.objects:
                dest.objects.link(obj)
            source.objects.unlink(obj)
            moved[obj.name] = obj.session_uid
    return moved


def evaluated_poses(guide, parts):
    """Evaluate even disabled copies before removing their native constraints."""
    if guide:
        ensure_path(guide)
    layer = bpy.context.view_layer
    root = bpy.context.scene.collection.objects
    disabled, temporary = [], []
    try:
        for obj in parts:
            if obj.hide_viewport:
                obj.hide_viewport = False
                disabled.append(obj)
            # A manually moved copy may also live outside a managed collection.
            if not obj.visible_get(view_layer=layer) and obj.name not in root:
                root.link(obj)
                temporary.append(obj)
        layer.update()
        return [obj.matrix_world.copy() for obj in parts]
    finally:
        for obj in temporary:
            root.unlink(obj)
        for obj in disabled:
            obj.hide_viewport = True


def frame_for(guide):
    return next((obj for obj in guide.children if obj.get(FRAME)), None)


def attach(guide, followers):
    if not followers:
        return
    ensure_path(guide)
    frame = frame_for(guide)
    if frame is None:
        frame = bpy.data.objects.new("Curve transform frame", None)
        guide.users_collection[0].objects.link(frame)
        frame[FRAME] = True
        frame.parent = guide
        frame.hide_select = frame.hide_render = True
        frame.empty_display_size = .001
        # Follow Path already applies the guide's world transform. Parent through
        # an identity frame so Blender's native transform skips selected descendants
        # while the constraint continues to supply the entire evaluated pose.
        # World limits give an exact identity even for guides far from the
        # origin, without subtracting two large world-space translations.
        for kind in ('LIMIT_LOCATION', 'LIMIT_ROTATION', 'LIMIT_SCALE'):
            limit = frame.constraints.new(kind)
            for axis in 'xyz':
                if kind == 'LIMIT_ROTATION':
                    setattr(limit, 'use_limit_' + axis, True)
                else:
                    setattr(limit, 'use_min_' + axis, True)
                    setattr(limit, 'use_max_' + axis, True)
                    if kind == 'LIMIT_SCALE':
                        setattr(limit, 'min_' + axis, 1)
                        setattr(limit, 'max_' + axis, 1)
    for obj in followers:
        obj.hide_select = False
        if obj.parent != frame and (obj.parent is None or obj.parent.get(FRAME)):
            if obj.parent is None:
                obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.parent = frame


def remove_frame(guide):
    frame = frame_for(guide)
    if frame is not None:
        bpy.data.objects.remove(frame, do_unlink=True)


def restore():
    """Upgrade saved arrays without changing deliberate follower offsets."""
    from .utils import curve
    _previous.clear()
    rows = {}
    seen = set()
    for obj in bpy.data.objects:
        if obj.library or not (obj.get('bbe_curve_parent') or obj.get('curve_parent')):
            continue
        path = next((c for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target), None)
        if path and not path.target.library:
            if curve_links.guide_id(path.target) and curve_links.parent_name(obj) != path.target.name:
                curve_links.link_follower(obj, path.target)
                # Mirrored copies may carry the old row's size baseline too.
                # Rebase from the saved transform before the first refresh.
                if (curve_links.GUIDE in path.target and curve.Curve.PROP_START_ALIGNMENT in path.target
                        and curve.Curve.PROP_RADIUS_MULTIPLIER in path.target):
                    curve.calculate_base_scale(path.target, obj)
            rows.setdefault(path.target, []).append(obj)
    for guide, objects in rows.items():
        identifier = guide.get(curve_links.GUIDE)
        if identifier:
            # Future Shift-D detection must identify exactly one original.
            if identifier in seen:
                guide[curve_links.GUIDE] = str(uuid.uuid4())
            seen.add(guide[curve_links.GUIDE])
        attach(guide, objects)


def reset_tracking():
    _previous.clear()


def track_translation(context):
    """Transfer a shared translation of every follower to the guide.

    Native modal transforms rewrite location from the start of the drag on every
    mouse event. Compensate in parent-inverse space so cancel and numeric input
    still own their original location channels.
    """
    layer = context.view_layer
    key = layer.as_pointer()
    rows = {}
    for obj in getattr(context, 'selected_objects', ()):
        frame = obj.parent
        if frame is not None and frame.get(FRAME) and frame.parent is not None:
            rows.setdefault(frame.parent, []).append(obj)
    old_rows = _previous.get(key, {})
    new_rows = {}
    for guide, objects in rows.items():
        if guide.select_get(view_layer=layer) or len(objects) != guide.get('objects_count'):
            continue
        uid = guide.session_uid
        poses = {o.session_uid: (o.matrix_basis.copy(), o.matrix_world.translation.copy()) for o in objects}
        new_rows[uid] = poses
        old = old_rows.get(uid)
        if not old or poses.keys() != old.keys():
            continue
        # Rotations, resizes, spacing edits, and individually directed moves
        # remain follower edits. Only a common world translation carries the path.
        delta = None
        for index, (basis, position) in poses.items():
            prev_basis, prev_position = old[index]
            step = position - prev_position
            if ((basis.translation - prev_basis.translation).length_squared < 1e-14
                    or step.length_squared < 1e-14
                    or (delta is not None and (step - delta).length > max(2e-5, step.length * 1e-5))
                    or any(abs(basis[i][j] - prev_basis[i][j]) > 1e-6 for i in range(3) for j in range(3))):
                break
            delta = step
        else:
            if delta is not None:
                for obj in objects:
                    inverse = obj.matrix_parent_inverse.copy()
                    basis, _ = poses[obj.session_uid]
                    previous_basis, _ = old[obj.session_uid]
                    inverse.translation -= inverse.to_3x3() @ (basis.translation - previous_basis.translation)
                    obj.matrix_parent_inverse = inverse
                moved = guide.matrix_world.copy()
                moved.translation += delta
                guide.matrix_world = moved
    _previous[key] = new_rows
