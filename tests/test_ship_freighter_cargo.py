"""Unopened salvaged fleet products store a seed in place of a grade."""
from hashlib import sha256
import importlib
from pathlib import Path
import sys
import types
import unittest

PACKAGE = '_ship_freighter_cargo_tests'
editor = types.ModuleType(PACKAGE)
editor.__path__ = [str(Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/save_editor')]
sys.modules[PACKAGE] = editor
inventory = importlib.import_module(PACKAGE + '.ship_inventory')


class FreighterCargoTests(unittest.TestCase):
    def test_each_family_uses_the_grade_rolled_by_the_seed(self):
        for family, prefix in inventory.FREIGHTER_CARGO.items():
            for roll, grade in (('14939', 4), ('99045', 4), ('99405', 1), ('00000', 2), ('99999', 3)):
                with self.subTest(family=family, roll=roll):
                    self.assertEqual(inventory.freighter_cargo_variant(f'^{family}#{roll}'), prefix+str(grade))

    def test_all_standard_rolls_match_the_native_product_grade_reference(self):
        # Numeric grades from the stock game's FreighterTech product selection,
        # evaluated offline for every standard decimal suffix in ascending order.
        grades = bytes(int(inventory.freighter_cargo_variant(f'^UP_FRHYP#{i:05d}')[-1]) for i in range(100000))
        self.assertEqual(sha256(grades).hexdigest(),
                         'ecd3a7ff32ac286cf1c6f62d6b83c11df72b5f5a1dd40c40f20408aefbf0fee8')

    def test_unrecognized_or_malformed_products_keep_their_own_identity(self):
        for identifier in ('^UP_FRHYP', '^UP_FRHYP#', '^UP_FRHYP#1#2', '^UP_FRHYP#ABCDE',
                           '^UP_FRHYP#+1', '^U_FR_HYP4', '^UP_FRHYP4#14939', '^CASING#14939'):
            self.assertIsNone(inventory.freighter_cargo_variant(identifier), identifier)


if __name__ == '__main__':
    unittest.main()
