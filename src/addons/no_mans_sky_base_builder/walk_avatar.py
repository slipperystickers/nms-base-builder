"""Viewport character for Walk Around. No Blender objects, actions or material edits.

The bundled pilot skins have a complete skeleton, unlike the static scale refs.
Repose the seated limbs once, then send only the moving bone matrices to the GPU.
Walk defaults to bundled movement cycles. Local tracks require an explicit override.
"""
import json
from math import acos, atan2, cos, exp, pi, sin, sqrt
from pathlib import Path

import numpy as np
from mathutils import Matrix, Vector

from .pilot_math import skinning
from . import walk_appearance


_RES = Path(__file__).parent / 'resources'
# Display colours for the suit shell. Boots, articulated fabric, faceplates
# and backpack details use separate finishes shared by all seven presets.
_PALETTE = {
    'ASTRO_DEFAULT': (.98, .49, .14),
    'ASTRO_ARMOURED': (.61, .42, .88),
    'GEK_DEFAULT': (.86, .47, .18),
    'KORVAX_DEFAULT': (.19, .72, .79),
    'VYKEEN_DEFAULT': (.82, .30, .17),
    'FOURTH_DEFAULT': (.62, .40, .86),
    'BUI_DEFAULT': (.22, .67, .58),
}
# The small palette drives the full skin via the nearest animated ancestor.
# Fingers travel with the hand. Jetpack and its attachments follow the chest.
_BONES = ('ROOT', 'spine_01', 'neck_01_01') + tuple(
    side + '_' + joint for side in ('l', 'r')
    for joint in ('leg_Hip', 'leg_Knee', 'leg_Ankle', 'arm_Shoulder', 'arm_Elbow', 'arm_Wrist'))
_LEFT, _RIGHT = 3, 9


def _clamp(v, lo=0., hi=1.):
    return min(hi, max(lo, v))


def _x(angle):
    return Matrix.Rotation(angle, 4, 'X')


def _y(angle):
    return Matrix.Rotation(angle, 4, 'Y')


def _z(angle):
    return Matrix.Rotation(angle, 4, 'Z')


def _around(center, rotation):
    return Matrix.Translation(center) @ rotation @ Matrix.Translation(-center)


def _frame(feet, forward):
    # The character faces local +Y. Keep the skeleton upright when looking up.
    direction = Vector((forward[0], forward[1], 0))
    if direction.length_squared < 1e-8:
        direction.y = 1
    x, y, _ = direction.normalized()
    return Matrix(((y, x, 0., feet[0]), (-x, y, 0., feet[1]),
                   (0., 0., 1., feet[2]), (0., 0., 0., 1.)))


def _bind(race, source):
    if race not in _PALETTE:
        raise ValueError('Choose a character reference to walk around.')
    manifest = json.loads((_RES / 'character_references/manifest.json').read_text())
    height = next(row['native_y_extent_m'] for row in manifest['models']
                  if row['race'] == race and row['pose'] == 'STANDING')
    path = (source[0] if source else _RES) / 'pilot_references' / (race + '.skin.npz')
    with np.load(path, allow_pickle=False) as archive:
        asset = {key: archive[key] for key in archive.files}
    pose = skinning.apply_solver_pose(asset)
    names = [str(n).removeprefix('player01_').removesuffix('SHJnt') for n in asset['names']]
    joints = dict(zip(names, map(Vector, skinning.blender_coordinates(pose[:, 3, :3]))))
    palette = {name: i for i, name in enumerate(_BONES)}
    mapping = np.zeros(len(names), np.int32)
    for i, (name, parent) in enumerate(zip(names, asset['parents'])):
        mapping[i] = 2 if name.endswith('_NeckJNT') else palette.get(name, mapping[parent])
    # The light assets store up to twelve interpolated influences per vertex.
    # Combine contributions to the same moving bone before choosing the top four.
    weights = asset['weights']
    bones = asset['joint_indices']
    combined = np.zeros((len(weights), len(_BONES)), np.float32)
    np.add.at(combined, (np.arange(len(weights))[:, None], mapping[bones]), weights)
    indices = combined.argsort(axis=1)[:, -4:][:, ::-1].copy()
    values = np.take_along_axis(combined, indices, axis=1)
    values /= np.maximum(values.sum(axis=1, keepdims=True), 1e-8)
    visible = bones[np.arange(len(weights)), weights.argmax(axis=1)]
    return height, joints, asset, pose, mapping, indices, values, np.asarray(names)[visible]


