"""Articulated walk preview. Run with --background --factory-startup."""
from pathlib import Path
import sys
from types import ModuleType

import bpy
from mathutils import Vector
import numpy as np


# Use the production resources and relative imports without enabling the add-on.
package = ModuleType('walk_avatar_test')
package.__path__ = [str(Path(__file__).resolve().parents[2] / 'src/addons/no_mans_sky_base_builder')]
sys.modules[package.__name__] = package
from walk_avatar_test import character_references, walk_avatar


def skin(avatar, mask=None):
    """Mirror the four-weight vertex shader for headless measurements."""
    attrs = avatar._attributes
    matrices = np.asarray([avatar._model @ m @ rest
                           for m, rest in zip(avatar._pose_matrices, avatar._inverse_bind)])
    ids = attrs['joints'].astype(int)
    pos = np.c_[attrs['pos'], np.ones(len(ids))]
    weights = attrs['weights']
    if mask is not None:
        pos, ids, weights = pos[mask], ids[mask], weights[mask]
    return np.einsum('nikl,nl,ni->nk', matrices[ids], pos, weights)[:, :3]


def scene_ids():
    return {block.as_pointer() for group in (bpy.data.objects, bpy.data.meshes, bpy.data.materials,
                                              bpy.data.images, bpy.data.libraries, bpy.data.actions)
            for block in group}


before = scene_ids()
for race, _ in character_references.RACES:
    avatar = walk_avatar.Avatar(race)
    points = skin(avatar)
    np.testing.assert_allclose(points[:, 2].min(), 0., atol=1e-5)
    np.testing.assert_allclose(points[:, 2].max(), avatar.height, atol=1e-5)
    assert np.isfinite(points).all()
    assert avatar._triangles.min() >= 0 and avatar._triangles.max() < len(points)
    assert 1.35 < avatar.height < 2.2
    origin = Vector((1., -4., .1))
    ports = avatar.nozzles(origin, Vector((0., 1., 0.)))
    assert len(ports) == 2 and all(v.y < origin.y and v.z > origin.z for v in ports)
    assert (ports[0]-ports[1]).length > .1
    # Feet can move laterally, but should not cross. One or both soles should
    # be supported while walking at a constant speed over level ground.
    bone = avatar._attributes['joints'][:, 0]
    boots = np.isin(bone, (walk_avatar._LEFT+2, walk_avatar._RIGHT+2))
    left = bone[boots] == walk_avatar._LEFT+2
    for speed, lateral in ((2.4, 0.), (5., 0.), (3., -3.), (2.4, 2.4), (-2.5, 0.)):
        lift = []
        for step in range(48):
            avatar.update(1/60, abs(speed), True, lateral=lateral, backwards=speed < 0.)
            feet = skin(avatar, boots)
            assert feet[left, 0].mean() > feet[~left, 0].mean()
            if step >= 10:
                assert -.01 < feet[:, 2].min() < .01, (race, speed, feet[:, 2].min())
                lift.append(feet[left, 2].min())
        assert np.ptp(lift) > .025, (race, speed, lift)
    for step in range(24):
        avatar.update(1/60, 3., False, jetpack=True, vertical=4., turn=1.)
    air = skin(avatar)
    assert np.isfinite(air).all() and air[:, 2].min() > .02 * avatar.height
    assert avatar.nozzles(origin, (1, 0, 0))[0].x < origin.x
    avatar.update(1/60, 0., False, vertical=-5.)
    avatar.update(1/60, 0., True)
    assert skin(avatar)[:, 2].min() < .025
    avatar.close()
    assert scene_ids() == before
    print('PASS', race, round(avatar.height, 3), 'metres, gait, jetpack, landing, no scene changes')
