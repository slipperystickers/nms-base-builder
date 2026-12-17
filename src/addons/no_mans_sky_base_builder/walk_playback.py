"""Sample local motion tracks in Blender without creating scene objects or actions."""
import math
import zlib

import numpy as np
from mathutils import Vector

from . import walk_tracks as tracks
from .pilot_math import skinning

_DIRECTIONS = ('Jog', 'ForwardRight', 'Right', 'BackRight', 'Back',
               'BackLeft', 'Left', 'ForwardLeft')
_GROUND = frozenset((*_DIRECTIONS, 'Walk', 'Sprint'))
_AIR = ('JetForward', 'JetForwardRight', 'JetRight', 'JetBackRight',
        'JetFullBack', 'JetBackLeft', 'JetLeft', 'JetForwardLeft')
_INCLUDE = _GROUND | {'Idle', 'Fall', 'Jump', 'JumpForward', 'JumpBack', 'JumpLeft',
                      'JumpRight', 'Jet', 'JetLeft', 'JetRight', 'JetBack', 'JetFullBack',
                      'JetForward', 'JetFullForward', 'JetForwardLeft', 'JetForwardRight'}
# Native row vectors are Y up and face -Z. Blender previews face +Y.
_BASIS = np.array(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)), np.float32)


def load(asset, height):
    try:
        folder = tracks.find_pack()
        if folder:
            return Playback(folder, asset, height)
    except (OSError, ValueError, EOFError, IndexError, TypeError, KeyError,
            AttributeError, ArithmeticError, zlib.error, np.linalg.LinAlgError) as exc:
        print(f'BBE Walk using built-in motion ({type(exc).__name__})')
    return None


def _blend(a, b, t):
    # Interpolate local rotations on the shorter arc, never interpolate
    # skin matrices. This keeps limbs rigid even through a reversal.
    q = slice(3, 7)
    result = a + (b - a) * t
    flip = (a[:, q] * b[:, q]).sum(axis=1) < 0.
    result[flip, q] -= 2. * t * b[flip, q]
    result[:, q] /= np.linalg.norm(result[:, q], axis=1, keepdims=True)
    return result


class Playback:
    def __init__(self, folder, asset, height):
        names, self.parents, skin = tracks.compact(
            asset['names'].tolist(), asset['parents'], asset['joint_indices'],
            asset['weights'], asset['joint_points'])
        if len(names) > 256:
            raise ValueError('Pose exceeds the portable uniform buffer size')
        self.clips = tracks._motions(folder, names, include=_INCLUDE)
        self.jets = [names.index(name) for name in tracks._JETS]
        rest = self.clips['Idle'][1][0]
        points = skinning.skin(skin, tracks._poses(self.parents, rest[None])[0])
        tracks._ground(self.parents, skin, self.clips, points)
        bottom = points[:, 1].min()
        scale = height / np.ptp(points[:, 1])
        points[:, 1] -= bottom
        self.points = skinning.blender_coordinates(points * scale).astype(np.float32)
        self.weights = skin['weights'].astype(np.float32)
        self.joints = skin['joint_indices'].astype(np.float32)
        self.offset = {}
        ankle = names.index('player01_l_leg_AnkleSHJnt')
        for name, (_, data) in self.clips.items():
            data[:, 0, 1] -= bottom
            data[:, :, :3] *= scale
            if name in _GROUND:
                # The side and reverse loops start on different feet. Match
                # the centre of the swing before crossfading between them.
                y = tracks._poses(self.parents, data[:-1])[:, ankle, 3, 1]
                self.offset[name] = (-np.angle(np.fft.rfft(y)[1]) / math.tau - .65) % 1.
        self.current = 'Idle'
        self.phase = self.elapsed = self.fade = 0.
        self.previous = None
        self.pose = rest.copy()
        self.world = tracks._poses(self.parents, rest[None])[0] @ _BASIS
        self.inverse = np.linalg.inv(self.world)
        self.palette = np.ascontiguousarray(self.inverse @ self.world, dtype=np.float32)

    def _choose(self, speed, grounded, jetpack, vertical, side, backwards):
        lateral = min(1., max(-1., side / max(speed, .001)))
        angle = math.asin(lateral)
        if backwards:
            angle = math.pi - angle
        index = round(angle * 4 / math.pi) % 8
        if not grounded:
            if jetpack:
                if speed < .5:
                    return 'Jet'
                key = 'JetFullForward' if index == 0 and speed > 4.65 else _AIR[index]
                return key if key in self.clips else 'Jet'
            if vertical <= 0.:
                return 'Fall'
            if speed < .5:
                return 'Jump'
            return ('JumpForward', 'JumpRight', 'JumpBack', 'JumpLeft')[round(index / 2) % 4]
        if speed < .12:
            return 'Idle'
        if index:
            return _DIRECTIONS[index]
        if speed < (2.85 if self.current == 'Walk' else 2.55):
            return 'Walk'
        return 'Sprint' if speed > (5.25 if self.current == 'Sprint' else 5.65) else 'Jog'

    def update(self, dt, speed, grounded, jetpack, vertical, lateral, backwards):
        name = self._choose(speed, grounded, jetpack, vertical, lateral, backwards)
        if name not in self.clips:
            name = 'Jog' if grounded else 'Jet'
        if name != self.current:
            if name in _GROUND and self.current not in _GROUND:
                self.phase = 0.
            self.previous = self.pose
            self.elapsed = self.fade = 0.
            self.current = name
        duration, data = self.clips[name]
        self.elapsed += dt
        if name in _GROUND:
            nominal = (2. if name == 'Walk' else 8. if name == 'Sprint' else
                       2.15 if name.startswith('Back') else 4.4)
            self.phase = (self.phase + dt / duration * min(1.18, speed / nominal)) % 1.
            phase = (self.phase + self.offset[name]) % 1.
        elif name.startswith('Jump'):
            phase = min(1., self.elapsed / duration)
        else:
            phase = (self.elapsed / duration) % 1.
        frame = phase * (len(data) - 1)
        i = min(int(frame), len(data) - 2)
        self.pose = _blend(data[i], data[i + 1], frame - i)
        if self.previous is not None:
            self.fade += dt / (.14 if grounded else .105)
            if self.fade < 1.:
                t = self.fade
                self.pose = _blend(self.previous, self.pose, t*t*(3.-2.*t))
            else:
                self.previous = None
        self.world = tracks._poses(self.parents, self.pose[None])[0] @ _BASIS
        self.palette[:] = self.inverse @ self.world

    def nozzles(self, frame):
        return tuple(frame @ (Vector(self.world[i, 3, :3]) - Vector((0., 0., .08))) for i in self.jets)
