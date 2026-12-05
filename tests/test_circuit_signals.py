"""Exercise exported circuit topologies with bidirectional contacts and a one-tick control delay."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder'))
import circuit_plans as p


class Grid:
    def __init__(self, kind, seconds=5, increment=1, **options):
        self.parts = p.build_plan(kind, seconds, increment, **options).devices
        self.powered = set()
        self.tick()
        self.tick()

    def tick(self, *pressed):
        edges = []
        for d in self.parts:
            if d.part in (p.AUTO, p.INV):
                closed = (d.pins[p.CTRL] in self.powered) == (d.part == p.AUTO)
            else:
                closed = d.part in (p.BUTTON, p.SWITCH) and d.label in pressed
            if closed:
                edges.append((d.pins[p.FEED], d.pins[p.OUT]))
        high = {'power'}
        while True:
            count = len(high)
            for a,b in edges:
                if a in high or b in high:
                    high.update((a,b))
            if len(high) == count:
                break
        self.powered = high
        return tuple(d.pins[p.FEED] in high for d in self.parts if d.part in (p.BLUE,p.GREEN,p.AMBER))

    def settle(self, *pressed):
        for _ in range(6):
            lamps = self.tick(*pressed)
        return lamps


class Signals(unittest.TestCase):
    def test_step_sequencer(self):
        for count in range(2, p.MAX_SEQUENCER_STEPS + 1):
            for loop in (False, True):
                with self.subTest(count=count, loop=loop):
                    grid = Grid('SEQUENCER', steps=count, loop=loop)
                    def output(step):
                        return tuple(i == step for i in range(count))
                    self.assertEqual(grid.settle(), output(0))
                    for pulse in range(1, count*2+1):
                        expected = output(pulse % count if loop else min(pulse, count-1))
                        grid.tick('Next')
                        if pulse % 2:
                            self.assertEqual(grid.settle('Next'), expected)
                        self.assertEqual(grid.settle(), expected)
                    grid.tick('Reset', 'Next')
                    self.assertEqual(grid.settle(), output(0))
                    grid.tick('Next')
                    self.assertEqual(grid.settle(), output(1))
                    grid.tick('Reset')
                    self.assertEqual(grid.settle(), output(0))
                    # A connected clock can pulse on every other tick.
                    for _ in range(count + 1):
                        grid.tick('Next')
                        grid.tick()
                    self.assertEqual(grid.settle(), output(1 if loop else count-1))

    def test_clocks(self):
        for kind in ('BLINK','ALTERNATE'):
            g = Grid(kind)
            sequence = [g.tick('Run') for _ in range(7)]
            self.assertEqual([v[0] for v in sequence], [True,False,True,False,True,False,True])
            if kind == 'ALTERNATE':
                self.assertTrue(all(a != b for a,b in sequence))
            self.assertFalse(any(g.settle()))

    def test_timer_and_chase(self):
        for seconds in (1,5,60):
            g = Grid('TIMER',seconds)
            self.assertEqual(g.tick('Start'),(False,))
            self.assertEqual([g.tick()[0] for _ in range(seconds+1)], [False]*(seconds-1)+[True,False])
        g = Grid('CHASE')
        g.tick('Start')
        for i in range(4):
            self.assertEqual(g.tick(),tuple(n==i for n in range(4)))
        self.assertFalse(any(g.tick()))

    def test_counter_and_memory(self):
        g = Grid('COUNTER')
        for cycle in range(2):
            for n in (1,2,3,3):
                g.tick('Count')
                self.assertEqual(g.settle(),tuple(i<n for i in range(3)))
            g.tick('Reset')
            self.assertFalse(any(g.settle()))
        g = Grid('MEMORY')
        for _ in range(2):
            g.tick('Set')
            self.assertEqual(g.settle(),(True,))
            g.tick('Reset')
            self.assertEqual(g.settle(),(False,))

    def test_ram(self):
        g = Grid('RAM')
        bits = [False, False]
        for addr, val in [(0,1),(1,1),(0,0),(1,0),(1,1),(0,1),(1,0)]:
            toggles = (['Address'] if addr else []) + (['Data'] if val else [])
            g.settle(*toggles)
            g.tick(*toggles,'Write')
            bits[addr] = bool(val)
            self.assertEqual(g.settle(*toggles), (*bits,bits[addr]))
            for read in (0,1):
                self.assertEqual(g.settle(*(['Address'] if read else [])),(*bits,bits[read]))



    def test_momentary_controls(self):
        for kind, names in [('TOGGLE', ['Toggle']*4), ('THREE_WAY', ['Ramp','Bridge','Corridor','Ramp'])]:
            g = Grid(kind)
            for i, name in enumerate(names):
                self.assertEqual(g.settle(name), (not bool(i % 2),))
                self.assertEqual(g.settle(), (not bool(i % 2),))
        for seconds in (1,2,5,60):
            g = Grid('HOLD',seconds)
            for _ in range(2):
                self.assertEqual(g.tick('Start'), (True,))
                for t in range(1,seconds+1):
                    self.assertEqual(g.tick(), (t < seconds,))

    def test_airlock(self):
        import itertools
        for first, second in itertools.product([('Inner request',),('Outer request',),
                                                ('Inner request','Outer request')],repeat=2):
            for gap in range(1,9):
                g = Grid('AIRLOCK')
                seen = []
                for t in range(22):
                    opened = g.tick(*(first if t==0 else second if t==gap else ()))
                    self.assertFalse(all(opened))
                    self.assertEqual(opened,tuple(net+' closed' not in g.powered for net in ('Inner','Outer')))
                    if any(opened) and seen and any(seen[-1]):
                        self.assertEqual(opened,seen[-1])  # closed interval when changing sides
                    seen.append(opened)
                self.assertFalse(any(seen[-1]))
                if first==second:
                    self.assertIn((True,False) if 'Inner request' in first else (False,True), seen)
                    if len(first)==2:
                        self.assertNotIn((False,True),seen)

    def test_scoreboard(self):
        from math import gcd
        shapes = ['abcdef','bc','abdeg','abcdg','bcfg','acdfg','acdefg','abc','abcdefg','abcdfg']
        for digits, kind in [(1,'SCORE1'),(2,'SCORE2')]:
            modulus = 10**digits
            for step in range(1,modulus):
                g = Grid(kind, increment=step)
                panels = [device for device in g.parts if device.part == 'L_FLOOR_Q']
                self.assertEqual(len(panels),14*digits)
                for press in range(modulus//gcd(step,modulus)+1):
                    score = press*step % modulus
                    for device in panels:
                        place, _, segment, _, _ = device.label.split()
                        digit = score%10 if place=='Ones' else score//10
                        self.assertEqual(device.pins[p.FEED] in g.powered, segment in shapes[digit],
                                         (kind, step, score, segment))
                    g.tick('Score')
                    if press==0:  # Holding an external trigger still counts only once.
                        g.settle('Score')
                    for _ in range(4):
                        g.tick()



if __name__ == '__main__':
    unittest.main()
