"""Equipment edits in both key encodings and paired disposable HG save points."""
import copy
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module, report

data = module('save_editor.equipment_data')
files = module('save_editor.equipment_files')
core = data.core


def fixture():
    def inventory(item, kind):
        return dict(Width=10, Height=6, Slots=[dict(Id=item, Index=dict(X=0, Y=0), Amount=1,
                    MaxAmount=100, Type=dict(InventoryType=kind))], ValidSlotIndices=[dict(X=0,Y=0),
                    dict(X=1,Y=0)], SpecialSlots=[], Class={'InventoryClass':'C'},
                    BaseStatValues=[dict(BaseStatID='^WEAPON_SCAN',Value=11.)])
    def staff(name):
        return dict(Seed=[True, '0x1'], Name=name, Resource={'Filename':'X/STAFFMULTITOOL.SCENE.MBIN'},
                    Store=inventory('^SCAN1', 'Technology'), CustomisationData={'DescriptorGroups':['^STAFF_HEAD_1']})
    tool = staff('Active')
    player = dict(ActiveMultioolIndex=1, Multitools=[staff('Other'), tool, dict(Seed=[False,'0x0'])],
                  ArchivedMultitools=[dict(MultitoolData=staff('Stored'), ArchivedName='Stored',
                      ArchivedInventoryClass={'InventoryClass':'C'}, WeaponClass={'WeaponStatClass':'Staff'})],
                  CharacterCustomisationData=[{}, {}, {'CustomData':copy.deepcopy(tool['CustomisationData'])}],
                  WeaponInventory=copy.deepcopy(tool['Store']), Inventory=inventory('^FUEL1','Substance'),
                  Inventory_TechOnly=inventory('^ENERGY','Technology'))
    return dict(BaseContext={'PlayerStateData':player}, ExpeditionContext={'PlayerStateData':copy.deepcopy(player)},
                ActiveContext='Main', HoursPlayed=150)


def put_file(path, root):
    codec = files.SaveFile(path, preserve_invalid_utf8=True)
    codec.json_data = root
    codec.save()


