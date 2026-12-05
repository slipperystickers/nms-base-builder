"""Run with BBE_SELECTION_PHASE=write/read in separate isolated Blender processes."""
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy
bpy.context.preferences.use_preferences_save = False
sys.path.insert(0, str(Path(__file__).parent))
from test_support import module, report, QA

manager = module('save_editor.save_manager')
memory = module('settings_memory')
cls = manager.SaveManager
util = manager.save_editor_utils
data = bpy.context.scene.nms_save_data
phase = os.environ.get('BBE_SELECTION_PHASE', 'read')
assert manager.selection_file().resolve().is_relative_to(Path(os.environ['BLENDER_USER_RESOURCES']).resolve())
accounts = [('Default', 'Select Account', ''), ('qa-other', 'Other Account', ''),
            ('qa-player', 'Remembered Account', '')]
slots = [dict(slot=2, save_name='Other slot', saves=['fixture-other']),
         dict(slot=5, save_name='Remembered slot', saves=['fixture-selected'])]
base = SimpleNamespace(base_type=util.BaseType.CORVETTE, base_name='Test Corvette',
                       base_index=0, save_context='Main', parts_count=8,
                       user_data=0, galactic_address='123', save_slot=['fixture-selected'], issues=[])
catalog = dict(total_parts_count=8, corvettes=[base], bases=[], space=[], spacestation=[], external=[])
stack = ExitStack()
stack.enter_context(patch.object(manager.save_editor_dependencies, 'installDependencies'))
stack.enter_context(patch.object(cls, 'validate_save_folder', return_value=True))
account_mock = stack.enter_context(patch.object(cls, 'get_accounts_enum_list', return_value=accounts))
slot_mock = stack.enter_context(patch.object(util, 'get_save_slots_list', return_value=slots))
extract = stack.enter_context(patch.object(util, 'extract_bases_list_from_save', return_value=catalog))

if phase == 'write':
    memory.restore()
    data.check_plugin_enabled = True
    data.nms_account_selected = 'qa-player'
    data.nms_save_slot = '5'
    data.nms_base_index = '0'
    memory.flush()
    saved = manager.remembered_selection()
    assert saved == dict(version=1, account='qa-player', slot='5'), saved
    assert data.has_selected_base()
    report('save_selection_write', dict(immediate_persistence=True, selected_build_not_stored=True))
else:
    # Reorder discovery to prove identifiers, not transient enum ordinals, survive.
    account_mock.return_value = [accounts[0], accounts[2], accounts[1]]
    slot_mock.return_value = list(reversed(slots))
    assert not data.check_plugin_enabled
    memory.restore()  # The same function invoked by the startup timer.
    assert data.check_plugin_enabled
    assert data.nms_account_selected == 'qa-player'
    assert data.nms_save_slot == '5'
    assert data.is_base_data_loaded()
    assert data.nms_base_index == 'Default' and not data.has_selected_base()
    extract.assert_called_with(['fixture-selected'])
    original = manager.selection_file().read_bytes()
    if phase == 'read':
        # Opening a project retains the current session's exact selected build.
        data.nms_base_index = '0'
        manager.capture_before_load()
        manager.restore_after_load()
        assert data.nms_base_index == '0' and data.has_selected_base()
        # A fresh session ignores any project-stored destination and uses local defaults.
        manager.restore_selection(data, bpy.context)
        assert data.nms_base_index == 'Default'
        # Missing accounts/slots never fall back to the first available entry.
        account_mock.return_value = accounts[:2]
        manager.restore_selection(data, bpy.context)
        assert data.nms_account_selected == 'Default' and not data.is_base_data_loaded()
        assert 'account is unavailable' in data.session_status
        account_mock.return_value = accounts
        slot_mock.return_value = slots[:1]
        manager.restore_selection(data, bpy.context)
        assert data.nms_account_selected == 'qa-player' and data.nms_save_slot == 'Default'
        assert not data.has_selected_base() and 'slot is unavailable' in data.session_status
        assert manager.selection_file().read_bytes() == original
        slot_mock.return_value = slots
        extract.side_effect = OSError('fixture temporarily unreadable')
        manager.restore_selection(data, bpy.context)
        assert not data.is_base_data_loaded() and 'Could not reload' in data.session_status
        extract.side_effect = None
        manager.restore_selection(data, bpy.context)
        assert data.is_base_data_loaded() and not data.has_selected_base()
        # Changing accounts must clear the old account's slot in persistent state.
        data.nms_account_selected = 'qa-other'
        assert manager.remembered_selection()['slot'] == 'Default'
        data.nms_save_slot = '2'
        assert manager.remembered_selection() == dict(version=1, account='qa-other', slot='2')
        data.nms_account_selected = 'qa-player'
        data.nms_save_slot = '5'
        # Invalid settings never abort opening the manager.
        manager.selection_file().write_text('{invalid', encoding='utf8')
        assert manager.remembered_selection() == {}
        manager.selection_file().write_bytes(original)
        report('save_selection_read', dict(restarted=True, identifiers_survive_reorder=True,
               fresh_build_list=True, no_build_auto_selected=True, session_project_restore=True,
               missing_account_and_slot=True, unreadable_save=True, account_switch=True, corrupt_settings=True))
    elif phase == 'ui':
        # Leave a synthetic, restored Save Manager open for visual inspection.
        toolbar = module('tools_menu.base_builder_menu')
        prefs = toolbar._preferences(bpy.context)
        prefs.bbe_menu_guide_version = 99
        prefs.bbe_sidebar_hidden = ','.join(k for k in toolbar.SIDE_LABELS if k != 'saves')
        bpy.context.preferences.view.show_splash = False
        def show():
            area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
            area.spaces.active.show_region_ui = True
            area.tag_redraw()
        bpy.app.timers.register(show, first_interval=1)
        bpy.ops.wm.save_as_mainfile(filepath=str(QA / 'Save Selection QA.blend'))
        report('save_selection_ui', dict(restored=True))

if phase != 'ui':
    stack.close()
