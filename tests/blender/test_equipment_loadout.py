"""Exercise both hyperslot toolbars and staff loadout transfers on paired disposable saves."""
from copy import deepcopy
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import traceback
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module, report
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_ship_link_resilience import fixture as ship_fixture

ship = module('save_editor.ship_management')
ui = module('save_editor.equipment_ui')
files = module('save_editor.equipment_files')
parts = module('save_editor.staff_parts')
manager = module('save_editor.save_manager').SaveManager
core = ship.core
window = bpy.context.window
COPY, PASTE = ('copy_technology', None), ('paste_technology', None)


def fixture():
    root = ship_fixture()
    player = core.player(root, 'Main')
    ship_store = player['ShipOwnership'][0]['Inventory_TechOnly']
    core.unlock(ship_store, tech=True)
    ship_store['SpecialSlots'] = []
    core.add_supercharge(ship_store, (0, 0))
    source = parts.new_staff('Source staff', grade='S')
    target = parts.new_staff('Carried destination', grade='B')
    rack = parts.new_staff('Rack destination', grade='C')
    inv = source['Store']
    inv['Slots'][0].update(Id='^UP_LASER4#29402', Amount=27, DamageFactor=.375,
                           FullyInstalled=False, Index=dict(X=4, Y=1),
                           ExtraRollData={'PreviousSeed': [True, '0xF00']})
    inv['NumSlotsFromTech'] = 2
    core.add_supercharge(inv, (4, 1))
    target['Store']['BaseStatValues'][0]['Value'] = 42.5
    target['Store']['MetadataForThisTool'] = 'carried'
    rack['Store']['MetadataForThisTool'] = 'rack'
    player.update(Multitools=[source, target], ActiveMultioolIndex=1,
                  WeaponInventory=deepcopy(target['Store']),
                  ArchivedMultitools=[dict(MultitoolData=rack, ArchivedName=rack['Name'],
                      ArchivedInventoryClass={'InventoryClass': 'C'}, WeaponClass={'WeaponStatClass': 'Staff'})])
    return root


def save_point(path, decoded):
    save = files.SaveFile(path)
    save.json_data = core.translate(decoded, False)
    save.save()


def expected_after_paste(root, layout, *, rack):
    """Compute expected save independently, touching only fields of the receiving inventories."""
    expected = deepcopy(root)
    player = core.player(expected, 'Main')
    receiving = [player['Multitools'][1]['Store']]
    if player['ActiveMultioolIndex'] == 1:
        receiving.append(player['WeaponInventory'])
    if rack:
        receiving.append(player['ArchivedMultitools'][0]['MultitoolData']['Store'])
    for inv in receiving:
        inv.update(deepcopy(layout))
    return expected


def different_target_rejected(folder, latest, layout):
    older = deepcopy(latest)
    player = core.player(older, 'Main')
    player['Multitools'][1]['Seed'] = [True, '0x123ABC']
    a, b = (Path(folder)/n for n in ('save11.hg', 'save12.hg'))
    save_point(a, older)
    save_point(b, latest)
    os.utime(a, (100, 100))
    before = (a.read_bytes(), b.read_bytes())
    session = files.open_session([a, b])
    snapshot = deepcopy(layout)
    files.stage_tool_layout(session, 'Main', 1, False, snapshot)
    snapshot['Slots'][0]['ExtraRollData']['PreviousSeed'][1] = '0xCHANGED'
    expected = expected_after_paste(latest, layout, rack=False)
    assert core.translate(session['root']) == expected
    with patch.object(files.raw_json_core, 'game_running', return_value=False):
        try:
            files.save_session(session)
        except ValueError as exc:
            assert a.name in str(exc), exc
        else:
            raise AssertionError('The same slot contained a different multi-tool on the other save point')
    assert (a.read_bytes(), b.read_bytes()) == before
    assert core.translate(session['root']) == expected