def _rest_positions(asset, pose, mapping, rest):
    # Apply each joint's own inverse bind through the original skin. Native
    # matrices use row vectors and Y-up, while viewport matrices use Z-up.
    basis = np.array(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    transforms = np.asarray(rest)[mapping]
    return skinning.skin(asset, pose @ basis.T @ transforms.transpose(0, 2, 1))


def _normals(points, triangles):
    a, b, c = points[triangles].transpose(1, 0, 2)
    face = np.cross(b - a, c - a)
    normal = np.zeros_like(points)
    for column in triangles.T:
        np.add.at(normal, column, face)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-8)
    return normal


def _finish(race, points, joint_names, bones, dial, appearance):
    """Per-component base colour and finish. Negative gloss marks running lights."""
    shell = _PALETTE[race]
    graphite = (.18, .215, .27, .3)
    porcelain = (.88, .91, .94, .5)
    alloy = (.39, .46, .54, .65)
    light = (.25, .92, 1., -1.)
    finish = np.empty((len(points), 4), np.float32)
    finish[:] = graphite
    finish[np.isin(bones, (1, _LEFT+3, _RIGHT+3))] = (*shell, .24)
    finish[np.isin(bones, (_LEFT+1, _RIGHT+1))] = (*shell, .29)
    finish[np.isin(bones, (_LEFT+4, _RIGHT+4))] = porcelain
    head = bones == 2
    face = head & (points[:, 1] > .095)
    finish[head] = porcelain
    if race in ('ASTRO_DEFAULT', 'KORVAX_DEFAULT', 'ASTRO_ARMOURED'):
        finish[face] = (.085, .165, .225, .95)
    else:
        finish[head] = {'VYKEEN_DEFAULT': (.51, .61, .78, .32), 'GEK_DEFAULT': (.62, .74, .34, .21),
                        'BUI_DEFAULT': (.66, .49, .32, .45)}.get(race, (.69, .72, .8, .35))
    pack = np.char.startswith(joint_names, 'backpack_root')
    finish[pack] = porcelain
    if race == 'ASTRO_ARMOURED':
        # Atlas pack has swept fins in place of the circular instrument.
        wings = pack & (abs(points[:, 0]) > .16)
        finish[pack] = (.48, .35, .76, .56)
        finish[wings] = (.26, .23, .39, .72)
        finish[wings & (abs(points[:, 0]) > .39)] = light
    finish[np.char.startswith(joint_names, 'cam_')] = alloy
    finish[np.char.startswith(joint_names, 'cam_eyelid')] = (*shell, .48)
    finish[np.char.startswith(joint_names, 'jet')] = graphite
    gauge = np.char.startswith(joint_names, 'back_dial')
    finish[gauge] = (.072, .135, .19, .77)
    radius = np.linalg.norm((points - dial)[:, (0, 2)], axis=1)
    finish[gauge & (radius > .086) & (radius < .12)] = light
    finish[gauge & (radius < .05)] = (*shell, .5)
    if appearance:
        for area, mask in (('Torso', np.isin(bones, (1, _LEFT+3, _RIGHT+3)) & ~pack),
                           ('Head', head & ~face), ('Backpack', pack),
                           ('Hands', np.isin(bones, (_LEFT+4,_LEFT+5,_RIGHT+4,_RIGHT+5))),
                           ('Legs', np.isin(bones, (_LEFT, _LEFT+1, _RIGHT, _RIGHT+1))),
                           ('Feet', np.isin(bones, (_LEFT+2, _RIGHT+2)))):
            primary = appearance.colours.get((area, 'Primary'))
            if primary:
                finish[mask,:3] = primary
    return finish


