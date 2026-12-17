"""Read the selected BBE player's suit for a local walk preview.

Only seven mesh assemblies exist in the BBE packs. An unrepresented custom
outfit can still use its character family and its own suit palette.
"""
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path

import numpy as np

from . import character_references

_LABELS = dict(character_references.RACES)
# Part IDs used when BBE built each standing and skinned model. The order in
# the game record varies. A family match alone is not an outfit match.
_PARTS = {
    'ASTRO_DEFAULT': 'ASTRONAUT_BASE TORSO_ASTRO ARMOUR_ASTRO GLOVES_ASTRO LEGS_ASTRO BOOTS_ASTRO ASTRO_HEAD_0 BACKPACK_VANILL CAPE_NULL',
    'ASTRO_ARMOURED': 'ASTRONAUT_BASE HEAD_SWARM TORSO_SWARM ARMOUR_DIVING GLOVES_SWARM LEGS_DIVING BOOTS_DIVING BACKPACK_ATLAS CAPE_NULL',
    'KORVAX_DEFAULT': 'KORVAX_BASE GLOVES_VANILLA LEGS_VANILLA BOOTS_VANILLA TORSO_VANILLA ARMOUR_ASTRO KORVAX_HEAD_1 BACKPACK_VANILL CAPE_NULL',
    'GEK_DEFAULT': 'GEK_BASE TORSO_GEK GLOVES_GEK LEGS_GEK BOOTS_GEK GEK_HEAD_1 ARMOUR_GEK BACKPACK_VANILL CAPE_NULL',
    'VYKEEN_DEFAULT': 'VYKEEN_BASE VYKEEN_HEAD_1 TORSO_VANILLA ARMOUR_VANILLA GLOVES_VANILLA LEGS_VANILLA BOOTS_VANILLA BACKPACK_VANILL CAPE_NULL',
    'FOURTH_DEFAULT': 'FOURTH_BASE FOURTH_HEAD_1 TORSO_FOURTH ARMOUR_FOURTH GLOVES_FOURTH LEGS_FOURTH BOOTS_FOURTH BACKPACK_VANILL CAPE_NULL',
    'BUI_DEFAULT': 'BUILDERS_BASE GLOVES_BUILDERS LEGS_BUILDERS BOOTS_BUILDERS HEAD_ASTBOT1 TORSO_BUILDERS ARMOUR_BUI4 BUI_HCLOTH_3 CAPE_NULL BACKPACK_VANILL',
}
_PARTS = {key: frozenset(value.split()) for key, value in _PARTS.items()}


@dataclass(frozen=True)
class Appearance:
    race: str
    matched: bool
    colours: dict

    @property
    def label(self):
        return ('My suit' if self.matched else 'My colours') + ' · ' + _LABELS[self.race]


def from_record(record):
    """Resolve a translated player customisation entry. No save is retained."""
    preset = str(record.get('SelectedPreset', '')).lstrip('^')
    custom = record.get('CustomData') or {}
    parts = {v.lstrip('^') for v in custom.get('DescriptorGroups', ()) if isinstance(v, str)}
    if preset:
        # Presets override any previous custom suit details left in the record.
        return Appearance(preset, True, {}) if preset in _PARTS else None
    family = {s for s in parts if s.endswith('_BASE')}
    if len(family) != 1:
        return None
    candidates = [race for race, descriptors in _PARTS.items() if family <= descriptors]
    if not candidates:
        return None
    race = max(candidates, key=lambda r: len(parts & _PARTS[r]))
    colours = {}
    for item in custom.get('Colours', ()):
        if not isinstance(item, dict):
            continue
        palette, rgba = item.get('Palette'), item.get('Colour')
        if not isinstance(palette, dict) or not isinstance(rgba, list) or len(rgba) < 3:
            continue
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in rgba[:3]):
            continue
        area = str(palette.get('Palette', '')).removeprefix('Custom_')
        key = palette.get('ColourAlt')
        if key in ('Primary', 'Alternative1', 'Alternative2'):
            colours[area, key] = tuple(min(1., max(0., v)) for v in rgba[:3])
    return Appearance(race, parts == _PARTS[race], colours)


def _slot(context):
    data = getattr(context.scene, 'nms_save_data', None)
    if data and data.check_plugin_enabled and data.save_data_loaded:
        slot = data.get_current_slot_data()
        if slot and str(slot['slot']) == data.nms_save_slot:
            account = Path(data.nms_account_selected)
            if slot['saves'] and all(Path(p).parent == account for p in slot['saves']):
                return slot
    return None


def status(context):
    return ('No supported player suit in this slot' if _slot(context)
            else 'Choose a save slot in I/O to use your suit')


