import copy, math, time, unittest
from test_ship_technology_stats import load, item
finder=load('ship_roll_finder')

class RollFinderTests(unittest.TestCase):
    def test_all_seeds_sorted_by_shown_combination_and_promoted_priority(self):
        original=item('^UP_PULSE4#00000',Index={'X':2,'Y':3},Amount=7,MaxAmount=100)
        before=copy.deepcopy(original);start=time.perf_counter()
        search=finder.RollSearch(original,('Main',0,'Inventory_TechOnly',(2,3)))
        self.assertEqual(len(search.order),100000)
        self.assertEqual(set(search.order),set(range(100000)))
        self.assertEqual(original,before)
        names=[c['id'] for c in search.columns];boost=names.index('Ship_Boost');turn=names.index('Ship_BoostManeuverability')
        self.assertEqual(search.priority[:2],[boost,turn])
        first=search.order[0]
        self.assertEqual(search.keys[first][boost],25.0)
        tied=[i for i,k in enumerate(search.keys) if k[boost]==25.0]
        self.assertEqual(search.keys[first][turn],max(search.keys[i][turn] for i in tied))
        candidate=search.selected;search.resort(turn)
        self.assertEqual(search.priority[:2],[turn,boost])
        self.assertEqual(search.selected,candidate) # sorting must not silently choose a different roll
        priority=search.priority
        keys=[tuple(search.keys[i][j] for j in priority) for i in search.order]
        self.assertTrue(all(a>=b for a,b in zip(keys,keys[1:])))
        search.scroll(200000,19);self.assertEqual(search.offset,99981)
        search.scroll(-200000,19);self.assertEqual(search.offset,0)
        print('Full 100k search plus re-sort:',round(time.perf_counter()-start,3),'seconds')

    def test_reductions_and_missing_x_class_stats(self):
        search=finder.RollSearch(item('^UP_PULSEX#00000'),('Main',0,'Inventory_TechOnly',(0,0)))
        col=next(i for i,c in enumerate(search.columns) if c['id']=='Ship_PulseDrive_MiniJumpFuelSpending')
        search.resort(col)
        values=[search.keys[i][col] for i in search.order]
        self.assertTrue(all(a>=b for a,b in zip(values,values[1:])))
        chosen=search.order[0];c=search.columns[col]
        self.assertLess(search.rows[chosen][col],search.rows[0][col])
        self.assertTrue(finder.value_text(c,search.rows[chosen][col]).startswith('+'))
        self.assertEqual(finder.value_text(c,float('nan')),'—')
        self.assertEqual(values[-1],-math.inf)

    def test_only_seed_changes_and_stale_target_is_rejected(self):
        original=item('^UP_PULSE4#00001',Amount=7,MaxAmount=100,Index={'X':0,'Y':0},Extra={'keep':3})
        target=('Main',0,'Inventory_TechOnly',(0,0));search=finder.RollSearch(original,target)
        before=copy.deepcopy(original);replacement=search.replacement(original,target)
        self.assertEqual(original,before)
        self.assertNotEqual(replacement['Id'],original['Id'])
        replacement['Id']=original['Id'];self.assertEqual(replacement,original)
        for bad,target2 in [(item('^UP_PULSE4#00002'),target),(original,('Main',1,'Inventory_TechOnly',(0,0)))]:
            with self.assertRaises(ValueError):search.replacement(bad,target2)

    def test_fixed_and_unknown_items_cannot_open(self):
        for id in ['^SHIPJUMP1','^UNKNOWN#00000']:
            self.assertFalse(finder.supported(item(id)))
            with self.assertRaises(ValueError):finder.RollSearch(item(id),None)

if __name__=='__main__':unittest.main()
