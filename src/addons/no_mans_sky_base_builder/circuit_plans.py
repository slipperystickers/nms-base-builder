"""Native NMS components. Each named net joins exactly the listed sockets."""
from collections import defaultdict
from dataclasses import dataclass

FEED, OUT, CTRL = 'POWER_A', 'POWER_B', 'POWER_C'
AUTO, INV = 'U_TRANSISTOR2', 'U_TRANSISTOR1'
BUTTON, SWITCH = 'U_SWITCHBUTTON', 'U_SWITCHWALL'
GEN = 'U_BIOGENERATOR'
BLUE, AMBER, GREEN = 'WALLLIGHTBLUE', 'WALLLIGHTYELLOW', 'WALLLIGHTGREEN'
MAX_SEQUENCER_STEPS = 16

CATALOG = {
    'BLINK': ('Blink light', 'Turn on Run. The lamp alternates one tick on and one tick off.'),
    'ALTERNATE': ('Alternating lights', 'Turn on Run. Blue and amber take turns on successive clock ticks.'),
    'TIMER': ('Delay timer', 'Press Start. The lamp pulses once after the selected delay.'),
    'CHASE': ('Chase lights', 'Press Start to send a pulse along four lamps, one lamp per tick.'),
    'COUNTER': ('Three-count tally', 'Press Count once per event. One more lamp stays lit each time, up to three. Press Reset to clear.'),
    'MEMORY': ('One-bit memory', 'Press Set and release. The lamp remembers until you press Reset or remove power.'),
    'RAM': ('Two-address RAM', 'Select address 0 or 1, set Data, then press Write. The blue lamp reads the selected bit.'),
    'TOGGLE': ('Push-on / push-off', 'Press the same button to turn the lamp on or off.'),
    'THREE_WAY': ('Three-location light control', 'Any of the three buttons toggles the shared lamp.'),
    'HOLD': ('Adjustable hold timer', 'Press Start for immediate light. The duration is set below. Press again after the lamp goes out.'),
    'AIRLOCK': ('Two-door airlock', 'Request either door. Both stay closed during changeover. Inner has priority on a tie.'),
    'SCORE1': ('One-digit scoreboard', 'Press Score to add points. The floor-panel display wraps after 9.'),
    'SCORE2': ('Two-digit scoreboard', 'Press Score to add points. The floor-panel display wraps after 99.'),
    'AND': ('AND gate', 'The output lights when both A and B are on.'),
    'OR': ('OR gate', 'The output lights when A, B, or both are on.'),
    'NOT': ('NOT gate', 'The output lights when A is off.'),
    'NAND': ('NAND gate', 'The output stays lit until both A and B are on.'),
    'NOR': ('NOR gate', 'The output lights when both A and B are off.'),
    'XOR': ('XOR gate', 'The output lights when exactly one input is on.'),
    'XNOR': ('XNOR gate', 'The output lights when A and B match, both on or both off.'),
    'SEQUENCER': ('Step sequencer', 'Starts on step 1. Press Next or pulse its output socket to advance. Press Reset to return to step 1.'),
}

# Contacts in a tuple are in series. Tuples feed the output in parallel.
GATE_TERMS = {
    'AND': (('A', 'B'),),
    'OR': (('A',), ('B',)),
    'NOT': (('!A',),),
    'NAND': (('!A',), ('!B',)),
    'NOR': (('!A', '!B'),),
    'XOR': (('A', '!B'), ('!A', 'B')),
    'XNOR': (('A', 'B'), ('!A', '!B')),
}


@dataclass
class Device:
    label: str
    part: str
    x: int
    y: int
    pins: dict
    z: float = 0
    wall_panel: bool = False


class Plan:
    def __init__(self):
        self.devices = []
        self.add('Power', GEN, -2, 0, 'power')

    def add(self, label, part, x, y, feed, output=None, control=None):
        pins = {FEED: feed}
        if output is not None:
            pins[OUT] = output
        if control is not None:
            pins[CTRL] = control
        self.devices.append(Device(label, part, x, y, pins))

    def nets(self):
        nets = defaultdict(list)
        for index, device in enumerate(self.devices):
            for pin, net in device.pins.items():
                nets[net].append((index, pin))
        return nets

    def memory_cell(self, x, y, bit, set_net, reset_net):
        # All drivers draw from the reset-controlled supply. Isolating Set
        # prevents the stored bit from feeding back into the write signal.
        supply = bit + ' supply'
        self.add(bit + ' reset gate', INV, x, y, 'power', supply, reset_net)
        self.add(bit + ' set gate', AUTO, x + 1, y, supply, bit, set_net)
        self.add(bit + ' hold', AUTO, x + 2, y, supply, bit, bit)


