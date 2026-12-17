"""BBE's self-contained movement keys. Distances are fractions of leg length."""
from math import asin, exp, pi, sin, tau
from typing import NamedTuple


class Stride(NamedTuple):
    period: float
    pace: float
    reach: float
    clearance: float
    lean: float
    arm: float
    elbow: float


WALK = Stride(.96, 2., .415, .105, .06, .33, .40)
JOG = Stride(.74, 4.4, .46, .29, .17, .53, 1.13)
RUN = Stride(.60, 8., .49, .405, .29, .73, 1.32)
REVERSE = Stride(.91, 2.15, .34, .13, .028, .29, .61)
SIDE = Stride(.72, 4.4, .365, .185, .088, .35, .85)
DIAGONAL = Stride(.74, 4.4, .425, .235, .125, .46, 1.05)
BACK_SIDE = Stride(.9, 2.15, .33, .12, .045, .27, .64)
GROUND = dict(Walk=WALK, Jog=JOG, Sprint=RUN, Back=REVERSE, Left=SIDE, Right=SIDE,
              ForwardLeft=DIAGONAL, ForwardRight=DIAGONAL, BackLeft=BACK_SIDE, BackRight=BACK_SIDE)
DIRECTIONS = ('Jog', 'ForwardRight', 'Right', 'BackRight', 'Back', 'BackLeft', 'Left', 'ForwardLeft')
BOOST = ('JetForward', 'JetForwardRight', 'JetRight', 'JetBackRight',
         'JetFullBack', 'JetBackLeft', 'JetLeft', 'JetForwardLeft')
JUMP = ('JumpForward', 'JumpRight', 'JumpBack', 'JumpLeft')


def choose(current, speed, grounded, jetpack, vertical, side, backwards):
    angle = asin(min(1., max(-1., side / max(speed, .001))))
    if backwards:
        angle = pi - angle
    index = round(angle * 4 / pi) % 8
    if not grounded:
        if jetpack:
            if speed < .5:
                return 'Jet'
            return 'JetFullForward' if index == 0 and speed > 4.65 else BOOST[index]
        if vertical <= 0.:
            return 'Fall'
        return 'Jump' if speed < .5 else JUMP[round(angle * 2 / pi) % 4]
    if speed < .12:
        return 'Idle'
    if index:
        return DIRECTIONS[index]
    if speed < (2.85 if current == 'Walk' else 2.55):
        return 'Walk'
    return 'Sprint' if speed > (5.25 if current == 'Sprint' else 5.65) else 'Jog'


# One continuous loop, from initial contact through loading, mid-stance,
# push-off and recovery. Both legs use the same clock half a cycle apart.
_TRAVEL = (1., .5, 0., -.5, -1., -.89, .02, .85)
_HEIGHT = (0., 0., 0., 0., 0., .82, .88, .32)
_TRAIL = (0., 0., 0., 0., 0., .99, .62, .12)
_SWING = (.93, .82, .15, -.57, -.93, -.82, -.15, .57)
_LAUNCH = (0., .36, .84, 1., .92, .79, .66, .57)


def _sample(keys, phase, loop=True):
    x = phase * (8 if loop else 7)
    n = int(x)
    t = x - n
    if loop:
        a,b,c,d = (keys[i % 8] for i in range(n-1, n+3))
    else:
        a,b,c,d = (keys[min(7, max(0, i))] for i in range(n-1, n+3))
    return b + .5*t*((c-a) + t*((2*a-5*b+4*c-d) + t*(3*(b-c)+d-a)))


class Cycles:
    def __init__(self):
        self.current = 'Idle'
        self.stride = WALK
        self.phase = self.elapsed = self.launch = self.bank = self.sway = 0.

    def update(self, dt, speed, grounded, jetpack, vertical, side, backwards):
        state = choose(self.current, speed, grounded, jetpack, vertical, side, backwards)
        if state != self.current:
            if state in GROUND and self.current not in GROUND:
                self.phase = 0.
            if not (state.startswith('Jump') and self.current.startswith('Jump')):
                self.elapsed = 0.
            self.current = state
        self.elapsed += dt
        k = 1. - exp(-16.*dt)
        target = GROUND.get(state, self.stride)
        if self.stride != target:
            self.stride = Stride(*(a + (b-a)*k for a,b in zip(self.stride, target)))
        if state in GROUND:
            self.phase = (self.phase + dt/self.stride.period * min(1.2, speed/self.stride.pace)) % 1.
        self.launch = _sample(_LAUNCH, min(1., self.elapsed/.39), False) if state.startswith('Jump') else 0.
        self.bank += ((side / max(speed,.01) if jetpack else 0.) - self.bank) * k
        self.sway = sin(tau * self.elapsed * .82) if jetpack else 0.

    def foot(self, phase):
        trail = max(0., min(1., (self.stride.pace-2.) / 3.))
        height = 0.
        if phase > .5:
            height = max(0., (1.-trail)*_sample(_HEIGHT, phase) + trail*_sample(_TRAIL, phase))
        return _sample(_TRAVEL, phase), height*self.stride.clearance

    @property
    def swing(self):
        return _sample(_SWING, self.phase)
