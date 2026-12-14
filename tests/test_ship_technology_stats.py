"""Technology bonus lookup: independent seed examples, coverage and no mutation."""
import copy
import importlib.util
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/save_editor'
PACKAGE = '_ship_bonus_tests'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package

def load(name):
    spec = importlib.util.spec_from_file_location(PACKAGE + '.' + name, ROOT / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = result
    spec.loader.exec_module(result)
    return result

stats = load('ship_technology_stats')
catalog = load('ship_inventory')

def item(identifier, **extra):
    return dict(Id=identifier, Type={'InventoryType':'Technology'}, FullyInstalled=True, DamageFactor=0, **extra)

class BonusTests(unittest.TestCase):
    def test_independent_pi_seed_examples_and_reroll(self):
        first = stats.details(item('^UP_PULSE4#00000'))
        second = stats.details(item('^UP_PULSE4#00001'))
        self.assertIn(('Boost speed', '+14.06%'), first['rows'])
        self.assertIn(('Boost speed', '+20.83%'), second['rows'])
        self.assertIn(('Boost manoeuvrability', '+10.19%'), first['rows'])
        self.assertIn(('Pulse fuel usage', '-20.00%'), first['rows'])
        self.assertIn(('Hyperdrive range', '+250.77 ly'), stats.details(item('^UP_HYP4#00000'))['rows'])
        self.assertIn(('Warp fuel efficiency', '+100.00%'), stats.details(item('^UP_HYP4#00000'))['rows'])
        self.assertEqual(first['rows'], stats.details(item('^UA_PULSE4#00000'))['rows'])

    def test_x_class_omits_stats_not_rolled(self):
        rows = stats.details(item('^UP_PULSEX#00000'))['rows']
        self.assertIn(('Boost speed', '+8.85%'), rows)
        self.assertNotIn('Boost manoeuvrability', dict(rows))

    def test_fixed_core_cosmetics_and_corvette(self):
        self.assertIn(('Boost speed', '+15.00%'), stats.details(item('^PHOTONIX_CORE'))['rows'])
        self.assertIn(('Boost manoeuvrability', '+5.00%'), stats.details(item('^T_BOBBLE_POLO'))['rows'])
        self.assertIn(('Cargo slots', '+8'), stats.details(item('^CV_INV4#00000'))['rows'])
        self.assertIn('Cargo Systems', catalog.info(item('^CV_INV4#00000'))['name'])
        self.assertIn(('Boost speed', '100'), stats.details(item('^SHIPJUMP1'))['rows'])

    def test_invalid_unknown_and_non_technology(self):
        for id in ('^UP_PULSE4#-1','^UP_PULSE4#100000','^UP_PULSE4#abc','^UP_PULSE4','^MODDED#00000'):
            self.assertEqual([], stats.details(item(id))['rows'])
        self.assertEqual([], stats.details({'Id':'^UP_PULSE4#00000','Type':{'InventoryType':'Product'}})['rows'])

    def test_damage_incomplete_and_read_only(self):
        value=item('^UP_PULSE4#99999');value.update(DamageFactor=.2,FullyInstalled=False)
        before=copy.deepcopy(value);detail=stats.details(value)
        self.assertEqual(value,before)
        self.assertTrue(any('inactive' in n for n in detail['notes']))
        self.assertTrue(any('Incomplete' in n for n in detail['notes']))

    def test_equipment_reference(self):
        reference = stats.reference(stats.EQUIPMENT_ARCHIVE)
        for entry in catalog.EQUIPMENT_TECHNOLOGY:
            identifier = entry['id']
            self.assertIn(identifier, reference)
            suffix = '#99999' if entry['procedural'] else ''
            result = stats.details(item('^' + identifier + suffix))
            self.assertFalse(any('unavailable' in n or 'could not' in n for n in result['notes']), identifier)
        self.assertIn(('Projectile Damage', '180'), stats.details(item('^BOLT'))['rows'])
        self.assertIn(('Jetpack Tank', '2.75'), stats.details(item('^JET1'))['rows'])
        for identifier in ('UP_JET4', 'UP_BOLT4'):
            rows = [stats.details(item('^' + identifier + suffix))['rows'] for suffix in ('#00000', '#00001')]
            self.assertTrue(all(rows))
            self.assertNotEqual(*rows)

    def test_all_supported_catalog_entries_and_boundaries(self):
        reference=stats.reference()
        for entry in catalog.CATALOGUE:
            if entry['type']!='Technology':continue
            id=entry['id']
            if id.startswith('A_'):
                self.assertNotIn(id,reference);continue
            self.assertIn(id,reference)
            for seed in ('00000','54321','99999') if reference[id]['procedural'] else ('',):
                result=stats.details(item('^'+id+('#'+seed if seed else '')))
                self.assertFalse(any('could not' in n or 'unavailable' in n for n in result['notes']), id)
        self.assertLessEqual(stats.seed_table.cache_info().currsize,4)

if __name__=='__main__': unittest.main()
