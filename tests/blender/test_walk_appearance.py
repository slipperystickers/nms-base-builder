"""Walk suit selection and texture binding. Run in factory background Blender."""
from copy import deepcopy
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import patch

import bpy
import numpy as np

package = ModuleType('walk_suit_test')
package.__path__ = [str(Path(__file__).resolve().parents[2] / 'src/addons/no_mans_sky_base_builder')]
sys.modules[package.__name__] = package
from walk_suit_test import walk_appearance as suits, walk_avatar
from walk_suit_test.save_editor import ship_core, save_editor_utils


def context(slot, account):
    data = NS(check_plugin_enabled=True, save_data_loaded=True, nms_save_slot=slot,
              nms_account_selected=account,
              get_current_slot_data=lambda: {'slot': 1, 'saves': ['example/save.hg', 'example/save2.hg']})
    return NS(scene=NS(nms_save_data=data))


for race, parts in suits._PARTS.items():
    record = dict(SelectedPreset='^', CustomData=dict(DescriptorGroups=['^'+p for p in sorted(parts)]))
    appearance = suits.from_record(record)
    assert appearance.matched and appearance.race == race
    record['CustomData']['DescriptorGroups'].append('^EXTRA')
    assert not suits.from_record(record).matched

record = dict(SelectedPreset='^', CustomData=dict(
    DescriptorGroups=['^'+s for s in suits._PARTS['ASTRO_ARMOURED']],
    Colours=[dict(Palette=dict(Palette='Custom_Backpack', ColourAlt='Primary'), Colour=[.25,.4,.7,1])]))
sample = dict(ActiveContext='Season', ExpeditionContext=dict(
    PlayerStateData=dict(CharacterCustomisationData=[record])))
root = ship_core.translate(sample, english=False)
copy = deepcopy(root)
with patch.object(save_editor_utils, 'get_save_file', return_value=NS(load=lambda: root)) as reader:
    assert suits.selected(NS(scene=NS())) is None
    assert suits.selected(context('1', 'different-account')) is None
    assert suits.selected(context('2', 'example')) is None
    reader.assert_not_called()
    outfit = suits.selected(context('1', 'example'))
    reader.assert_called_once_with(['example/save.hg','example/save2.hg'])
    assert root == copy
    assert outfit.race == 'ASTRO_ARMOURED' and outfit.matched
    assert outfit.colours['Backpack','Primary'] == (.25,.4,.7)
    assert 'My suit' in outfit.label
print('PASS Walk suit selection, slot isolation and read-only palette lookup')

with patch.object(suits, 'hd_source', return_value=None):
    avatar = walk_avatar.Avatar(outfit.race, outfit)
    assert not avatar.textured
    assert np.any(np.all(np.isclose(avatar._attributes['colour'][:,:3], (.25,.4,.7)),axis=1))
    avatar.close()
print('PASS Lightweight saved-suit fallback')

try:
    from walk_suit_test import qt_runtime
    qt_runtime.activate()
    from PySide6.QtGui import QImage
except ImportError:
    print('SKIP Real texture decoding needs BBE PySide6')
else:
    before = len(bpy.data.images), len(bpy.data.meshes), len(bpy.data.materials)
    for race in suits._PARTS:
        if not suits.hd_source(race):
            print('SKIP Character pack unavailable')
            break
        avatar = walk_avatar.Avatar(race, outfit)
        assert avatar.textured and avatar._atlas.max() == 255
        assert len(avatar._attributes['surfaceUV']) == len(avatar._attributes['pos'])
        assert np.all(np.isfinite(avatar._attributes['surfaceUV']))
        assert before == (len(bpy.data.images), len(bpy.data.meshes), len(bpy.data.materials))
        avatar.close()
        assert avatar._atlas is None
        print('PASS HD textures', race)
