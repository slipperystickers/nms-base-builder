"""Shared reader for optional local character animation tracks."""
import gzip
import json
import os
from pathlib import Path

import numpy as np


_CLIPS = {
    'Idle': 'IDLE_BRTH_01', 'Walk': 'WALK_F', 'Jog': 'JOG_F', 'Sprint': 'RUN',
    'Left': 'JOG_L', 'Right': 'JOG_R', 'Back': 'JOG_B',
    'ForwardLeft': 'JOG_FL', 'ForwardRight': 'JOG_FR',
    'BackLeft': 'JOG_BL', 'BackRight': 'JOG_BR',
    'Uphill': 'JOG_UPHL_F', 'WalkUphill': 'JOG_USTOMP_F', 'Downhill': 'JOG_DNHL_F',
    'WalkLowG': 'WALK_F_LOWG', 'RunLowG': 'RUN_LOWG',
    'Jet': 'JPACK_UP', 'JetDown': 'JPACK_DOWN',
    'JetForward': 'JPACK_FWD', 'JetFullForward': 'JPACK_FFWD',
    'JetBack': 'JPACK_BACK', 'JetFullBack': 'JPACK_FBACK',
    'JetLeft': 'JPACK_FLEFT', 'JetRight': 'JPACK_FRIGHT',
    'JetForwardLeft': 'JPACK_LEFT', 'JetForwardRight': 'JPACK_RIGHT',
    'Jump': 'JPACK_IG_UP', 'JumpForward': 'JPACK_IG_FWD',
    'JumpLeft': 'JPACK_IG_L', 'JumpRight': 'JPACK_IG_R', 'JumpBack': 'JPACK_IG_BAC',
    'Fall': 'FALL_CTRL', 'FallPanic': 'FALL_PANIC',
    'Land': 'AIR2IDLE_S', 'LandHard': 'AIR2IDLE_H', 'LandJog': 'AIR2JOG',
    'LandSteep': 'AIR2STEEP', 'WalkStop': 'WALK2IDLE', 'JogStop': 'JOG2IDLE',
    'SprintStop': 'RUN2IDLE',
}
_JETS = ('JetFX01JNT', 'JetFX02JNT')
_CHANNELS = (('translation', slice(0, 3), 'VEC3'), ('rotation', slice(3, 7), 'VEC4'),
             ('scale', slice(7, 10), 'VEC3'))


def find_pack(path=None):
    """The optional motion pack stays local to the user and out of packaged builds."""
    if path is False:
        return None
    path = path or os.getenv('BBE_MOTION_PACK')
    if path:
        candidates = [Path(path)]
    elif os.getenv('LOCALAPPDATA'):
        appdata = Path(os.environ['LOCALAPPDATA'])
        local = appdata / 'BaseBuilderExtended' / 'Hangar' / 'local'
        candidates = [local / 'motion', appdata / 'Furby Mod Deck' / 'resources' / 'emote_preview']
        try:
            config = local / 'motion-pack.txt'
            if config.is_file() and config.stat().st_size < 4096:
                folder = Path(config.read_text(encoding='utf-8-sig').strip())
                if folder.is_absolute():
                    candidates.insert(0, folder)
        except (OSError, ValueError):
            pass
    else:
        return None
    for folder in candidates:
        if all((folder / p).is_file() for p in ('catalog.json', 'character.json')):
            return folder
    return None


