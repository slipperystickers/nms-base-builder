"""Exact technology cloning without changing cargo, ownership or ship stats."""
import copy
import unittest
from test_ship_link_resilience import core, fixture, TEMPLATE


def technology_fixture(raw=False):
    root = fixture('duplicate')
    owned = core.ships(root, 'Main')
    owned[0]['Name'] = 'FF-11'
    owned[1] = copy.deepcopy(TEMPLATE['ship'])
    owned[1]['Name'] = 'Drone'
    owned[1]['Resource']['Filename'] = 'MODELS/COMMON/SPACECRAFT/FIGHTER.SCENE.MBIN'
    source = owned[0]['Inventory_TechOnly']
    core.unlock(source, tech=True)
    source['Slots'][0].update(Id='^UP_SHIPGUN#123456789', Amount=17, MaxAmount=200,
                              DamageFactor=.25, FullyInstalled=False,
                              ExtraSavedData={'seed': [True, '0xABC']})
    source['Slots'][0]['Index'] = {'X': 9, 'Y': 5}
    source['SpecialSlots'] = [
        {'Index': {'X': x, 'Y': y}, 'Type': {'InventorySpecialSlotType': 'TechBonus'}}
        for x, y in ((9, 5), (0, 1), (3, 2), (4, 4), (8, 3))]
    destination = owned[1]['Inventory_TechOnly']
    destination['Class']['InventoryClass'] = 'C'
    destination['BaseStatValues'][0]['Value'] = 123.5
    destination['UnknownDestinationMetadata'] = {'keep': True}
    destination['Slots'][0]['Id'] = '^DESTINATION_ONLY'
    return core.translate(root, False) if raw else root


class TechnologyCopyTests(unittest.TestCase):
    def test_exact_layout_preserves_everything_outside_layout(self):
        for raw in (False, True):
            with self.subTest(raw=raw):
                root = technology_fixture(raw)
                before = copy.deepcopy(root)
                source = core.inventory(root, 'Main', 0, 'Inventory_TechOnly')
                target = core.inventory(root, 'Main', 1, 'Inventory_TechOnly')
                layout = core.copy_technology_layout(source)
                replacement = core.paste_technology_layout(target, layout)
                core.set_inventory(root, 'Main', 1, 'Inventory_TechOnly', replacement)
                for field in core.TECHNOLOGY_LAYOUT_FIELDS:
                    self.assertEqual(replacement[field], source[field])
                for field in set(target) - set(core.TECHNOLOGY_LAYOUT_FIELDS):
                    self.assertEqual(replacement[field], target[field])
                core.validate_draft(before, root)
                core.put(core.ships(root, 'Main')[1], 'Inventory_TechOnly',
                         copy.deepcopy(core.get(core.ships(before, 'Main')[1], 'Inventory_TechOnly')))
                self.assertEqual(root, before)

    def test_snapshot_and_repeated_pastes_are_independent(self):
        root = technology_fixture()
        source = core.inventory(root, 'Main', 0, 'Inventory_TechOnly')
        target = core.inventory(root, 'Main', 1, 'Inventory_TechOnly')
        layout = core.copy_technology_layout(source)
        snapshot = copy.deepcopy(layout)
        source['Slots'][0]['Id'] = '^LATER_EDIT'
        first = core.paste_technology_layout(target, layout)
        first['Slots'][0]['ExtraSavedData']['seed'][1] = 'changed'
        second = core.paste_technology_layout(target, layout)
        self.assertEqual(layout, snapshot)
        self.assertEqual(second['Slots'], snapshot['Slots'])
        self.assertEqual(target['Slots'][0]['Id'], '^DESTINATION_ONLY')

    def test_cross_context_and_key_encoding(self):
        root = technology_fixture(raw=True)
        root.update(core.translate(fixture(context='Season'), False))
        before = copy.deepcopy(root)
        layout = core.copy_technology_layout(core.inventory(root, 'Main', 0, 'Inventory_TechOnly'))
        target = core.inventory(root, 'Season', 0, 'Inventory_TechOnly')
        core.set_inventory(root, 'Season', 0, 'Inventory_TechOnly', core.paste_technology_layout(target, layout))
        self.assertEqual(core.inventory(root, 'Season', 0, 'Inventory_TechOnly')['Slots'], layout['Slots'])
        self.assertEqual(root[core.KEYS['BaseContext']], before[core.KEYS['BaseContext']])

    def test_invalid_layout_does_not_mutate_target(self):
        root = technology_fixture()
        target = core.inventory(root, 'Main', 1, 'Inventory_TechOnly')
        before = copy.deepcopy(target)
        for kind in ('duplicate', 'locked', 'wrong_type', 'incomplete'):
            source = core.inventory(root, 'Main', 0, 'Inventory_TechOnly')
            if kind == 'duplicate':source['Slots'].append(copy.deepcopy(source['Slots'][0]))
            elif kind == 'locked':source['ValidSlotIndices'] = []
            elif kind == 'wrong_type':source['Slots'][0]['Type']['InventoryType'] = 'Product'
            else:del source['Slots']
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                core.paste_technology_layout(target, source)
            self.assertEqual(target, before)

    def test_empty_source_clears_target_and_specials(self):
        root = technology_fixture()
        source = core.inventory(root, 'Main', 0, 'Inventory_TechOnly')
        source['Slots'] = []; source['SpecialSlots'] = []
        result = core.paste_technology_layout(core.inventory(root, 'Main', 1, 'Inventory_TechOnly'),
                                              core.copy_technology_layout(source))
        self.assertEqual(result['Slots'], [])
        self.assertEqual(result['SpecialSlots'], [])


if __name__ == '__main__':unittest.main()