def selected(context):
    """Read only the last save point of the slot already selected in BBE."""
    try:
        slot = _slot(context)
        if not slot:
            return None
        from .save_editor import save_editor_utils, ship_core as core
        save = save_editor_utils.get_save_file(slot['saves'])
        root = save.load()
        player = core.player(root, core.get(root, 'ActiveContext', 'Main'))
        records = core.get(player, 'CharacterCustomisationData', [])
        if isinstance(records, list) and records and isinstance(records[0], dict):
            return from_record(core.translate(records[0]))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, ImportError):
        # A file can disappear or be rewritten while the game is running.
        # Never fall through to a different slot or expose account details.
        pass
    return None


def hd_source(race):
    from . import hd_library
    if race not in _PARTS:
        return None
    root = hd_library.characters_root()
    index = Path(__file__).parent/'resources'/'walk_skins'/(race+'.npz')
    if not root or not index.is_file():
        return None
    return root, index


def _pixels(path, size):
    # Qt is already part of BBE. Decode on CPU without adding Blender images,
    # materials, objects, library links or temporary scene data.
    from PySide6.QtGui import QImage
    if Path(path.name).suffix.lower() not in ('.webp','.png'):
        raise ValueError('Unexpected texture type')
    image = QImage(str(path))
    if image.isNull():
        raise ValueError('Missing character texture')
    rgba = image.scaled(size, size).convertToFormat(QImage.Format_RGBA8888)
    return np.frombuffer(rgba.constBits(), np.uint8).reshape(size, size, 4)[::-1].copy()


def texture_atlas(source, triangles, appearance, *, bake=True):
    """Return per-vertex UV and atlas tile, plus an RGBA8 diffuse atlas."""
    # Walk can be the first tool opened after installing the extension.
    # The asset browser may not have initialized the bundled image decoder.
    from . import qt_runtime
    qt_runtime.activate()
    root, index = source
    folder = root/'character_references'/'textures'
    with np.load(index, allow_pickle=False) as data:
        if str(data['topology']) != hashlib.sha256(triangles.tobytes()).hexdigest():
            raise ValueError('Character pack topology differs from the walk UV index')
        maps, uv, ids = data['maps'], data['uv'], data['material']
    side = math.ceil(math.sqrt(len(maps)))
    texcoord = np.column_stack((uv, ids % side, ids // side)).astype(np.float32)
    if not bake:
        # The external exporter bakes the full-size maps directly. Skip the redundant small
        # atlas but still detect a missing library before choosing the HD rig.
        from PySide6.QtGui import QImageReader
        for entry in maps:
            for filename in entry[1:]:
                if filename and (Path(filename).name != filename or
                                 not QImageReader(str(folder/filename)).canRead()):
                    raise ValueError('Missing character map')
        return texcoord, None, side
    size = 384 if side <= 4 else 256
    atlas = np.zeros((side*size, side*size, 4), dtype=np.uint8)
    colours = appearance.colours if appearance else {}
    for i, (region, diffuse, original, mask) in enumerate(maps):
        if not diffuse:
            continue
        if any(f and Path(f).name != f for f in (diffuse, original, mask)):
            raise ValueError('Invalid BBE texture index')
        primary = colours.get((region,'Primary'))
        alpha = 255
        if primary and mask and appearance.race == 'ASTRO_ARMOURED':
            from . import suit_finish
            # The atlas is bottom-up, while the shared material rules use
            # the same top-down UV layout as the original texture files.
            tile = _pixels(folder/original, size)
            channels = _pixels(folder/mask, size)
            tile[::-1, :, :3] = suit_finish.paint(
                appearance.race, region, tile[::-1], channels[::-1], colours)
            if region in ('Head', 'Chest_Armour', 'Legs', 'Feet', 'Backpack'):
                # Zero denotes a missing map. Pack the self-lit markings in
                # the upper half of alpha so the shader needs no extra atlas.
                alpha = 255 - suit_finish.emission_mask(region, channels[::-1])[::-1] // 2
        elif primary and mask:
            # Other presets retain their previous two-colour mapping.
            secondary = colours.get((region,'Alternative1'), primary)
            select = _pixels(folder/mask, size)[:,:,2:3].astype(np.float32) / 255.
            tint = (1.-select)*np.asarray(primary,np.float32) + select*np.asarray(secondary,np.float32)
            tile = _pixels(folder/original, size)
            tile[:,:,:3] = np.minimum(tile[:,:,:3] * (.35 + 1.9*tint), 255)
        else:
            tile = _pixels(folder/diffuse, size)
        tile[:,:,3] = alpha
        y, x = divmod(i, side)
        atlas[y*size:(y+1)*size, x*size:(x+1)*size] = tile
    return texcoord, atlas, side