def build_plan(kind, seconds=5, increment=1, *, steps=4, loop=True):
    plan = Plan()
    add = plan.add
    if kind in ('BLINK', 'ALTERNATE'):
        add('Run', SWITCH, 0, 0, 'power', 'run')
        add('Clock', INV, 1, 0, 'run', 'clock', 'clock')
        add('Phase A', BLUE, 2, 0, 'clock')
        if kind == 'ALTERNATE':
            add('Next tick', AUTO, 1, 1, 'run', 'next', 'clock')
            add('Phase B', AMBER, 2, 1, 'next')
    elif kind in ('TIMER', 'CHASE'):
        count = seconds if kind == 'TIMER' else 4
        if not 1 <= count <= 60:
            raise ValueError('Choose a delay from 1 to 60 seconds.')
        add('Start', BUTTON, 0, 0, 'power', 'start')
        previous = 'start'
        for i in range(count):
            # Fold long delays into rows so all gates are within a walkable area.
            row, col = divmod(i, 8)
            x = 1 + (7 - col if row % 2 else col)
            net = f'Tick {i + 1}'
            add(net, AUTO, x, row * 2, 'power', net, previous)
            if kind == 'CHASE' or i == count - 1:
                add(f'Lamp {i + 1}', BLUE, x, row * 2 + 1, net)
            previous = net
    elif kind == 'COUNTER':
        add('Count', BUTTON, 0, 0, 'power', 'pulse')
        add('Reset', BUTTON, 0, 1, 'power', 'reset')
        add('Count supply', INV, 1, 1, 'power', 'rail', 'reset')
        for i in range(1, 4):
            bit = f'Count {i}'
            # Give each stage its own pulse feed. A latched output must
            # never back-power the shared button bus through an open gate.
            pulse = f'Pulse {i}' if i > 1 else bit
            add(f'Pulse driver {i}', AUTO, 2, i, 'rail', pulse, 'pulse')
            if i > 1:
                add(f'Advance {i}', AUTO, 3, i, pulse, bit, f'Count {i - 1}')
            add(f'Hold {i}', AUTO, 4, i, 'rail', bit, bit)
            add(f'Lamp {i}', GREEN, 5, i, bit)
    elif kind == 'MEMORY':
        add('Set', BUTTON, 0, 0, 'power', 'set')
        add('Reset', BUTTON, 0, 1, 'power', 'reset')
        plan.memory_cell(1, 0, 'Q', 'set', 'reset')
        add('Stored bit', GREEN, 4, 0, 'Q')
    elif kind == 'RAM':
        add('Address', SWITCH, 0, 0, 'power', 'address')
        add('Data', SWITCH, 0, 1, 'power', 'data')
        add('Write', BUTTON, 0, 2, 'power', 'write')
        for i, select in enumerate((INV, AUTO)):
            bit, enable = f'Bit {i}', f'Write {i}'
            y = i * 3
            add(enable, select, 1, y, 'write', enable, 'address')
            add(f'Store one {i}', AUTO, 2, y, enable, bit + ' set', 'data')
            add(f'Store zero {i}', INV, 2, y + 1, enable, bit + ' reset', 'data')
            plan.memory_cell(3, y, bit, bit + ' set', bit + ' reset')
            add(f'Read {i}', select, 6, y, bit, 'read', 'address')
            add(f'Stored {i}', GREEN, 5, y + 1, bit)
        add('Read output', BLUE, 7, 1, 'read')
    elif kind in ('TOGGLE', 'THREE_WAY', 'HOLD', 'AIRLOCK', 'SCORE1', 'SCORE2'):
        add_controls(plan, kind, seconds, increment)
    elif kind == 'SEQUENCER':
        step_sequencer(plan, steps, loop)
    elif kind in GATE_TERMS:
        add('Input A', SWITCH, 0, 0, 'power', 'A')
        if kind != 'NOT':
            add('Input B', SWITCH, 0, 1, 'power', 'B')
        terms = GATE_TERMS[kind]
        width = len(terms[0])
        RelayBoard(plan, origin=(1, 0), columns=width).drive('Q', *terms)
        add('Output Q', GREEN, width + 1, 0, 'Q')
    else:
        raise ValueError('Unknown circuit.')
    return plan