def _shader(textured, joint_count):
    import gpu
    info = gpu.types.GPUShaderCreateInfo()
    info.typedef_source('struct BBEWalkBones { mat4 joints[%d]; };' % joint_count)
    info.uniform_buf(0, 'BBEWalkBones', 'rig')
    info.push_constant('MAT4', 'mvp')
    info.push_constant('VEC3', 'eye')
    for i, (kind, field) in enumerate((('VEC3', 'pos'), ('VEC3', 'nor'), ('VEC4', 'colour'),
                                      ('VEC4', 'joints'), ('VEC4', 'weights'))):
        info.vertex_in(i, kind, field)
    out = gpu.types.GPUStageInterfaceInfo('bbe_walk_varying')
    out.smooth('VEC3', 'normal')
    out.smooth('VEC3', 'towardEye')
    out.smooth('VEC4', 'finish')
    if textured:
        info.vertex_in(5, 'VEC4', 'surfaceUV')
        out.smooth('VEC4', 'atlasCoord')
        info.sampler(0, 'FLOAT_2D', 'suitAtlas')
        info.push_constant('FLOAT', 'atlasGrid')
        info.define('BBE_SUIT_MAP')
    info.vertex_out(out)
    info.fragment_out(0, 'VEC4', 'fragColour')
    info.vertex_source("""
        void main() {
            mat4 bone = weights.x * rig.joints[int(joints.x)]
                      + weights.y * rig.joints[int(joints.y)]
                      + weights.z * rig.joints[int(joints.z)]
                      + weights.w * rig.joints[int(joints.w)];
            vec4 vertex = bone * vec4(pos, 1.);
            normal = mat3(bone) * nor;
            towardEye = eye - vertex.xyz;
            finish = colour;
#ifdef BBE_SUIT_MAP
            atlasCoord = surfaceUV;
#endif
            gl_Position = mvp * vertex;
        }
    """)
    info.fragment_source("""
        void main() {
            vec3 n = normalize(normal);
            vec3 view = normalize(towardEye);
            if (dot(n, view) < 0.) n = -n;
            vec3 key = normalize(vec3(-.44, -.56, .78));
            float matte = .38 + .54 * max(dot(n, key), 0.) + .15 * n.z;
            float shine = pow(max(dot(n, normalize(key + view)), 0.), 30.);
            float rim = pow(1. - max(dot(n, view), 0.), 3.);
            vec3 paint = finish.rgb;
            float emission = 0.;
#ifdef BBE_SUIT_MAP
            float pad = 0.5 * atlasGrid / float(textureSize(suitAtlas, 0).x);
            vec2 uv = clamp(fract(atlasCoord.xy), vec2(pad), vec2(1.0-pad));
            vec4 diffuse = texture(suitAtlas, (atlasCoord.zw + uv) / atlasGrid);
            // The pack holds sRGB diffuse maps. Light in linear space.
            vec3 linearPaint = mix(diffuse.rgb/12.92,
                pow((diffuse.rgb+.055)/1.055, vec3(2.4)), step(vec3(.04045),diffuse.rgb));
            float mapped = step(.5, diffuse.a);
            paint = mix(paint, linearPaint, mapped);
            emission = mapped * (1. - diffuse.a) * 2.;
#endif
            vec3 colour = paint * matte + max(finish.a, 0.) * .52 * shine
                        + vec3(.105, .15, .22) * rim;
            colour += paint * (2.15 * emission);
            fragColour = vec4(finish.a < 0. ? paint : colour, 1.);
        }
    """)
    return gpu.shader.create_from_info(info)