for raw in (False, True):
    root = fixture()
    # Existing saves can contain arbitrary bytes in unrelated inventory IDs.
    root['UnrelatedItemId'] = 'old' + chr(0xdcff)
    root = core.translate(root, False) if raw else root
    other = copy.deepcopy(root)
    other['HoursPlayed'] = 87
    # This restore point has different cargo and a different equipped tool.
    p = core.player(other, 'Main')
    core.put(p, 'ActiveMultioolIndex', 0)
    cargo = data.current_inventory(other, 'Main', 'EXOSUIT', 0, 'Inventory')
    cargo['Other'] = 'retained'
    data.set_inventory(other,'Main','EXOSUIT',0,'Inventory',cargo)
    with tempfile.TemporaryDirectory(dir=QA) as tmp:
        temp = Path(tmp)
        a, b = temp/'save9.hg', temp/'save10.hg'
        put_file(a, other)
        put_file(b, root)
        os.utime(a,(100,100))
        with patch.object(files.SaveFile, 'load', autospec=True, side_effect=files.SaveFile.load) as reads:
            snapshot = files.read_snapshot([a,b])
            sibling = files.open_session([a,b], snapshot=snapshot)
            session = files.open_session([a,b], snapshot=snapshot)
            assert reads.call_count == 1
        draft = session['root']
        assert data.tools(draft,'Main') == [(0,'Other'),(1,'Active')]
        assert data.active_tool_index(draft,'Main') == 1
        assert data.tool_stats(draft,'Main',1) == {'Scan':11.}
        assert data.set_tool_class(draft, 'Main', 1, 'A')
        assert not data.set_tool_class(draft, 'Main', 1, 'A')
        assert data.set_tool_name(draft, 'Main', 1, '旅人')
        assert data.set_tool_class(draft, 'Main', 0, 'B', archived=True)
        assert data.set_tool_name(draft, 'Main', 0, 'Rack staff', archived=True)
        data.set_stat(draft, 'Main',1,'Scan',33.)
        cargo = data.current_inventory(draft, 'Main','EXOSUIT',0,'Inventory')
        core.move_item(cargo,(0,0),(1,0))
        data.set_inventory(draft, 'Main','EXOSUIT',0,'Inventory',cargo)
        custom = {'DescriptorGroups':['^STAFF_HEAD_2']}
        data.set_tool_customisation(draft,'Main',1,custom)
        template = core.translate(data.tool(draft,'Main',1))
        template['Name'] = 'New'
        template['Store']['Class']['InventoryClass'] = 'S'
        assert data.create_staff(draft,'Main',template) == 2
        assert sibling['root'] == sibling['original'] == root
        with patch.object(files.raw_json_core, 'game_running', return_value=False), \
             patch.object(files.ship_files.backup_policy, 'settings', return_value=(str(temp/'backup'),10)):
            files.save_session(session)
        assert files.SaveFile(b, preserve_invalid_utf8=True).load() == draft
        saved = files.SaveFile(a, preserve_invalid_utf8=True).load()
        assert saved['UnrelatedItemId'] == root['UnrelatedItemId']
        assert saved['HoursPlayed'] == 87 and data.tools(saved,'Main')[-1] == (2,'New')
        cargo = data.current_inventory(saved,'Main','EXOSUIT',0,'Inventory')
        assert cargo['Other'] == 'retained' and cargo['Slots'][0]['Index'] == dict(X=1,Y=0)
        assert data.tool_stats(saved,'Main',1)['Scan'] == 33.
        decoded = core.translate(core.player(saved,'Main'))
        assert decoded['WeaponInventory']['BaseStatValues'][0]['Value'] == 11.
        assert data.tool_class(saved,'Main',1) == 'A' and data.tool_class(saved,'Main',2) == 'S'
        assert data.tool_name(saved,'Main',1) == '旅人'
        assert decoded['WeaponInventory']['Class']['InventoryClass'] == 'C'
        assert core.get(core.get(core.get(core.player(draft,'Main'),'WeaponInventory'),'Class'),'InventoryClass') == 'A'
        stored = decoded['ArchivedMultitools'][0]
        assert stored['ArchivedName'] == stored['MultitoolData']['Name'] == 'Rack staff'
        assert stored['ArchivedInventoryClass'] == stored['MultitoolData']['Store']['Class'] == {'InventoryClass':'B'}
        assert decoded['CharacterCustomisationData'][2]['CustomData'] != custom
        assert core.player(saved, 'Season') == core.player(other, 'Season')
        # A second edit is based on the new snapshot. A different item in the
        # same slot of the sibling restore point must prevent BOTH writes.
        divergent = data.current_inventory(saved, 'Main', 'EXOSUIT', 0, 'Inventory')
        divergent['Slots'][0]['Id'] = '^OXYGEN'
        data.set_inventory(saved, 'Main', 'EXOSUIT', 0, 'Inventory', divergent)
        put_file(a, saved)
        os.utime(a,(100,100))
        review = files.open_session([a,b])
        cargo = data.current_inventory(review['root'],'Main','EXOSUIT',0,'Inventory')
        cargo['Slots'][0]['Amount'] = 8
        data.set_inventory(review['root'],'Main','EXOSUIT',0,'Inventory',cargo)
        snapshots = [path.read_bytes() for path in (a,b)]
        with patch.object(files.raw_json_core,'game_running',return_value=False):
            try:
                files.save_session(review)
            except ValueError as exc:
                assert 'different items or quantities' in str(exc)
            else:
                raise AssertionError('Conflicting restore point overwritten')
        assert [path.read_bytes() for path in (a,b)] == snapshots
        # Reusing a reviewed session after an external change cannot publish.
        old_b = b.read_bytes()
        root['HoursPlayed'] = 151
        put_file(a, root)
        with patch.object(files.raw_json_core,'game_running',return_value=False):
            try:
                files.save_session(session)
            except ValueError as exc:
                assert 'changed' in str(exc)
            else:
                raise AssertionError('Stale draft published')
        assert b.read_bytes() == old_b

def staff_colour_save_points():
    parts = module('save_editor.staff_parts')
    for raw in (False, True):
        root = fixture()
        player = core.player(root, 'Main')
        tool = player['Multitools'][1]
        tool['CustomisationData'] = parts.new_staff()['CustomisationData']
        custom = tool['CustomisationData']
        parts.set_colour(custom, parts.PALETTES[0], (.1,.2,.3))
        parts.set_colour(custom, parts.PALETTES[1], (.6,.7,.8))
        player['CharacterCustomisationData'][2]['CustomData'] = copy.deepcopy(custom)
        other = copy.deepcopy(root)
        other_player = core.player(other, 'Main')
        other_tool = other_player['Multitools'][1]
        other_tool['Name'] = 'Older name'
        other_custom = other_tool['CustomisationData']
        other_custom['Colours'].reverse()
        rgb = (.9,.3,.5)
        # Stored colour already matches the requested result on the older point.
        parts.set_colour(other_custom, parts.PALETTES[0], rgb)
        other_custom['Colours'][1]['Colour'][3] = .4
        for point in (root, other):
            live = core.player(point, 'Main')['CharacterCustomisationData'][2]['CustomData']
            live['Colours'].pop(0)
            live['Colours'][0]['Colour'] = [.4,.5,.6,.3]
        if raw:
            root, other = (core.translate(point, False) for point in (root, other))
        with tempfile.TemporaryDirectory(dir=QA) as tmp:
            a, b = (Path(tmp)/name for name in ('save9.hg', 'save10.hg'))
            put_file(a, other)
            put_file(b, root)
            os.utime(a,(100,100))
            session = files.open_session([a,b])
            edited = core.translate(core.get(data.tool(session['root'],'Main',1),'CustomisationData'))
            parts.set_colour(edited, parts.PALETTES[0], rgb)
            data.set_tool_customisation(session['root'], 'Main', 1, edited)
            with patch.object(files.raw_json_core,'game_running',return_value=False), patch.object(
                    files.ship_files.backup_policy,'settings',return_value=(str(Path(tmp)/'backups'),10)):
                files.save_session(session)
            for path, initial in ((a,other),(b,root)):
                expected = core.translate(initial)
                p = core.player(expected,'Main')
                for appearance in (p['Multitools'][1]['CustomisationData'],
                                   p['CharacterCustomisationData'][2]['CustomData']):
                    parts.set_colour(appearance, parts.PALETTES[0], rgb)
                assert core.translate(files.SaveFile(path).load()) == expected