def _json(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('Oversized motion catalog')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _clip(folder, row, names, defaults):
    # Little-endian float32 translation, XYZW rotation and scale per local joint.
    key, count, nodes = row['id'], int(row['frames']), row['nodes']
    duration = (count - 1) / (float(row['fps']) * float(row.get('speed', 1.)))
    if (not isinstance(key, str) or not key.isalnum() or len(key) > 64
            or not 2 <= count <= 480 or not 1 <= len(nodes) <= 512
            or not 0.01 <= duration <= 20.):
        raise ValueError('Invalid motion track')
    expected = count * len(nodes) * 40
    with gzip.open(folder / 'clips' / (key + '.bin.gz'), 'rb') as stream:
        raw = stream.read(expected + 1)
    if len(raw) != expected:
        raise ValueError('Incorrect motion track size')
    samples = np.frombuffer(raw, '<f4').reshape(count, len(nodes), 10)
    indices = {name: i for i, name in enumerate(nodes)}
    if not all(name in indices for name in names[:2]):
        raise ValueError('Missing trajectory or root')
    tracks = np.broadcast_to(defaults, (count, *defaults.shape)).copy()
    dst, src = zip(*((i, indices[n]) for i, n in enumerate(names) if n in indices))
    tracks[:, dst] = samples[:, src]
    if (not np.isfinite(tracks).all() or np.max(np.abs(tracks)) > 100.
            or tracks[:, :, 7:].min() < .01 or tracks[:, :, 7:].max() > 5.):
        raise ValueError('Invalid motion values')
    # The controller supplies horizontal movement. Stop animations carry an
    # equal and opposite displacement on the pelvis which also needs removing.
    if np.abs(tracks[:, 1, 2]).max() > .75:
        tracks[:, 1, 2] += tracks[:, 0, 2]
    tracks[:, 0, (0, 2)] = 0.
    _normalize(tracks[:, :, 3:7])
    return duration, tracks


def _normalize(q):
    lengths = np.linalg.norm(q, axis=-1, keepdims=True)
    if lengths.min() < 1e-5:
        raise ValueError('Invalid joint rotation')
    q /= lengths
    # Adjacent quaternion keys need the same hemisphere for smooth interpolation.
    dots = np.sum(q[1:] * q[:-1], axis=-1)
    q[1:] *= np.where(dots < 0., -1., 1.).cumprod(0)[:, :, None]


def _mix(a, b, amount):
    b = b.copy()
    dot = np.sum(a[:, :, 3:7] * b[:, :, 3:7], axis=-1)
    b[:, :, 3:7] *= np.where(dot < 0., -1., 1.)[:, :, None]
    out = a + (b - a) * amount
    _normalize(out[:, :, 3:7])
    return out


def _cyclic(name):
    return not name.startswith(('Land', 'Jump')) and not name.endswith('Stop')


def _close_loop(tracks):
    # Source loops sometimes carry a few frames of a different foot pose
    # across their seam. Bridge only the mismatched joint channels.
    radius = min(3, (len(tracks)-1) // 2)
    if radius > 1:
        t = np.linspace(0., 1., 2*radius+1, dtype=np.float32)[1:-1, None, None]
        bridge = _mix(tracks[[-1-radius]], tracks[[radius]], t)
        edge = np.arange(1-radius, radius) % (len(tracks)-1)
        for _, s, _ in _CHANNELS:
            select = np.abs(tracks[0, :, s] - tracks[-1, :, s]).max(axis=-1) > 1e-3
            tracks[np.ix_(edge, select) + (s,)] = bridge[:, select, s]
    tracks[-1] = tracks[0]
    _normalize(tracks[:, :, 3:7])


def _poses(parents, tracks):
    """Local TRS to world-space row matrices, batched across keyframes."""
    mats = np.zeros((*tracks.shape[:2], 4, 4), dtype=np.float64)
    x, y, z, w = np.moveaxis(tracks[:, :, 3:7], -1, 0)
    mats[:, :, :3, :3] = np.stack((
        1-2*(y*y+z*z), 2*(x*y+z*w), 2*(x*z-y*w),
        2*(x*y-z*w), 1-2*(x*x+z*z), 2*(y*z+x*w),
        2*(x*z+y*w), 2*(y*z-x*w), 1-2*(x*x+y*y)
    ), axis=-1).reshape(*tracks.shape[:2], 3, 3) * tracks[:, :, 7:, None]
    mats[:, :, 3, :3] = tracks[:, :, :3]
    mats[:, :, 3, 3] = 1.
    for i, parent in enumerate(parents):
        if parent >= 0:
            mats[:, i] = mats[:, i] @ mats[:, parent]
    return mats


def _skin(avatar):
    from . import walk_avatar, walk_appearance
    root = walk_appearance.hd_source(avatar.race)[0] if avatar.textured else walk_avatar._RES
    with np.load(root / 'pilot_references' / (avatar.race + '.skin.npz'), allow_pickle=False) as data:
        names, parents = data['names'].tolist(), data['parents']
        bones, weights, points = data['joint_indices'], data['weights'], data['joint_points']
    return compact(names, parents, bones, weights, points)


def compact(names, parents, bones, weights, points):
    if weights.shape[1] > 4:
        rows = np.arange(len(bones))[:, None]
        top = weights.argsort(axis=1)[:, -4:]
        bones, weights, points = bones[rows, top], weights[rows, top], points[rows, top]
        weights /= weights.sum(axis=1, keepdims=True)
    # Drop helper joints without skin contributions, retaining the entire
    # parent chain of each bone and both jetpack emission anchors.
    keep = set(np.unique(bones[weights > 0.]))
    keep.update(names.index(n) for n in _JETS)
    for i in reversed(range(len(names))):
        if i in keep and parents[i] >= 0:
            keep.add(parents[i])
    indices = sorted(keep)
    remap = np.zeros(len(names), np.int32)
    remap[indices] = np.arange(len(indices))
    parents = np.where(parents[indices] < 0, -1, remap[parents[indices]])
    asset = dict(weights=weights, joint_indices=remap[bones], joint_points=points)
    return [names[i] for i in indices], parents, asset


def _motions(folder, names, *, include=None):
    rows = {row['native']: row for row in _json(folder / 'catalog.json')}
    bones = {bone['name']: bone for bone in _json(folder / 'character.json')['bones']}
    defaults = np.asarray([bones[n]['p'] + bones[n]['q'] + bones[n]['s'] for n in names], np.float32)
    clips = {}
    for name, suffix in _CLIPS.items():
        if include is not None and name not in include:
            continue
        row = rows.get('0H_' + suffix)
        if row:
            clips[name] = _clip(folder, row, names, defaults)
            if _cyclic(name):
                _close_loop(clips[name][1])
    if not all(name in clips for name in ('Idle', 'Walk', 'Jog', 'Sprint', 'Jet', 'Fall')):
        raise ValueError('Incomplete locomotion catalog')
    for side in ('Left', 'Right', 'Back'):
        if 'Jet' + side not in clips:
            continue
        duration, lateral = clips['Jet' + side]
        if side != 'Back' and 'JetFullBack' in clips:
            reverse = clips['JetFullBack'][1]
            if len(reverse) == len(lateral):
                clips['JetBack' + side] = duration, _mix(lateral, reverse, .5)
        # Some catalogs repeat forward ignition for each direction. Carry
        # its initial impulse into the requested direction before looping.
        if 'Jump' + side in clips and 'JumpForward' in clips:
            dt, launch = clips['Jump' + side]
            forward = clips['JumpForward'][1]
            shared = min(len(launch), len(forward))
            if np.allclose(launch[:shared], forward[:shared]):
                t = np.linspace(0., 1., len(launch), dtype=np.float32)[:, None, None]
                target = lateral[np.arange(1-len(launch), 1) % (len(lateral)-1)]
                clips['Jump' + side] = dt, _mix(launch, target, t*t*(3.-2.*t))
    return clips


def _ground(parents, asset, clips, points):
    # Probe both soles to compensate for different boot thicknesses. Leave
    # suspended strides and the authored stair/grade poses intact.
    samples = np.flatnonzero(points[:, 1] < points[:, 1].min() + .16)
    samples = samples[::max(1, len(samples) // 384)]
    probes = asset['joint_points'][samples] * asset['weights'][samples, :, None]
    indices = asset['joint_indices'][samples]
    for name, (_, tracks) in clips.items():
        if name in ('Uphill', 'Downhill', 'WalkUphill'):
            continue
        y = _poses(parents, tracks)[:, :, :, 1]
        lowest = np.einsum('vkc,fvkc->fv', probes, y[:, indices]).min(axis=1)
        lift = np.maximum(0., points[:, 1].min() - lowest)
        # Smooth correction before and after foot contact without losing
        # clearance at the deepest frame. Cyclic clips wrap at their seam.
        cyclic = _cyclic(name)
        padded = np.pad(lift[:-1] if cyclic else lift, (4, 5), 'wrap' if cyclic else 'edge')
        lift = np.maximum.reduce([padded[i:i+len(lift)] * (1. - abs(i-4) / 5.) for i in range(9)])
        tracks[:, 0, 1] += lift
