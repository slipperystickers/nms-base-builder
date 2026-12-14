"""The actual manager operators open and save safe drafts with uncertain links."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import copy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report, QA
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_ship_link_resilience import fixture

manager = module('save_editor.ship_management')
core = module('save_editor.ship_core')
files = module('save_editor.ship_files')
source = QA / 'ship-link-fixture.hg'
notices = []
operator = SimpleNamespace(report=lambda level, message: notices.append(message),
                           fail=lambda exc: {'CANCELLED'})
data = SimpleNamespace(nms_base_type='PlayerShipBase',
                       get_current_slot_data=lambda: {'saves': [str(source)]},
                       get_current_base_identifiers=lambda: SimpleNamespace(save_context='Season', user_data=0),
                       refresh_bases_list=lambda: None)
context = SimpleNamespace(scene=SimpleNamespace(nms_save_data=data), window=None, window_manager=None)
root = fixture()
root['ExpeditionContext'] = fixture('duplicate', 'Season')['ExpeditionContext']
snapshot = copy.deepcopy(root)
save = files.SaveFile(source)
save.json_data = root
save.save()
with patch.object(manager, 'open_manager_window') as opened:
    result = manager.BBE_OT_ship_management.invoke(operator, context, None)
    assert result == {'FINISHED'}, notices
    opened.assert_called_once()
    assert manager.SESSION['context'] == 'Season'
    assert manager.SESSION['index'] == 0
    assert manager.SESSION['link_issues']['Season']
    assert not manager.SESSION['link_issues']['Main']

# Class/inventory changes on the affected context reach the existing backed-up
# writer; ownership edits must be rejected before that writer is called.
s = manager.SESSION
stats = manager.ship_stats(core.ships(s['root'], 'Season')[0])
assert [manager.stat_label(row) for row in stats] == ['Damage Potential', 'Shield Strength', 'Hyperdrive Range', 'Maneuverability']
original_values = [core.get(row, 'Value') for row in stats]
ui = SimpleNamespace(_area=SimpleNamespace(tag_redraw=lambda: None), _region=SimpleNamespace(x=0,y=0),
                     _cells=[], _buttons=[(10,10,60,32,('stat_field',0)), (90,10,60,32,('container','Inventory'))],
                     _drag=None, _last_click=None, _hover=None, _popup_buttons=[])
def key(key_type, unicode='', **kwargs):
    event = dict(type=key_type, value='PRESS', unicode=unicode, ctrl=False, shift=False,
                 alt=False, mouse_x=15, mouse_y=15)
    event.update(kwargs)
    return manager.BBE_OT_ship_management_window.modal(ui, context, SimpleNamespace(**event))
with patch.object(manager, 'ACTIVE_UI', ui), \
        patch.object(files, 'commit', side_effect=AssertionError('A field edit attempted to save')):
    key('LEFTMOUSE')
    assert s['stat_edit']['row'] == 0 and not s['busy']
    key('RET')
    assert core.get(stats[0], 'Value') == original_values[0] and not s.get('dirty')
    key('LEFTMOUSE')
    key('ONE','1'); key('TWO','2'); key('PERIOD','.'); key('FIVE','5'); key('TAB')
    assert core.get(stats[0], 'Value') == 12.5 and s['stat_edit']['row'] == 1 and s['dirty']
    key('N','n'); key('RET')
    assert s['stat_edit']['invalid'] and core.get(stats[1], 'Value') == original_values[1]
    key('LEFTMOUSE', mouse_x=95)
    assert s['container'] == 'Inventory_TechOnly' and s['stat_edit']['row'] == 1
    key('ESC')
    assert 'stat_edit' not in s and not s['busy']
    key('LEFTMOUSE'); key('TAB',shift=True)
    assert s['stat_edit']['row'] == 3
    key('SEVEN','7'); key('LEFTMOUSE',mouse_x=95)
    assert s['container'] == 'Inventory' and core.get(stats[3], 'Value') == 7.0 and 'stat_edit' not in s
    assert core.get(manager.ship_stats(core.ships(s['original'], 'Season')[0])[0], 'Value') == original_values[0]

core.set_class(manager.SESSION['root'], 'Season', 0, 'C')
with patch.object(files, 'commit', return_value=['verified-backup']) as commit:
    result = manager.BBE_OT_ship_save.execute(operator, context)
    assert result == {'FINISHED'}, notices
    commit.assert_called_once()
    submitted = commit.call_args.args[0]
    assert core.get(core.player(submitted, 'Season'), 'PersistentPlayerBases') == \
           core.get(core.player(snapshot, 'Season'), 'PersistentPlayerBases')
manager.SESSION['root']['ExpeditionContext']['PlayerStateData']['PersistentPlayerBases'][0]['UserData'] = 4
manager.SESSION['dirty'] = True
with patch.object(files, 'commit') as commit:
    assert manager.BBE_OT_ship_save.execute(operator, context) == {'CANCELLED'}
    commit.assert_not_called()
manager.SESSION = None
manager.SOURCE_WINDOW = None
report('ship_management_links', {'opened_with_uncertain_links': True,
                                 'selected_context_preserved': True,
                                 'safe_edit_reached_writer': True,
                                 'ownership_change_blocked_before_writer': True})