staff_colour_save_points()


def combined_manager_saves():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from test_ship_link_resilience import fixture as ship_fixture

    manager = module('save_editor.equipment_manager')
    ui = module('save_editor.equipment_ui')
    root = ship_fixture()
    core.player(root, 'Main').update(core.player(fixture(), 'Main'))
    root['UnrelatedItemId'] = chr(0xdcfe)
    root = core.translate(root, False)
    with tempfile.TemporaryDirectory(dir=QA) as tmp:
        folder = Path(tmp)
        older, latest = paths = [folder/'save.hg', folder/'save2.hg']
        other = copy.deepcopy(root)
        other['independent_restore_progress'] = True
        put_file(older, other)
        put_file(latest, root)
        os.utime(older, (100,100))
        baseline = files.read_snapshot(paths)
        ships = dict(files.open_session(paths, snapshot=baseline), dirty=False, repairs=[])
        equipment = dict(files.open_session(paths, snapshot=baseline), dirty=True,
                         kind='MULTITOOL', index=1, tab='Inventory_TechOnly')
        with patch.object(manager, '_snapshot', baseline), patch.object(ui, 'SESSION', equipment), \
                patch.object(files.raw_json_core, 'game_running', return_value=False), \
                patch.object(files.ship_files.backup_policy, 'settings', return_value=(str(folder/'backups'),10)):
            # Suit/tool-only writes retain the other save point's independent progress.
            data.set_stat(equipment['root'], 'Main', 1, 'Scan', 32.)
            assert len(manager.save(ships)) == len(paths)
            assert files.SaveFile(older, preserve_invalid_utf8=True).load()['independent_restore_progress']
            assert not ships['dirty'] and not equipment['dirty']

            # A combined review uses the existing ship writer's latest-save semantics.
            tech = core.inventory(ships['root'], 'Main', 0, 'Inventory_TechOnly')
            tech['BaseStatValues'][0]['Value'] += 1
            core.set_inventory(ships['root'], 'Main', 0, 'Inventory_TechOnly', tech)
            data.set_stat(equipment['root'], 'Main', 1, 'Scan', 48.)
            ships['dirty'] = equipment['dirty'] = True
            saved_before = [path.read_bytes() for path in paths]
            staged = [copy.deepcopy(s['root']) for s in (ships, equipment)]

            # Change the older file externally, then restore it so the same draft can retry.
            older.write_bytes(saved_before[0] + b'changed')
            try:
                manager.save(ships)
            except ValueError as exc:
                assert 'changed' in str(exc)
            else:
                raise AssertionError('The combined save accepted a stale restore point')
            assert latest.read_bytes() == saved_before[1] and older.read_bytes() == saved_before[0] + b'changed'
            assert ships['dirty'] and equipment['dirty']
            assert [s['root'] for s in (ships, equipment)] == staged
            older.write_bytes(saved_before[0])
            assert len(manager.save(ships)) == len(paths)
            assert not ships['dirty'] and not equipment['dirty']
            assert ships['root'] is not equipment['root'] and ships['original'] is not ships['root']
            for path in paths:
                result = files.SaveFile(path, preserve_invalid_utf8=True).load()
                assert result == ships['root'] == equipment['root'] == ships['original']
                assert data.tool_stats(result, 'Main', 1) == {'Scan': 48.}
                assert core.inventory(result, 'Main', 0, 'Inventory_TechOnly') == tech
                assert result['UnrelatedItemId'] == root['UnrelatedItemId']


