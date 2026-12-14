"""Read the packaged inventory art without opening Blender or any save file."""
import importlib
from pathlib import Path
import sys
import types
import unittest

PACKAGE = '_ship_inventory_art_tests'
editor = types.ModuleType(PACKAGE)
editor.__path__ = [str(Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/save_editor')]
sys.modules[PACKAGE] = editor
art = importlib.import_module(PACKAGE + '.ship_inventory_art')
inventory = importlib.import_module(PACKAGE + '.ship_inventory')


class InventoryArtTests(unittest.TestCase):
    def tearDown(self):
        art.clear_cache()

    def test_manager_cleanup_closes_archives_and_allows_reopening(self):
        readers = [art._archive(source) for source in art.ARCHIVES]
        self.assertTrue(all(reader.fp is not None for reader in readers))
        art.clear_cache()
        art.clear_cache()
        self.assertTrue(all(reader.fp is None for reader in readers))
        self.assertIsNotNone(art.pixels_for('Product', 'CASING'))

    def test_class_shields_follow_the_upgrade_not_the_ship_or_roll(self):
        for index, grade in enumerate(('B', 'A', 'S', '?'), 1):
            self.assertEqual(art.class_badge('Technology', f'HDRIVEBOOST{index}'), grade)
        for identifier, grade in (('UT_SHIPSHIELD','C'), ('UT_LAUNCHER','B'), ('UT_SHIPDRIFT','A'),
                                  ('^UP_PULSE4#00123','S'), ('^UP_SMINIX#98765','X')):
            self.assertEqual(art.class_badge('Technology', identifier), grade)
        for identifier in ('SHIPJUMP1', 'WATER_LANDER', 'CARGOSHIELD', 'T_BOBBLE_NADA'):
            self.assertIsNone(art.class_badge('Technology', identifier))
        self.assertEqual(art.class_badge('Product', 'U_FR_HYP4'), 'S')
        self.assertIsNone(art.class_badge('Product', 'CASING'))
        self.assertIsNone(art.class_badge('Substance', 'UP_FRHYP4'))
        shields = [art.pixels_for('Badge', grade)[2] for grade in ('C','B','A','S','X','?','!')]
        self.assertEqual(len(set(shields)), 7)

    def test_every_catalogue_item_resolves_at_inventory_resolution(self):
        for item in (*inventory.CATALOGUE, *inventory.EQUIPMENT_TECHNOLOGY):
            kind, identifier = item['type'], item['id']
            with self.subTest(kind=kind, identifier=identifier):
                result = art.pixels_for(kind, identifier)
                self.assertIsNotNone(result)
                width, height, rgba = result
                expected = 128 if kind == 'Technology' else 64
                self.assertEqual((width, height, len(rgba)), (expected, expected, expected**2 * 4))

    def test_equipment_picker_matches_native_inventory_type(self):
        for identifier, kind in [('JET1','EXOSUIT'), ('LASER','MULTITOOL'), ('UP_LASER1','MULTITOOL')]:
            entry = inventory.BY_ID[identifier]
            self.assertTrue(inventory.equipment_technology_allowed(entry, kind))
            other = 'EXOSUIT' if kind == 'MULTITOOL' else 'MULTITOOL'
            self.assertFalse(inventory.equipment_technology_allowed(entry, other))
        self.assertFalse(inventory.equipment_technology_allowed(inventory.BY_ID['WEAPSLOT_DMG1'], 'MULTITOOL'))

    def test_seeded_freighter_cargo_draws_each_family_without_replacing_the_saved_id(self):
        row = ('UP_FRHYP', 'UP_FRCOM', 'UP_FRFUE', 'UP_FREXP', 'UP_FRHYP', 'UP_FREXP')
        expected = ('U_FR_HYP4', 'U_FR_COM4', 'U_FR_FUEL4', 'U_FR_EXP4', 'U_FR_HYP4', 'U_FR_EXP4')
        keys = []
        for base, product in zip(row, expected):
            identifier = '^' + base + '#14939'
            item = dict(Id=identifier, Type={'InventoryType': 'Product'}, Amount=1, MaxAmount=1)
            keys.append(art.icon_key('Product', identifier))
            self.assertEqual(keys[-1], art.icon_key('Product', product))
            self.assertEqual(art.pixels_for_key(keys[-1])[:2], (64, 64))
            self.assertEqual(art.class_badge('Product', identifier), 'S')
            self.assertEqual(inventory.display_name(item), inventory.BY_ID[product]['name'])
            self.assertEqual(inventory.amount_label(item, {}), '')
            self.assertEqual(item['Id'], identifier)
        self.assertEqual(len(set(keys)), 4)

    def test_charge_and_stack_labels_use_the_saved_capacity(self):
        def label(kind, amount, maximum, chargeable=False):
            item = dict(Type={'InventoryType': kind}, Amount=amount, MaxAmount=maximum)
            return inventory.amount_label(item, {'chargeable': chargeable})
        for amount, maximum, expected in ((200, 200, '100%'), (120, 120, '100%'),
                                          (100, 200, '50%'), (199, 200, '99%'), (0, 0, '')):
            self.assertEqual(label('Technology', amount, maximum, True), expected)
        self.assertEqual(label('Technology', 100, 100), '')
        self.assertEqual(label('Product', 3, 50), '3/50')
        self.assertEqual(label('Substance', 43, 9999), '43')

    def test_native_drives_and_corvette_modules_have_distinct_icons(self):
        self.assertNotEqual(art.icon_key('Technology', 'HYPERDRIVE'), art.icon_key('Technology', 'HDRIVEBOOST4'))
        first = art.pixels_for('Technology', '^CV_PULSE2#31810')
        self.assertIsNotNone(first)
        self.assertNotEqual(art.icon_key('Technology', '^CV_PULSE2#31810'),
                            art.icon_key('Technology', '^UP_PULSE2#44781'))
        self.assertIs(first, art.pixels_for('Technology', 'CV_PULSE2'))
        self.assertEqual(art.icon_key('Product', 'CASING')[0], 'unlock')
        self.assertIsNone(art.pixels_for('Product', 'SHIPSHIELD'))
        self.assertIsNone(art.pixels_for('Technology', '^UNKNOWN_SAVE_ID'))

    def test_captured_corvette_modules_use_the_matching_native_hull_images(self):
        # Digests of the 128px native DDS tiles independently matched to the captured inventory.
        modules = {'CV_PULSE2': ('B_TRU_E', 'a37f2d6b7d16acbd0c4158eb'),
                   'CV_HYP3': ('B_GEN_0', '0b4d90ee40c055a1293f2fbe'),
                   'CV_FIT3': ('B_GEN_1', 'fb244b56cdafa658dbaaf2d9'),
                   'CV_SCI3': ('B_GEN_2', 'abf318f2ea64c63f1e788026'),
                   'CV_TRA3': ('B_GEN_3', '10782580aa1be1f3ae7ce88a')}
        linkage = art.corvette_overrides([{'ObjectID': '^' + part} for part, _ in modules.values()])
        for module, (_, digest) in modules.items():
            with self.subTest(module=module):
                self.assertEqual(art.icon_key('Technology', '^' + module + '#00123', linkage), ('ship', digest))
                self.assertEqual(art.icon_key('Technology', module), ('ship', digest))

    def test_unambiguous_donor_overrides_default_and_conflicts_are_order_independent(self):
        alternate, reference = {'ObjectID': '^B_TRU_A'}, {'ObjectID': '^B_TRU_E'}
        linked = art.corvette_overrides([alternate, alternate])
        default = art.icon_key('Technology', 'CV_PULSE2')
        resolved = art.icon_key('Technology', '^CV_PULSE2#98011', linked)
        self.assertNotEqual(resolved, default)
        self.assertEqual(art.pixels_for_key(resolved)[0], 128)
        for parts in ([alternate, reference], [reference, alternate]):
            self.assertNotIn('CV_PULSE2', art.corvette_overrides(parts))


if __name__ == '__main__':
    unittest.main()