class Avatar:
    """A self-contained rig in native reference scale, facing +Y at rest."""

    def __init__(self, race, appearance=None, *, atlas=True, local_motion=False):
        self.race = race
        self._program = self._batch = self._ubo = None
        self._phase = self._age = self._speed = self._turn = self._air = 0.
        self._vertical = self._jet = self._landing = self._side = 0.
        self._forward = 1.
        source = walk_appearance.hd_source(race)
        self._atlas = self._texture = None
        self.textured = False
        if appearance and appearance.race != race:
            appearance = None
        try:
            rig = _bind(race, source)
            if source:
                uv, self._atlas, self._grid = walk_appearance.texture_atlas(
                    source, rig[2]['triangles'].astype(np.int32), appearance, bake=atlas)
                self.textured = True
        except (ImportError, AttributeError, RuntimeError, OSError, ValueError, KeyError):
            # A partial/offline Character Pack must not disable walking.
            if not source:
                raise
            rig = _bind(race, None)
        self.height, joints, asset, pose, mapping, indices, weights, names = rig
        self._pivots = [joints[name] for name in _BONES]
        self._jets = [joints['JetFX01JNT'], joints['JetFX02JNT']]
        self._legs = {}
        self._angles = {}
        for side in (_LEFT, _RIGHT):
            for j in (side, side+1, side+3, side+4):
                d = self._pivots[j+1] - self._pivots[j]
                self._angles[j] = atan2(d.y, -d.z)
            self._legs[side] = tuple((self._pivots[j+1] - self._pivots[j]).yz.length
                                     for j in (side, side+1))
        self._length = .5 * sum(sum(lengths) for lengths in self._legs.values())
        self.cycles = None
        self._center = .5 * (self._pivots[_LEFT] + self._pivots[_RIGHT])
        rest = self._pose()
        points = _rest_positions(asset, pose, mapping, rest)
        # Preserve each preset's measured height and ground both soles at z=0.
        scale = self.height / np.ptp(points[:, 2])
        self._model = Matrix.Scale(scale, 4) @ Matrix.Translation((0, 0, -points[:, 2].min()))
        self._inverse_bind = [bone.inverted() for bone in rest]
        self._pose_matrices = rest
        tri = asset['triangles'].astype(np.int32)
        finish = _finish(race, points, names, indices[:, 0], rest[1] @ joints['back_dial_Aux'], appearance)
        self._attributes = dict(colour=finish, joints=indices.astype(np.float32), weights=weights)
        if self.textured:
            self._attributes['surfaceUV'] = uv
        self._triangles = tri
        self.playback = None
        if local_motion:
            from . import walk_cycles, walk_playback
            self.playback = motion = walk_playback.load(asset, self.height)
            if motion:
                self._model = Matrix.Identity(4)
                points = motion.points
                self._attributes.update(joints=motion.joints, weights=motion.weights)
            else:
                self.cycles = walk_cycles.Cycles()
        self._attributes.update(pos=points.astype(np.float32, copy=False),
                                nor=_normals(points, tri).astype(np.float32, copy=False))

    def update(self, dt, speed, grounded, *, jetpack=False, vertical=0., turn=0.,
               lateral=0., backwards=False):
        dt = max(0., min(.1, dt))
        if self.playback:
            self.playback.update(dt, speed, grounded, jetpack, vertical, lateral, backwards)
            return
        if self.cycles:
            self.cycles.update(dt, speed, grounded, jetpack, vertical, lateral, backwards)
        self._age += dt
        blend = 1. - exp(-14. * dt)
        if grounded and self._air > .4 and self._vertical < -1.:
            self._landing = _clamp(-self._vertical / 6.)
        self._landing *= exp(-10. * dt)
        self._vertical = vertical
        self._air = 0. if grounded else self._air + (1.-self._air) * blend
        self._jet += (float(jetpack) - self._jet) * blend
        self._turn += (_clamp(turn, -3., 3.) - self._turn) * blend
        self._speed += (max(0., speed) - self._speed) * blend
        if speed > .05:
            sideways = _clamp(lateral / speed, -1., 1.)
            self._side += (sideways - self._side) * blend
            forward = (-1. if backwards else 1.) * sqrt(max(0., 1.-sideways**2))
            self._forward += (forward - self._forward) * blend
        # Cadence follows the gait, including the slower backpedal. Dividing
        # speed by leg length made short characters spin their feet at a jog.
        if self.cycles:
            self._phase = self.cycles.phase
        else:
            jog, sprint = self._gait()
            period = (64. - 16.*jog - 8.*sprint) / 60.
            rate = _clamp(self._speed / 2.) * (1.-self._air) / period
            self._phase = (self._phase + rate * dt) % 1.
        self._pose_matrices = self._pose()

    def _gait(self):
        ahead = 1. - _clamp(-self._forward)
        return (_clamp((self._speed - 2.) / 2.4) * ahead,
                _clamp((self._speed - 4.4) / 3.6) * ahead)

    def _pose(self):
        """Two-link IK for ground contact. Each foot takes half a stride on the
        ground, passes the other in the air, then rolls onto the next step.
        """
        walk = _clamp(self._speed / 1.5) * (1.-self._air)
        jog, sprint = self._gait()
        reverse = _clamp(-self._forward)
        flying = self._jet * _clamp(self._speed/4.4)
        wave = cos(2*pi*self._phase)
        cycle = self.cycles
        reach = (cycle.stride.reach if cycle else .39 + .045*jog + .02*sprint) * walk
        # Match hip height to the supported leg at heel strike. The cosine
        # gives a continuous vertical velocity at the exchange of support.
        # Keep some knee flex through mid-stance. Popping to full height
        # twice per stride made the torso bounce on every contact.
        drop = (.985 - sqrt(.985**2 - reach**2)) * (.48 + .52*wave**2)
        crouch = .13*self._landing + walk*(.035*jog + .035*sprint)
        height = self._length * (.985 - drop - crouch)
        shift = .023 * walk * sin(2*pi*self._phase)
        root = Matrix.Translation(Vector((shift, 0, height)) - self._center)
        breath = .008 * sin(3. * self._age) * (1.-walk) * (1.-self._air)
        lean = .02 + breath + walk*(cycle.stride.lean if cycle else .065 + .105*jog + .14*sprint - .065*reverse)
        lean += .045*self._jet + .32*flying*self._forward
        twist = walk*(.15*wave*self._forward - .43*self._side)
        bank = cycle.bank if cycle else 0.
        torso = root @ _around(self._pivots[1], _z(twist) @ _y(.34*bank-self._turn*.04) @ _x(-lean))
        head = torso @ _around(self._pivots[2], _z(.12*self._turn - twist) @ _x(.75*lean))
        result = [root, torso, head]
        for side, sign in ((_LEFT, 1.), (_RIGHT, -1.)):
            step = (self._phase + (0. if side == _LEFT else .5)) % 1.
            if cycle:
                travel, clearance = cycle.foot(step)
                lift = walk * clearance
                lift += .085*cycle.launch + .022*cycle.sway*sign*self._jet
            else:
                swing = max(0., step-.5)*2.
                # Match the speed of the planted foot at both ends of swing.
                # Lift the heel behind the body, then extend low into contact.
                travel = 1.-4.*step if step < .5 else -cos(pi*swing) - sin(2*pi*swing)/pi
                recovery = swing + (.11 + .08*jog)*sin(pi*swing)
                lift = sin(pi*recovery)**2 * walk * (.115 + jog*(.155-.05*abs(self._side)) + .12*sprint)
            rise = _clamp(.5 + self._vertical*.1)
            lift += (self._air-self._jet) * (.12 + .15*rise + sign*.055)
            lift += self._jet*(.115 + sign*.018) + .245*flying
            y = travel * reach * self._length * self._forward
            y += self._length * (.13*sign*self._air - .52*flying*self._forward)
            # Sidestep with alternating wide and narrow stance. A symmetric
            # lateral stride around each hip would make the ankles cross.
            x = .55 * (travel*self._side + .85*sign*abs(self._side)) * reach * self._length - shift
            if cycle:
                x -= self._length * (.21*bank + .10*self._side*self._air*(1.-self._jet))
            down = height - self._length*lift
            a, b = self._legs[side]
            # Remove the rig's built-in lateral spread before solving the
            # two bones in their bend plane. Limit stride before sacrificing
            # vertical sole contact, including hard changes of direction.
            spread = self._pivots[side+2].x - self._pivots[side].x
            available = sqrt(max(0., (a+b)**2 + spread**2 - down**2 - y**2))
            side_reach = _clamp(x+spread, -available, available)
            plane = sqrt(max(0., down**2 + side_reach**2 - spread**2))
            bend = acos(_clamp((plane**2 + y*y - a*a - b*b)/(2*a*b), -1., 1.))
            hip = atan2(y, plane) + atan2(b*sin(bend), a+b*cos(bend))
            roll = _y(atan2(spread, plane) - atan2(side_reach, down))
            thigh = root @ _around(self._pivots[side], roll @ _x(hip-self._angles[side]))
            knee = self._pivots[side+1]
            shin = roll @ _x(hip-bend-self._angles[side+1])
            shin.translation = (thigh @ knee) - (shin @ knee)
            ankle = self._pivots[side+2]
            boot = _x((.55 if self.race == 'GEK_DEFAULT' else .32) - .34*lift - .22*self._jet)
            boot.translation = (shin @ ankle) - (boot @ ankle)
            swing_angle = -.08 - sign*wave*walk*(.4+.23*jog+.11*sprint)*self._forward
            if cycle:
                swing_angle = -.08 - sign*cycle.swing*walk*cycle.stride.arm*self._forward
                swing_angle += .22*cycle.launch - .12*sign*bank
            swing_angle -= .22*jog*walk + .15*self._jet + .21*flying
            arm = _y(-sign*(.09+.10*self._air+.26*self._jet)) @ _x(swing_angle-self._angles[side+3])
            upper = torso @ _around(self._pivots[side+3], arm)
            elbow = self._pivots[side+4]
            flex = .23 + walk*(cycle.stride.elbow-.23 if cycle else .28 + 1.01*jog) + .19*self._air + .66*flying
            # Clear the inward wrist angle inherited from the seated pose.
            outward = .39 - .08*walk
            fore = torso.to_3x3().to_4x4() @ _y(-sign*outward) @ _x(swing_angle+flex-self._angles[side+4])
            fore.translation = (upper @ elbow) - (fore @ elbow)
            hand = fore @ _around(self._pivots[side+5], _y(-sign*.12) @ _x(-.4))
            result.extend((thigh, shin, boot, upper, fore, hand))
        return result

    def nozzles(self, feet, forward):
        if self.playback:
            return self.playback.nozzles(_frame(feet, forward))
        transform = _frame(feet, forward) @ self._model @ self._pose_matrices[1]
        return tuple(transform @ (v - Vector((0., 0., .08))) for v in self._jets)

    def draw(self, feet, forward):
        import gpu
        from gpu_extras.batch import batch_for_shader
        if self._batch is None:
            count = len(self.playback.palette) if self.playback else len(_BONES)
            self._program = _shader(self.textured, count)
            if self.textured:
                pixels = self._atlas.astype(np.float32)
                pixels *= 1. / 255.
                data = gpu.types.Buffer('FLOAT', pixels.shape, pixels)
                self._texture = gpu.types.GPUTexture(pixels.shape[:2], format='RGBA8', data=data)
                self._atlas = None
            triangles = self._triangles
            if self.textured and self.race == 'ASTRO_ARMOURED':
                from . import suit_finish
                visible = suit_finish.visible_faces(
                    self.race, triangles, self._attributes['surfaceUV'], self._grid)
                triangles = triangles[visible]
            self._batch = batch_for_shader(self._program, 'TRIS', self._attributes, indices=triangles)
        world = _frame(feet, forward) @ self._model
        model_view = gpu.matrix.get_model_view_matrix() @ world
        mvp = gpu.matrix.get_projection_matrix() @ model_view
        if self.playback:
            bones = self.playback.palette
        else:
            bones = np.asarray([(m @ inv).transposed() for m, inv in zip(self._pose_matrices, self._inverse_bind)],
                               dtype=np.float32)
        if self._ubo is None:
            self._ubo = gpu.types.GPUUniformBuf(bones)
        else:
            self._ubo.update(bones)
        depth, mask, blend = gpu.state.depth_test_get(), gpu.state.depth_mask_get(), gpu.state.blend_get()
        try:
            gpu.state.depth_test_set('LESS_EQUAL')
            gpu.state.depth_mask_set(True)
            gpu.state.blend_set('NONE')
            self._program.bind()
            self._program.uniform_float('mvp', mvp)
            self._program.uniform_float('eye', model_view.inverted_safe().translation)
            self._program.uniform_block('rig', self._ubo)
            if self.textured:
                self._program.uniform_sampler('suitAtlas', self._texture)
                self._program.uniform_float('atlasGrid', float(self._grid))
            self._batch.draw(self._program)
        finally:
            gpu.state.depth_test_set(depth)
            gpu.state.depth_mask_set(mask)
            gpu.state.blend_set(blend)

    def close(self):
        self._batch = self._program = self._ubo = None
        self.playback = None
        self._attributes = self._triangles = None
        self._atlas = self._texture = None
