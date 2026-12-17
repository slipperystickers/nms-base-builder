"""Exercise Blender's local pack playback when available, and offline fallback."""
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA

avatar = module('walk_avatar')
tracks = module('walk_tracks')
suits = module('walk_appearance')
refs = module('character_references')


def check(race):
    model = avatar.Avatar(race, local_motion=True, atlas=False)
    p = model.playback
    assert p is not None and len(p.palette) <= 256
    assert p.points[:, 2].min() > -.001
    assert abs(p.points[:, 2].max() - model.height) < .001
    assert all(nozzle.y < 0. for nozzle in p.nozzles(Matrix.Identity(4)))
    assert np.allclose(p.palette, np.eye(4), atol=1e-5)
    probes = np.nonzero(p.points[:, 2] <= .16)[0][::4]
    coords = np.c_[p.points[probes], np.ones(len(probes))]
    weights = p.weights[probes]
    ids = p.joints[probes].astype(int)
    def sole():
        return np.einsum('nk,nc,nkc->n', weights, coords, p.palette[ids, :, 2]).min()
    samples = []
    for key, speed, lateral, reverse in [
            ('Walk', 2., 0., False), ('Jog', 4.4, 0., False), ('Sprint', 8., 0., False),
            ('Left', 4.4, -4.4, False), ('Right', 4.4, 4.4, False),
            ('ForwardRight', 4.4, 3.1, False), ('Back', 2.15, 0., True), ('Idle', 0., 0., False)]:
        soles = []
        for i in range(80):
            start = time.perf_counter()
            model.update(1/60, speed, True, lateral=lateral, backwards=reverse)
            samples.append((time.perf_counter() - start)*1000)
            assert p.current == key, (p.current, key)
            assert np.isfinite(p.palette).all()
            if i >= 10:
                soles.append(sole())
        assert min(soles) > -.04 and min(soles) < .045, (race, key, min(soles), max(soles))
    for key, thrust, vertical, lateral in [
            ('JumpForward', False, 2., 0.), ('JetFullForward', True, 4., 0.),
            ('JetRight', True, 3., 5.), ('Fall', False, -4., 0.)]:
        for i in range(16):
            model.update(1/60, 5., False, jetpack=thrust, vertical=vertical, lateral=lateral)
        assert p.current == key, (p.current, key)
        assert np.isfinite(p.palette).all()
    model.update(1/60, 0., True)
    assert p.current == 'Idle'
    print('BENCH', race, 'HD' if model.textured else 'light', len(p.parents), 'joints',
          'median pose ms', round(float(np.median(samples)), 3), flush=True)
    model.close()
    assert model.playback is None


before = {obj.as_pointer() for obj in bpy.data.objects}
if suits.hd_source('ASTRO_ARMOURED'):
    model = avatar.Avatar('ASTRO_ARMOURED', local_motion=True)
    assert model.textured, 'Walk must initialize the bundled decoder before the asset browser opens'
    model.close()
    print('PASS independently decoded the installed Character Pack')
with patch.dict(os.environ, BBE_MOTION_PACK=str(QA/'tmp'/'missing-pack')):
    model = avatar.Avatar('ASTRO_DEFAULT', local_motion=True, atlas=False)
    assert model.playback is None
    model.update(1/60, 4.4, True)
    model.close()
    print('PASS missing pack uses built-in motion')
with patch.object(tracks, 'find_pack', return_value=None), patch.object(suits, 'hd_source', return_value=None):
    for race, label in refs.RACES:
        model = avatar.Avatar(race, local_motion=True, atlas=False)
        assert model.playback is None and model.cycles and not model.textured
        poses = []
        for key, speed, side, back, air, boost, up in [
                ('Walk', 2., 0., False, False, False, 0.),
                ('Jog', 4.4, 0., False, False, False, 0.),
                ('Sprint', 8., 0., False, False, False, 0.),
                ('Left', 4.4, -4.4, False, False, False, 0.),
                ('Back', 2., 0., True, False, False, 0.),
                ('JumpForward', 3., 0., False, True, False, 2.),
                ('JetRight', 4., 4., False, True, True, 3.),
                ('Fall', 3., 0., False, True, False, -2.),
                ('Idle', 0., 0., False, False, False, 0.)]:
            for i in range(20):
                model.update(1/60, speed, not air, lateral=side, backwards=back,
                             jetpack=boost, vertical=up)
            assert model.cycles.current == key, (race, key, model.cycles.current)
            pose = np.array(model._pose_matrices)
            assert np.isfinite(pose).all() and (not poses or not np.allclose(poses[-1], pose))
            poses.append(pose)
        model.close()
    print('PASS bundled cycles on all presets without external motion or HD assets')
if tracks.find_pack():
    for race, label in refs.RACES:
        check(race)
    with patch.object(suits, 'hd_source', return_value=None):
        check('ASTRO_ARMOURED')
    print('PASS tracked motion, grounded soles, turning, boost, landing and cleanup')
else:
    print('SKIP optional playback checks, no local pack')
assert {obj.as_pointer() for obj in bpy.data.objects} == before
