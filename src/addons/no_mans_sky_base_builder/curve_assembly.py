"""Native transform hierarchy and whole-row translation for editable paths."""
import bpy
from mathutils import Matrix

FRAME = 'bbe_curve_transform_frame'
# Only selected, complete rows need a previous pose. Keep values, never RNA references.
_previous = {}


def frame_for(guide):
    return next((obj for obj in guide.children if obj.get(FRAME)), None)


def attach(guide, followers):
    if not followers:
        return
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
    _previous.clear()
    rows = {}
    for obj in bpy.data.objects:
        if obj.library or not (obj.get('bbe_curve_parent') or obj.get('curve_parent')):
            continue
        path = next((c for c in obj.constraints if c.type == 'FOLLOW_PATH' and c.target), None)
        if path and not path.target.library:
            rows.setdefault(path.target, []).append(obj)
    for guide, objects in rows.items():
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
