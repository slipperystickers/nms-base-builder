"""Palette and material rules for the BBE HD armoured walk preset.

The supplied greyscale assets retain metal/gloss/emission, but no separate
paint index. Use the panel layout of these specific UV sheets to separate
painted insets from the neutral metal edges and unpainted fabric.
"""
import numpy as np


def visible_faces(race, triangles, surface_uv, grid):
    """Suppress the second, lower torso alternative baked into the HD reference."""
    keep = np.ones(len(triangles), dtype=bool)
    if race != 'ASTRO_ARMOURED' or surface_uv is None:
        return keep
    # The two armour variants include their own identical light islands.
    # Verify the complete two sets of UV triangles before discarding either.
    tile = surface_uv[:, 2] + grid * surface_uv[:, 3]
    chest = np.flatnonzero(tile[triangles[:, 0]] == 1)
    if len(chest) == 2 * 13142:
        upper, lower = np.split(chest, 2)

        def signature(faces):
            uv = surface_uv[triangles[faces], :2].reshape(len(faces), 6)
            return uv[np.lexsort(uv.T)]

        if np.array_equal(signature(upper), signature(lower)):
            keep[lower] = False
    return keep


def light_colour(region, colours):
    """Return linear RGB for the powered suit markings."""
    key = 'Alternative2' if region == 'Backpack' else 'Alternative1'
    colour = colours.get((region, key), colours.get((region, 'Alternative1'), (1., 1., 1.)))
    return (np.asarray(colour, np.float32) / max(.1, max(colour))) ** 3.1


def _ramp(value, low, high):
    return np.clip((value - low) / (high - low), 0., 1.)


def _panel_weights(region, value):
    # Top-left UV convention, independent of texture resolution. The Swarm
    # helmet and Diving suit use different locations for their inlaid metal.
    h, w = value.shape
    x = (np.arange(w, dtype=np.float32)[None, :] + .5) / w
    y = (np.arange(h, dtype=np.float32)[:, None] + .5) / h
    primary = _ramp(value, 15., 58.)
    accent = 0.
    if region == 'Head':
        # Side plates sit below the crest and above the circular ear cutout.
        plate = (y > .47) & (y < .82) & (x < .758)
        primary = _ramp(value, 45., 92.) * plate
        crest = (y < .219) | ((x > .24) & (x < .79) & (y > .306) & (y < .467))
        accent = _ramp(value, 49., 89.) * ~plate * np.where(crest, .84, .32).astype(np.float32)
    elif region == 'Chest_Armour':
        shoulder = (x > .678) & (x < .897) & (y > .626) & (y < .732)
        inset = (x < .42) & (y > .36) & (x + .28*y > .514)
        accent = _ramp(value, 125., 165.) * (shoulder | inset)
    elif region == 'Legs':
        band = (x > .34 + .056*np.exp(-((y-.675)/.08)**2)) & (x < .69) & (y > .18) & (y < .75)
        accent = _ramp(value, 49., 80.) * band * (1. - _ramp(value, 134., 172.))
    elif region == 'Feet':
        shin = (x < .43) & (y > .38) & (y < .65)
        fins = (x > .705) & (x < .944) & (y > .47) & (y < .84)
        accent = _ramp(value, 28., 57.) * (shin | fins) * (1. - _ramp(value, 130., 155.))
    elif region in ('Hands', 'Torso'):
        accent = _ramp(value, 66., 115.) * (1. - _ramp(value, 175., 210.))
        if region == 'Torso':
            accent *= .68
    elif region == 'Backpack':
        accent = .45 * _ramp(value, 137., 166.)
    return primary, accent


def emission_mask(region, mask_rgba):
    light = mask_rgba[:, :, 2]
    if region == 'Backpack':
        # The little floating projector uses a separate animated flame strip
        # on the same sheet. At rest only the diamond and inlaid lines glow.
        h, w = light.shape
        light = light.copy()
        light[int(.405*h):int(.48*h), int(.924*w):int(.943*w)] = 0
    return light


def paint(race, region, source_rgba, mask_rgba, colours):
    """Bake the current palette into the source shading. Both inputs are top-down."""
    primary = colours.get((region, 'Primary'))
    if race != 'ASTRO_ARMOURED' or not primary:
        return source_rgba[:, :, :3]
    accent = np.asarray(colours.get((region, 'Alternative1'), primary), np.float32)
    base = np.asarray(primary, np.float32)
    value = source_rgba[:, :, :3].mean(axis=2, dtype=np.float32)
    body, trim = _panel_weights(region, value)
    fabric = value * .58
    finish = np.empty(source_rgba.shape[:2] + (3,), np.uint8)
    emission = emission_mask(region, mask_rgba).astype(np.float32) / 255.
    light = light_colour(region, colours) ** (1. / 2.2)
    # Preserve the original etched seams, dirt and silver wear on each panel.
    metal = _ramp(value, 145., 202.) if region in ('Chest_Armour', 'Legs', 'Feet') else 0.
    paint_detail = np.minimum(255., value * 2.45 + 39. if region == 'Feet' else value * 1.55 + 15.)
    for channel in range(3):
        shell = value * (.35 + 1.46*base[channel])
        shell = fabric + body * (shell - fabric)
        shell = shell + metal * (value - shell)
        colour = paint_detail * (.09 + 1.14*accent[channel]**2)
        result = shell + trim * (colour - shell)
        result += emission * (light[channel] * 165. - result)
        finish[:, :, channel] = np.clip(result, 0, 255)
    return finish