def combined_ship_and_staff(folder, latest, layout, *, matching):
    navigation = module('save_editor.equipment_manager')
    older = deepcopy(latest)
    player = core.player(older, 'Main')
    target = player['Multitools'][1]
    target['Store']['Class']['InventoryClass'] = 'C'
    target['Store']['BaseStatValues'][0]['Value'] = 18.25
    target['Store']['Slots'][0]['Id'] = '^OLDER_MODULE'
    player['WeaponInventory'] = deepcopy(target['Store'])
    if not matching:
        target['Seed'] = [True, '0x123ABCDE']
    a, b = (Path(folder)/n for n in ('save13.hg', 'save14.hg'))
    save_point(a, older)
    save_point(b, latest)
    os.utime(a, (100, 100))
    original_bytes = a.read_bytes(), b.read_bytes()
    snap = files.read_snapshot([a, b])
    ships = dict(files.open_session([a, b], snapshot=snap), dirty=True, repairs=[])
    gear = dict(files.open_session([a, b], snapshot=snap), dirty=False,
                kind='MULTITOOL', index=1, tab='Inventory_TechOnly')
    ship_inv = core.inventory(ships['root'], 'Main', 0, 'Inventory_TechOnly')
    ship_inv['BaseStatValues'][0]['Value'] += 4.5
    core.set_inventory(ships['root'], 'Main', 0, 'Inventory_TechOnly', ship_inv)
    assert files.stage_tool_layout(gear, 'Main', 1, False, layout)
    with patch.object(ui, 'SESSION', gear), patch.object(navigation, '_snapshot', snap), \
         patch.object(files.raw_json_core, 'game_running', return_value=False), \
         patch.object(files.ship_files.backup_policy, 'settings', return_value=(folder, 10)):
        if not matching:
            with patch.object(files.ship_files, 'commit_roots') as writer:
                try:
                    navigation.save(ships)
                except ValueError as exc:
                    assert 'multi-tool' in str(exc).lower(), exc
                else:
                    raise AssertionError('Combined save replaced a different staff on the older point')
                writer.assert_not_called()
            assert (a.read_bytes(), b.read_bytes()) == original_bytes and gear['dirty'] and ships['dirty']
            return
        assert len(navigation.save(ships)) == 2
        assert not ships['dirty'] and not gear['dirty']
        for path, baseline in ((a, older), (b, latest)):
            expected = expected_after_paste(baseline, layout, rack=False)
            core.set_inventory(expected, 'Main', 0, 'Inventory_TechOnly', ship_inv)
            assert core.translate(files.SaveFile(path).load()) == expected


def wait(predicate, message):
    deadline = time.monotonic() + 10
    while not predicate():
        assert time.monotonic() < deadline, message
        yield .06


def buttons(equipment):
    panel = ui.ACTIVE_UI if equipment else ship.ACTIVE_UI
    if not panel:
        return {}
    ox, oy = panel._region.x, panel._region.y
    scale = 1.
    if equipment:
        if not panel._bounds:
            return {}
        ox += panel._bounds[0]
        oy += panel._bounds[1]
        scale = panel._scale
    return {action: (ox+x*scale, oy+y*scale, w*scale, h*scale)
            for x, y, w, h, action in panel._buttons}


def send(key, x, y):
    for value in ('PRESS', 'RELEASE'):
        window.event_simulate(type=key, value=value, x=round(x), y=round(y))


def click(action, equipment=True):
    yield from wait(lambda: action in buttons(equipment), f'Missing {action}')
    x, y, w, h = buttons(equipment)[action]
    point = (x+w/2, y+h/2)
    send('LEFTMOUSE', *point)
    return point


def paste(confirm):
    pos = yield from click(PASTE)
    yield from wait(lambda: ui.SESSION['busy'], 'Missing paste review')
    yield .2
    send('RET' if confirm else 'ESC', *pos)
    yield from wait(lambda: not ui.SESSION['busy'], 'Paste review did not close')