combined_manager_saves()
def class_and_name_transfers():
    rack = module('save_editor.weapon_rack')
    for raw in (False, True):
        base = fixture()
        core.player(base, 'Main')['WeaponInventory']['Class']['InventoryClass'] = 'B'
        if raw:
            base = core.translate(base,False)
        root = copy.deepcopy(base)
        assert data.set_tool_class(root,'Main',1,'C')  # Repair a stale equipped class.
        assert files.apply_changes(base,root,copy.deepcopy(base)) == root
        journal = []
        data.set_tool_class(root,'Main',0,'B',archived=True)
        data.set_tool_name(root,'Main',0,'Stored B',archived=True)
        carried = rack.transfer(root,'Main',0,retrieve=True,journal=journal)
        assert data.tool_class(root,'Main',carried) == 'B'
        data.set_tool_class(root,'Main',carried,'A')
        data.set_tool_name(root,'Main',carried,'Carried A')
        archived = rack.transfer(root,'Main',carried,retrieve=False,journal=journal)
        data.set_tool_class(root,'Main',archived,'S',archived=True)
        data.set_tool_name(root,'Main',archived,'',archived=True)
        assert files.apply_changes(base,root,copy.deepcopy(base),journal) == root
        other = copy.deepcopy(base)
        data.set_tool_name(other,'Main',0,'Independent name',archived=True)
        try:
            files.apply_changes(base,root,other,journal)
        except ValueError as exc:
            assert 'different names' in str(exc)
        else:
            raise AssertionError('Conflicting rack rename was overwritten')


class_and_name_transfers()


def supercharges():
    parts = module('save_editor.staff_parts')
    for grade, count in {'C':1, 'B':2, 'A':3, 'S':4}.items():
        store = parts.new_staff(grade=grade)['Store']
        specials = store['SpecialSlots']
        assert store['Class']['InventoryClass'] == grade
        assert len(specials) == count and all(slot['Index'] in store['ValidSlotIndices'] for slot in specials)

    args = ('Main', 'MULTITOOL', 1, 'Inventory_TechOnly')
    for raw in (False, True):
        baseline = fixture()
        player = core.player(baseline, 'Main')
        # Preserve unrelated, non-technological special effects and previously hidden bonuses.
        inv = player['Multitools'][1]['Store']
        core.unlock(inv, tech=True)
        blocker = {'Index':dict(X=1,Y=0), 'Type':{'InventorySpecialSlotType':'BlockedByBrokenTech'}}
        inv['SpecialSlots'].append(blocker)
        core.add_supercharge(inv, (9,5))
        inv['ValidSlotIndices'].remove(dict(X=9,Y=5))
        player['WeaponInventory'] = copy.deepcopy(inv)
        if raw:
            baseline = core.translate(baseline, False)
        draft = copy.deepcopy(baseline)
        assert data.set_tool_class(draft, 'Main', 1, 'S')
        inv = data.current_inventory(draft, *args)
        assert len(inv['SpecialSlots']) == 5 and inv['SpecialSlots'][0] == blocker
        core.remove_supercharge(inv, (0,0))
        core.add_supercharge(inv, (4,0))
        core.add_supercharge(inv, (5,0))
        core.add_supercharge(inv, (6,0))
        core.move_supercharge(inv, (4,0), (7,0))
        data.set_inventory(draft, *args, inv)
        assert data.set_tool_class(draft, 'Main', 1, 'B')
        assert data.current_inventory(draft, *args)['SpecialSlots'] == inv['SpecialSlots']
        equipped = core.get(core.player(draft, 'Main'), 'WeaponInventory')
        assert core.translate(core.get(equipped, 'SpecialSlots')) == inv['SpecialSlots']
        assert files.apply_changes(baseline, draft, copy.deepcopy(baseline)) == draft
        # A save-point replay must not recreate a bonus the user removed after choosing class.
        for row in inv['SpecialSlots'][1:]:
            core.remove_supercharge(inv, (row['Index']['X'],row['Index']['Y']))
        inv['Class']['InventoryClass'] = 'B'
        data.set_inventory(draft, *args, inv)
        assert files.apply_changes(baseline, draft, copy.deepcopy(baseline)) == draft
        assert inv['SpecialSlots'] == [blocker]
        for pos in ((1,0),(9,5)):
            try:
                core.add_supercharge(inv, pos)
            except ValueError:
                pass
            else:
                raise AssertionError('Added a bonus to a locked or reserved cell.')


supercharges()
report('equipment_save_draft', dict(raw_and_named=True, paired_preservation=True, active_mirrors=True,
                                    stale_rejected=True, combined_save_and_retry=True, tool_names_classes=True,
                                    class_and_custom_supercharges=True))
