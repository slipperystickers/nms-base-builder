"""Kinematic character in a static, Z-up walk preview. No Blender scene writes."""
from math import ceil, exp, sqrt

from mathutils import Vector


_UP = Vector((0, 0, 1))
_DOWN = Vector((0, 0, -1))
# Directions on the leading half of the body. The side probes also detect
# thin, oblique walls that a single centre ray would only hit too late.
_FAN = ((1, 0), (.8, .6), (.8, -.6), (.28, .96), (.28, -.96))
_COMPASS = ((1, 0), (0, 1), (-1, 0), (0, -1))
# Vanilla GCPLAYERGLOBALS uses a 45 degree slope limit and the same ground
# speeds for every race. Keep a small epsilon for single precision normals.
_SLOPE = sqrt(.5) - 1e-5
_SLOW, _WALK, _SPRINT = 2., 4.4, 8.


def walkable(normal):
    # Mirroring and double-sided ship panels both occur in user builds.
    return normal is not None and abs(normal.z) >= _SLOPE


class Walker:
    """A feet position, velocity and camera against a BVH-compatible ray caster.

    Body clearances scale with standing height. Speeds are metres/s. The
    caller supplies a floor hit when creating or relocating the character.
    """
    def __init__(self, world, feet, height):
        self.world = world
        self.height = h = max(.01, float(height))
        self.radius = .15 * h
        self.eye_height = .9 * h
        self._step_height = .21 * h
        self._skin = .003 * h
        self._footprint = (Vector((0, 0, 0)),) + tuple(
            Vector((x, y, 0)) * (.76 * self.radius) for x, y in _COMPASS)
        self.thrust = 1.
        self.boost_speed = 1.
        self.fuel_seconds = 10.
        self.recharge_seconds = 2.
        self.place(feet)

    def place(self, point):
        self.feet = Vector(point)
        self.spawn = self.feet.copy()
        self.velocity = Vector((0, 0, 0))
        self.grounded = True
        self.fuel = 1.0
        self.jetpack = False
        self._empty = False
        self._step_offset = 0.
        self.camera_distance = 0.
        self._arm = None
        self._shoulder = 0.
        self._slope = None
        self._safe = self.feet.copy()
        self._checked = self.feet.copy()
        self._ignition = 0.
        self._dt = 0.

    @property
    def speed(self):
        return sqrt(self.velocity.x**2 + self.velocity.y**2)

    def _headroom(self, feet, rise=0.):
        # Test the full upper body, not just the eye. Upward sweeps also
        # detect a wafer-thin shelf a horizontal cast could pass under.
        # Leave ankle clearance even at takeoff. On a ramp the uphill
        # footprint sample starts *below* the local deck otherwise.
        base = self._step_height
        origin = feet + _UP * base
        length = self.height + rise + self._skin - base
        clearance = rise
        for offset in self._footprint:
            hit, _, _, distance = self.world.ray_cast(origin + offset, _UP, length)
            if hit is not None:
                length = min(length, distance)
                clearance = base + length - self.height - self._skin
        return clearance

    def can_place(self, point):
        """Check the space above a picked floor point before committing it."""
        feet = Vector(point)
        if self._headroom(feet) < -self._skin:
            return False
        for level in (.23, .55, .96):
            center = feet + _UP * (level * self.height)
            for x, y in _COMPASS:
                for direction in (Vector((x, y, 0)), Vector((x-y, y+x, 0)).normalized()):
                    hit, normal, _, _ = self.world.ray_cast(center, direction, self.radius)
                    if hit is not None and not walkable(normal):
                        return False
        return True

    def _slide(self, movement):
        """Sweep a vertical body and slide the remaining travel along walls."""
        pos = self.feet.copy()
        h = self.height
        # When grounded, a riser shorter than the step allowance is climbable.
        levels = (self._step_height + self._skin, .54*h, .84*h, h - self._skin)
        if not self.grounded:
            levels = (self._skin, .29*h, .57*h, .83*h, h - self._skin)
        for _ in range(3):
            length = movement.length
            if length < h * 1e-6:
                break
            forward = movement / length
            side = Vector((-forward.y, forward.x, 0))
            fraction, wall = 1., None
            for a, b in _FAN:
                ray = forward*a + side*b
                reach = self.radius + length + self._skin
                for level in levels:
                    hit, normal, _, distance = self.world.ray_cast(pos + _UP*level, ray, reach)
                    if hit is None:
                        continue
                    if normal.dot(ray) > 0:
                        normal = -normal
                    if normal.z >= _SLOPE:
                        continue
                    n = Vector((normal.x, normal.y, 0)).normalized()
                    travel = -movement.dot(n)
                    if travel < length * 1e-5:
                        continue
                    # Project the hit onto the contact normal so grazing a
                    # wall preserves exactly the same clearance as facing it.
                    room = max(0., -distance*ray.dot(n) - self.radius)
                    if room < fraction*travel:
                        fraction, wall = room/travel, n
            pos += movement * fraction
            if wall is None:
                break
            movement = (movement - wall * movement.dot(wall)) * (1 - fraction)
            self.velocity -= wall * min(0., self.velocity.dot(wall))
        return pos

    def _floor(self, position, descent):
        # A falling player still has *horizontal* velocity. Start above the
        # rise covered this step or an uphill deck will already be behind
        # the first probe. Sweep all the way to the predicted landing height.
        follow = self.grounded or self._slope is not None
        lip = self._step_height if follow else (position-self.feet).length + self._skin*2
        origin = position + _UP * lip
        down = lip + self._skin + (max(descent, lip) if follow else descent)
        if down <= 0:
            return None, None
        best, steep = None, None
        for offset in self._footprint:
            hit, normal, _, _ = self.world.ray_cast(origin + offset, _DOWN, down)
            if hit is None or abs(normal.z) < .01:
                continue
            if walkable(normal):
                # Project an edge probe back to the centre so feet follow
                # the ramp, without per-tick jumps at panel edges.
                level = hit.z + normal.dot(offset) / normal.z
                # A gentle takeoff may rise less than the ray tolerance
                # in a single frame. Never re-catch the launch deck then.
                if descent < 0 and level <= self.feet.z + self._skin:
                    continue
                if not (origin.z-down <= level <= origin.z):
                    continue
                if not offset.length_squared and follow:
                    return level, None
                if best is None or level > best:
                    best, steep = level, None
            elif descent >= 0 and (best is None or hit.z > best):
                # A steep hull cannot support walking, but is still solid.
                # Catch the high side of the body and slide away next tick.
                best, steep = hit.z, normal if normal.z > 0 else -normal
        return best, steep

    def _recover(self):
        # An overlapping hull seam can put a surface inside the body. Try
        # lifting just above that local lip before falling back to a known
        # standing position. Never use this path for ordinary wall contact.
        h = self.height
        high = self.feet + _UP * (.45*h)
        hit, n, _, _ = self.world.ray_cast(high, _DOWN, .45*h)
        if hit is not None and walkable(n) and self.can_place(hit):
            self.feet = hit
        else:
            self.feet = self._safe.copy()
        self._slope = None
        self.velocity.zero()
        self.grounded = True
        self._step_offset = 0.

    def _tick(self, dt, target, thrust):
        h = self.height
        v = self.velocity
        self.jetpack = thrust and self.fuel > 0. and not self._empty
        if self.jetpack:
            self.grounded = False
            self._slope = None
            self.fuel = max(0., self.fuel - dt / max(.01, self.fuel_seconds))
            if self.fuel < 1e-8:
                self.fuel = 0.
                self._empty = True
            self._ignition += dt
            # A brief launch impulse, then sustained lift against vertical
            # drag. Integrate drag analytically for consistent short boosts.
            force = 60. if self._ignition <= .4 + 1e-8 else 30.
            terminal = (force - 18.) * self.thrust / 2.2
            v.z = min(30., terminal + (v.z-terminal)*exp(-2.2*dt))
        else:
            self._ignition = 0.
            if self.grounded or not thrust:
                rate = (1. if self.grounded else .5) / max(.01, self.recharge_seconds)
                self.fuel = min(1., self.fuel + dt*rate)
            if not self.grounded:
                v.z = max(-30., v.z - 18.*dt)

        # Ground drive, braking, and air control are distinct. Do not apply
        # ground traction on a steep face or allow sprinting up one.
        if self._slope is not None:
            downhill = Vector((self._slope.x, self._slope.y, 0.)).normalized()
            target = target + downhill * max(0., 2.*self._slope.z - target.dot(downhill))
        current = Vector((v.x, v.y, 0))
        if target.length_squared:
            if self.grounded:
                heading = target.normalized()
                lateral = current - heading*max(0., current.dot(heading))
                current -= lateral*(1.-exp(-5.5*dt))
                v.x, v.y = current.x, current.y
            change = target - current
            acceleration = (31. if self.jetpack else 22. if self.grounded else 8.8) * dt
            if change.length > acceleration:
                change.length = acceleration
            v += change
        else:
            decay = exp(-(11.5 if self.grounded else 2.2)*dt)
            v.x *= decay
            v.y *= decay
            if self.speed < .02:
                v.x = v.y = 0.
        movement = Vector((v.x, v.y, 0)) * dt
        if self.grounded and not movement.length_squared:
            return
        position = self._slide(movement)
        rise = v.z * dt
        floor, steep = self._floor(position, -rise)
        if floor is not None:
            rise = floor - position.z
        # Test stairs and uphill decks from the new level. On a fast
        # ascent the next panel can already be above the old ankle height.
        clearance = (self._headroom(position + _UP*rise) if floor is not None and rise > 0.
                     else self._headroom(position, max(0., rise)))
        if clearance < -self._skin:
            # A low overhang blocks horizontal travel. Still let gravity
            # or a jetpack act, even if the original motion was diagonal.
            position = self.feet.copy()
            v.x = v.y = 0.
            rise = v.z * dt
            floor, steep = self._floor(position, -rise)
            clearance = self._headroom(position, max(0., rise))
            if clearance < -self._skin:
                self._recover()
                return
        self._slope = steep
        if floor is not None:
            if self.grounded:
                self._step_offset += position.z - floor
                self._step_offset = min(.2*h, max(-.2*h, self._step_offset))
            position.z = floor
            if self.jetpack and v.z > 0:
                # Keep accelerating while skimming a rising hull.
                self.grounded = False
            else:
                v.z = 0.
                self.grounded = steep is None
        else:
            self.grounded = False
            if rise > clearance:
                rise = max(0., clearance)
                v.z = 0.
            position.z += rise
        self.feet = position
        if self.grounded and (position-self._checked).length > .5*h:
            self._checked = position.copy()
            if self.can_place(position):
                self._safe = position.copy()
        ground = getattr(self.world, 'ground', None)
        if self.feet.z < (ground - h if ground is not None else self.spawn.z - 30*h):
            self.place(self.spawn)

    def advance(self, dt, wish, sprint=False, jump=False, *, thrust=False, slow=False):
        """Advance by seconds. Jump is a press, thrust is a held button."""
        dt = min(.15, max(0., dt))
        if not dt:
            return
        self._dt = dt
        if not thrust:
            self._empty = False
        if jump and self.grounded:
            self.velocity.z = 6.4
            self.grounded = False
        direction = Vector((wish[0], wish[1], 0))
        if direction.length_squared > 1:
            direction.normalize()
        speed = _SLOW if slow else _SPRINT if sprint else _WALK
        if thrust and self.fuel and not self._empty:
            speed = 5.*self.boost_speed
        target = direction * speed
        # Even the shortest preset sprinting or boosting at low frame rates
        # must not travel a whole body radius in one horizontal collision test.
        count = ceil(dt * max(30, max(speed, self.speed) / (.85*self.radius)))
        for _ in range(count):
            self._step_offset *= exp(-18 * dt / count)
            self._tick(dt/count, target, thrust)

    def camera(self, look, third, distance, shoulder=0.):
        """World-space eye or obstruction-limited third-person camera."""
        # A step down should never carry the eye through a low ceiling.
        lift = self._step_offset
        if lift > .05*self.height:
            limit = self._headroom(self.feet, lift)
            lift = min(lift, .05*self.height + max(0., limit))
        eye = self.feet + _UP * (self.eye_height + lift)
        if not third or distance <= 0.:
            self._arm = None
            self.camera_distance = self._shoulder = 0.
            return eye
        h = self.height
        backward = -Vector(look).normalized()
        right = _UP.cross(backward)
        if right.length_squared < 1e-8:
            right = Vector((1, 0, 0))
        right.normalize()
        up = right.cross(backward)
        safe = distance
        # A small near-plane footprint stops the viewport poking through
        # corners. Retract instantly but ease back out after passing a wall.
        pad = .06*h
        for origin in (eye, eye+right*pad, eye-right*pad, eye+up*pad, eye-up*pad):
            hit, _, _, depth = self.world.ray_cast(origin, backward, safe+pad)
            if hit is not None:
                safe = max(0., min(safe, depth-pad))
        if self._arm is None or safe <= self._arm:
            self._arm = safe
        else:
            self._arm += (safe - self._arm) * (1-exp(-12*self._dt))
        self.camera_distance = self._arm if self._arm >= .3*h else 0.
        center = eye + backward * self.camera_distance
        if not shoulder or not self.camera_distance:
            self._shoulder = 0.
            return center
        side = right if shoulder > 0 else -right
        offset = abs(shoulder) * min(1., self.camera_distance/h)
        # Slide inward at narrow doors. Check the view back to the player
        # too, because an inside corner can block just the diagonal.
        for origin in (center, center+up*pad, center-up*pad):
            hit, _, _, depth = self.world.ray_cast(origin, side, offset+pad)
            if hit is not None:
                offset = max(0., min(offset, depth-pad))
        diagonal = center+side*offset-eye
        if offset and self.world.ray_cast(eye, diagonal.normalized(), diagonal.length+pad)[0] is not None:
            offset = 0.
        if not self._dt or offset <= self._shoulder:
            self._shoulder = offset
        else:
            self._shoulder += (offset-self._shoulder)*(1-exp(-12*self._dt))
        return center + side*self._shoulder