def test():
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    send('ESC', region.x+25, region.y+25)
    yield .3
    latest = fixture()
    older = deepcopy(latest)
    player = core.player(older, 'Main')
    player['ActiveMultioolIndex'] = 0
    player['WeaponInventory'] = deepcopy(player['Multitools'][0]['Store'])
    older_inventory = player['Multitools'][1]['Store']
    older_inventory['BaseStatValues'][0]['Value'] = 24.5
    older_module = deepcopy(older_inventory['Slots'][0])
    older_module.update(Id='^UP_LASER2#13782', Index=dict(X=4, Y=0))
    older_inventory['Slots'].append(older_module)
    older_rack = player['ArchivedMultitools'][0]['MultitoolData']['Store']
    older_rack['Slots'][0]['Amount'] = 3
    older['SavePointMarker'] = 'older'
    layout = {field: deepcopy(core.player(latest, 'Main')['Multitools'][0]['Store'][field])
              for field in core.TECHNOLOGY_LAYOUT_FIELDS}
    with TemporaryDirectory(dir=QA) as folder:
        a, b = (Path(folder)/n for n in ('save9.hg', 'save10.hg'))
        save_point(a, older)
        save_point(b, latest)
        os.utime(a, (100, 100))
        originals = (a.read_bytes(), b.read_bytes())
        with patch.object(manager, 'get_current_slot_data', return_value={'saves': [str(a), str(b)]}), \
             patch.object(files.raw_json_core, 'game_running', return_value=False), \
             patch.object(manager, 'refresh_bases_list'), \
             patch.object(files.ship_files.backup_policy, 'settings', return_value=(folder, 10)):
            with bpy.context.temp_override(area=area, region=region):
                assert bpy.ops.bbe.equipment_management('INVOKE_DEFAULT') == {'FINISHED'}
            actions = [('remove_special', None), ('special', None)]
            yield from wait(lambda: all(key in buttons(False) for key in actions), 'Ship hyperslot actions missing')
            ship_boxes = [buttons(False)[key] for key in actions]
            assert ship_boxes[0][0]+ship_boxes[0][2] <= ship_boxes[1][0]
            assert ship_boxes[0][1] == ship_boxes[1][1]
            pos = yield from click(('special', None), equipment=False)
            yield from wait(lambda: ship.SESSION.get('move_special') == (0, 0), 'Ship Move missed')
            send('ESC', *pos)
            yield from wait(lambda: ship.SESSION['move_special'] is None, 'Ship Move cancel missed')
            yield from click(('manager_tab', 'MULTITOOL'), equipment=False)
            yield from wait(lambda: all(key in buttons(True) for key in actions), 'Tool hyperslot actions missing')
            tool_boxes = [buttons(True)[key] for key in actions]
            assert all(abs(a-b) <= 1 for a, b in zip(sum(ship_boxes, ()), sum(tool_boxes, ()))), (ship_boxes, tool_boxes)
            pos = yield from click(('special', None))
            yield from wait(lambda: ui.SESSION['special_from'] == (0, 0), 'Tool Move missed')
            send('ESC', *pos)
            yield from wait(lambda: ui.SESSION['special_from'] is None, 'Tool Move cancel missed')
            assert PASTE not in buttons(True)
            yield from click(('tool', 0))
            yield from wait(lambda: ui.SESSION['index'] == 0, 'Source selection missed')
            yield from click(COPY)
            yield from wait(lambda: PASTE in buttons(True), 'Copy failed')
            assert not ui.SESSION['dirty']
            yield from click(('manager_tab', 'SHIPS'))
            yield from wait(lambda: COPY in buttons(False), 'Missing ship toolbar')
            assert PASTE not in buttons(False), 'A staff snapshot leaked into the ship clipboard'
            yield from click(('manager_tab', 'MULTITOOL'), equipment=False)
            yield from click(('tool', 1))
            yield from wait(lambda: ui.SESSION['index'] == 1, 'Destination selection missed')
            yield from paste(False)
            assert core.translate(ui.SESSION['root']) == latest and not ui.SESSION['dirty']
            yield from paste(True)
            assert ui.SESSION['dirty'] and core.translate(ui.SESSION['root']) == expected_after_paste(latest, layout, rack=False)
            assert (a.read_bytes(), b.read_bytes()) == originals
            yield from click(('rack_view', True))
            yield from wait(lambda: ui.SESSION['rack_view'] and ui.SESSION.get('rack_index') == 0, 'Rack did not open')
            yield from paste(True)
            assert core.translate(ui.SESSION['root']) == expected_after_paste(latest, layout, rack=True)
            assert (a.read_bytes(), b.read_bytes()) == originals
            yield from click(('save', None))
            yield from wait(lambda: not ui.SESSION['dirty'], 'Paired save failed')
            for file, baseline in ((a, older), (b, latest)):
                assert core.translate(files.SaveFile(file).load()) == expected_after_paste(baseline, layout, rack=True)
            yield from click(('close', None))
            yield from wait(lambda: ship.SESSION is None, 'Saved manager did not close')
        different_target_rejected(folder, latest, layout)
        for matching in (False, True):
            combined_ship_and_staff(folder, latest, layout, matching=matching)
    report('equipment_loadout', dict(paired_saves=True, carried_and_rack=True,
           retained_different_active_tools=True, exact_duplicate=True, same_toolbar_position=True,
           combined_ship_staff_preserves_each_target=True, combined_seed_conflict_atomic=True))


steps = test()
def run():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(9)


bpy.app.timers.register(run, first_interval=1)