# A term is a series of isolated relay contacts. Parallel terms implement OR.
# Only contact controls read the input nets, so feedback cannot energize another branch.
class RelayBoard:
    def __init__(self, plan, origin=(0, 4), columns=10):
        self.plan = plan
        self.origin = origin
        self.columns = columns
        self.count = 0

    def drive(self, output, *terms, supply='power'):
        for term in terms:
            feed = supply
            for i, signal in enumerate(term):
                row, col = divmod(self.count, self.columns)
                x = self.columns - 1 - col if row % 2 else col
                self.count += 1
                end = output if i == len(term)-1 else f'Link {self.count}'
                inverted = signal.startswith('!')
                self.plan.add(f'{output} relay {self.count}', INV if inverted else AUTO,
                              self.origin[0]+x, self.origin[1]+row, feed, end, signal.lstrip('!'))
                feed = end

    def rising_edge(self, signal, *conditions):
        self.drive('Previous input', (signal,))
        self.drive('Step', (signal, '!Previous input', *conditions))


def step_sequencer(plan, steps, loop):
    if not 2 <= steps <= MAX_SEQUENCER_STEPS:
        raise ValueError(f'Choose between 2 and {MAX_SEQUENCER_STEPS} steps.')
    plan.add('Next', BUTTON, 0, -3, 'power', 'input')
    plan.add('Reset', BUTTON, 2, -3, 'power', 'reset')
    plan.add('Memory supply', INV, 1, 2, 'power', 'memory power', 'reset')
    board = RelayBoard(plan)
    board.rising_edge('input', '!reset')

    # A prefix of powered bits records how many times Next has advanced.
    # All bits sample the previous tick together. Cutting their common supply
    # clears the prefix, so power-up and Reset both select the first output.
    bits = [f'Reached {i}' for i in range(2, steps + 1)]
    for i, bit in enumerate(bits):
        advance = ['Step']
        if i:
            advance.append(bits[i-1])
        if loop:
            advance.append('!' + bits[-1])
        board.drive(bit, ('!Step', bit), advance, supply='memory power')

    for i in range(steps):
        active = []
        if i:
            active.append(bits[i-1])
        if i < len(bits):
            active.append('!' + bits[i])
        output = f'Output {i+1}'
        board.drive(output, active)
        row, col = divmod(i, 8)
        plan.add(output, GREEN, col, -row, output)


def add_controls(plan, kind, seconds, increment):
    board = RelayBoard(plan)
    if kind in ('TOGGLE', 'THREE_WAY'):
        names = ('Toggle',) if kind == 'TOGGLE' else ('Ramp', 'Corridor', 'Bridge')
        for i, name in enumerate(names):
            plan.add(name, BUTTON, i*3, 0, 'power', 'input')
        board.rising_edge('input')
        board.drive('Lit', ('Lit', '!Step'), ('!Lit', 'Step'))
        plan.add('Light', BLUE, 2, 2, 'Lit')
    elif kind == 'HOLD':
        if not 1 <= seconds <= 60:
            raise ValueError('Choose a hold duration from 1 to 60 seconds.')
        plan.add('Start', BUTTON, 0, 0, 'power', 'Lit')
        if seconds > 1:
            previous = 'Lit'
            for i in range(1, seconds):
                stage = f'Elapsed {i}'
                # Gate every delay by Lit so the whole chain clears on release.
                board.drive(stage, (previous,) if i == 1 else (previous, 'Lit'))
                previous = stage
            board.drive('Lit', ('Lit', '!'+previous))
        plan.add('Courtesy light', BLUE, 2, 0, 'Lit')
    elif kind == 'AIRLOCK':
        for index, side in enumerate(('Inner', 'Outer')):
            request = side+' request'
            plan.add(request, BUTTON, 3, -1-index*6, 'power', request)
            window = [(request,)]
            for delay in range(1, 5):
                stage = f'{side} delay {delay}'
                board.drive(stage, window[-1])
                window.append((stage,))
            board.drive(side+' window', *window)
        board.drive('Inner grant', ('Inner window',))
        board.drive('Outer grant', ('Outer window', '!Inner window'))
        for i, side in enumerate(('Inner', 'Outer')):
            grant, past = side+' grant', side+' previous grant'
            board.drive(past, (grant,))
            board.drive(side+' closed', ('!'+grant,), ('!'+past,))
            board.drive(side+' open', (grant, past))
            plan.add(side+' door', 'T_GDOOR', 1, -2-i*4, side+' closed')
            plan.add(side+' open lamp', GREEN, 3, -2-i*4, side+' open')
    else:
        scoreboard(plan, board, 1 if kind == 'SCORE1' else 2, increment)


