"""Restore repeat copies when a native delete bypasses the Builder's delete command."""
from dataclasses import dataclass, field

import bpy
from bpy.app.handlers import persistent

from . import curve_assembly, curve_links, curve_reconnect
from .utils import curve


@dataclass
class Snapshot:
    uid: int
    edge_anchor: bool
    poses: dict = field(default_factory=dict)
    record: str = None


# Only evaluated repeat transforms, never Blender object references across Undo/load.
_snapshots = {}
_relinked = {}


@persistent
def clear(*_):
    from . import curve_follow
    curve_follow.clear()
    _snapshots.clear()
    _relinked.clear()


@persistent
def remember_relinked(scene, _depsgraph):
    # Blender reevaluates objects linked in depsgraph_update_post silently.
    # Read their new matrices before a subsequent native delete can remove
    # the target and reset their Follow Path transforms to local coordinates.
    if not _relinked:
        return
    for key in tuple(_relinked):
        if key[0] != scene.session_uid:
            continue
        moved = _relinked.pop(key)
        snap = _snapshots.get(key)
        if snap:
            for name, uid in moved.items():
                obj = scene.objects.get(name)
                if (obj and obj.session_uid == uid and curve_links.parent_name(obj) == key[1]
                        and not obj.hide_viewport):
                    snap.poses[uid] = obj.matrix_world.copy()


def forget(guide):
    for key in tuple(_snapshots):
        if _snapshots[key].uid == guide.session_uid:
            del _snapshots[key]


def forget_followers(removed):
    """Drop only retired IDs. The surviving copies still need their recovery poses."""
    from . import curve_follow
    for uid in removed:
        curve_follow.forget(uid)
    for snap in _snapshots.values():
        for uid in removed & snap.poses.keys():
            del snap.poses[uid]


def tracking(guide):
    return (guide is not None and guide.type=='CURVE' and not guide.library and
            (guide.get('bbe_repeat_kind') in {'AXIS','EDGE'} or
             (curve_links.guide_id(guide) and curve_links.has_followers(guide))))


def remember_guide(scene,guide):
    if not tracking(guide):return
    snap = _entry(scene,guide)
    record = curve_reconnect.snapshot(guide)
    # A disabled collection stops updating its constraints. Reopen the row
    # when its guide is edited so native Delete also sees fresh world poses.
    if (snap.record and record and snap.record != record and scene == bpy.context.scene and
            getattr(bpy.context, 'active_object', None) == guide and guide.select_get() and
            curve_assembly.blocked_sources() and curve_reconnect.path_changed(snap.record, record)):
        moved = curve_assembly.prepare_edit(guide)
        if moved:
            _relinked[scene.session_uid, guide.name] = moved
    snap.record = record


def _entry(scene,guide):
    key = (scene.session_uid, guide.name)
    snap = _snapshots.get(key)
    if snap is None or snap.uid != guide.session_uid:
        snap = _snapshots[key] = Snapshot(guide.session_uid, 'bbe_edge_anchor' in guide)
    return snap


def remember(scene,guide,obj,world):
    if not tracking(guide):return
    snap = _entry(scene,guide)
    snap.poses[obj.session_uid] = world.copy()


def seed(scene):
    if scene is None:
        return
    # Curve updates pause briefly after opening a file. A native delete can
    # happen in that interval, after load_post captured the evaluated poses.
    missing = [name for scene_uid, name in _snapshots
               if scene_uid == scene.session_uid and name not in scene.objects]
    recover(scene, missing)
    guides = {obj.name: obj for obj in scene.objects
              if tracking(obj)}
    for guide in guides.values():remember_guide(scene,guide)
    if guides:
        from . import curve_follow
        for obj in scene.objects:
            guide = guides.get(obj.get('bbe_curve_parent') or obj.get('curve_parent'))
            if guide:
                curve_follow.seed(obj)
                remember(scene, guide, obj, obj.matrix_world)


def recover(scene, names):
    """Bake surviving objects before ordinary curve cleanup can remove them."""
    found = {}
    for name in names:
        snap = _snapshots.pop((scene.session_uid, name), None)
        if snap is not None:
            found[name] = snap
    if not found:
        return set()
    tokens = {}
    frames = set()
    detached = []
    for obj in scene.objects[:]:
        name = obj.get('bbe_curve_parent') or obj.get('curve_parent')
        snap = found.get(name)
        if snap is None or obj.session_uid not in snap.poses:
            continue
        link = next((c for c in obj.constraints if c.type == 'FOLLOW_PATH'), None)
        if link is None:
            continue
        # Renaming a guide can also remove its old name. A valid, still-linked
        # target must keep driving its followers, including in another scene.
        guide = link.target
        if guide and (guide.session_uid != snap.uid or guide.users_scene):
            if guide.session_uid==snap.uid and guide.name!=name:
                curve_links.link_follower(obj,guide)
            continue
        if snap.record:
            if name not in tokens:
                tokens[name] = curve_reconnect.store(scene,snap.record)
            curve_reconnect.mark(obj,link,tokens[name])
        if obj.parent and obj.parent.get(curve_assembly.FRAME):
            frames.add(obj.parent)
        curve.detach_follower(obj, guide, snap.poses[obj.session_uid], edge_anchor=snap.edge_anchor)
        detached.append(obj)
    curve_assembly.route_followers(detached, linked=False)
    for frame in frames:
        if not frame.children and (frame.parent is None or not frame.parent.users_scene):
            bpy.data.objects.remove(frame, do_unlink=True)
    return set(found)