# Five Johnson-counter bits encode ten decimal states. Each tick shifts the
# word and complements the bit crossing the end (00000, 10000, 11000 ...).
# Signed bit numbers are the minimum contact terms for each lit segment.
SEGMENTS = {
    'a': ((-1,), (2, -4), (5,)),
    'b': ((-5,), (-2,)),
    'c': ((-2,), (3,)),
    'd': ((-1, -3), (2, -4), (2, 5)),
    'e': ((-3, 4), (-1, -5), (-1, 2), (2, -3)),
    'f': ((-1, -3), (2, 4)),
    'g': ((-3, 5), (2,)),
}
# Two square light-floor tiles per segment, viewed from the front (-Y).
TILES = {'a': ((1,6),(2,6)), 'b': ((3,5),(3,4)), 'c': ((3,2),(3,1)),
         'd': ((1,0),(2,0)), 'e': ((0,1),(0,2)), 'f': ((0,4),(0,5)),
         'g': ((1,3),(2,3))}
PANEL_SCALE = .60
PANEL_PITCH = 1.64


def bit(digit, signed):
    return ('!' if signed < 0 else '') + f'{digit} bit {abs(signed)}'


def shifted_bit(digit, index, step):
    wraps, offset = divmod(index-step, 5)
    return bit(digit, -(offset+1) if wraps % 2 else offset+1)


def scoreboard(plan, board, digits, increment):
    if not 1 <= increment < 10**digits:
        raise ValueError(f'Choose an increment from 1 to {10**digits-1}.')
    plan.add('Score', BUTTON, 0, -1, 'power', 'input')
    board.rising_edge('input')
    tens, ones = divmod(increment, 10)
    if digits == 2 and ones:
        # Carry is true for old ones >= 10 - ones. Decode before the Step edge.
        if ones < 5:
            terms = ((bit('Ones', -(5-ones)), bit('Ones', 5)),)
        elif ones == 5:
            terms = ((bit('Ones', 5),),)
        else:
            terms = ((bit('Ones', 10-ones),), (bit('Ones', 5),))
        board.drive('Carry', *terms)

    for place, digit in enumerate(('Ones', 'Tens')[:digits]):
        for i in range(5):
            output = bit(digit, i+1)
            terms = [('!Step', output)]
            if place == 1 and ones:
                terms.extend([('Step', '!Carry', shifted_bit(digit, i, tens)),
                              ('Step', 'Carry', shifted_bit(digit, i, tens+1))])
            else:
                terms.append(('Step', shifted_bit(digit, i, ones if place == 0 else tens)))
            board.drive(output, *terms)
        x_offset = (digits-1-place)*5
        for segment, patterns in SEGMENTS.items():
            net = f'{digit} segment {segment}'
            board.drive(net, *(tuple(bit(digit, v) for v in term) for term in patterns))
            for j, (col, row) in enumerate(TILES[segment]):
                # x/y use the standard relay grid. Height is measured in Blender units.
                plan.add(f'{net} tile {j+1}', 'L_FLOOR_Q', (x_offset+col)*PANEL_PITCH/1.8,
                         1.8, net)
                tile = plan.devices[-1]
                tile.z = (row+.5)*PANEL_PITCH
                tile.wall_panel = True

