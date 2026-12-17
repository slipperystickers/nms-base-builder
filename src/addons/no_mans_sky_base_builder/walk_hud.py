"""Spatial placement, contact and jet effects, and the Walk Around heads-up display."""
from math import cos, sin, tau
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import curve_widgets as paint, walk_controls

_INK = (.026, .044, .078, .96)
_RIM = (.22, .31, .42, .95)
_DARK = (.07, .105, .16, 1.)
_WHITE = (.96, .98, 1., 1.)
_TEXT = (.74, .81, .90, 1.)
_MINT = (.31, .95, .81, 1.)
_CORAL = (1., .52, .33, 1.)
_UP = Vector((0, 0, 1))
_CIRCLE = tuple(Vector((cos(i*tau/48), sin(i*tau/48), 0)) for i in range(48))


def _lights(vertices, colors, indices):
    shader = gpu.shader.from_builtin('SMOOTH_COLOR')
    batch_for_shader(shader, 'TRIS', {'pos': vertices, 'color': colors}, indices=indices).draw(shader)


def _marker(point, radius, normal, rim):
    # A feathered contact shadow and a thin rim tangent to the picked deck.
    center = point + normal * (.014*radius)
    rotation = _UP.rotation_difference(normal)
    vertices, colors = [center], [(0., .005, .014, .5)]
    indices = []
    for i, axis in enumerate(_CIRCLE):
        j = 1 + i*2
        k = 1 + (i+1)%len(_CIRCLE)*2
        edge = rotation @ axis * radius
        vertices.extend((center+edge*.94, center+edge))
        colors.extend(((0., .005, .014, .0), (0., .005, .014, .0)))
        indices.append((0, j, k))
        if rim:
            colors[-1] = rim
            indices.extend(((j, j+1, k), (k, j+1, k+1)))
    _lights(vertices, colors, indices)


def _exhaust(session):
    p = session.player
    right = Vector((session.forward.y, -session.forward.x, 0))
    # Two soft, tapering plumes attached to the backpack's animated outlets.
    vertices, colors, indices = [], [], []
    for i, start in enumerate(session.avatar.nozzles(p.feet, session.forward)):
        t = session.elapsed
        axis = (-_UP - .36*session.forward - .08*p.velocity.xy.to_3d()).normalized()
        length = (.55+.034*sin(t*37+i)+.024*cos(t*51+i))*p.height
        for lateral in (right, axis.cross(right)):
            for j, (fraction, width, alpha) in enumerate(((0., .023, .92), (.17, .046, .94),
                                                          (.53, .031, .66), (1., .009, 0.))):
                k = len(vertices)
                center = start + axis * (fraction*length)
                side = lateral * width*p.height
                vertices.extend((center-side, center, center+side))
                colors.extend(((.0,.33,1.,0.), (1.-fraction,.98,1.,alpha), (.0,.33,1.,0.)))
                if j:
                    indices.extend(((k-3,k-2,k),(k,k-2,k+1),(k-2,k-1,k+1),(k+1,k-1,k+2)))
        for j in range(9):
            u = (t*2.35+j*.41+i*.3) % 1.
            point = start + axis*length*(.25+u) + right*(sin(34*j+i)*u*p.height*.07)
            side = right*.0025*p.height
            k = len(vertices)
            vertices.extend((point-side, point+side, point+axis*.065*p.height))
            colors.extend(((.26,.9,1.,1.-u), (.26,.9,1.,1.-u), (.04,.5,1.,0.)))
            indices.append((k,k+1,k+2))
    if indices:
        _lights(vertices, colors, indices)


def _floor_grid(session):
    """One depth-tested quad with metre lines, no scene data or mesh rebuilds."""
    if session.grid is None:
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('MAT4', 'mvp')
        info.push_constant('VEC3', 'center')
        info.push_constant('FLOAT', 'extent')
        info.vertex_in(0, 'VEC2', 'corner')
        out = gpu.types.GPUStageInterfaceInfo('walk_grid_out')
        out.smooth('VEC2', 'xy')
        info.vertex_out(out)
        info.fragment_out(0, 'VEC4', 'fragColor')
        info.vertex_source("""
            void main() {
                xy = center.xy + extent * corner;
                gl_Position = mvp * vec4(xy, center.z, 1.);
            }
        """)
        info.fragment_source("""
            float lineWeight(vec2 position) {
                vec2 pixel = max(fwidth(position), vec2(0.00001));
                vec2 dist = abs(fract(position - 0.5) - 0.5) / pixel;
                vec2 lines = (1. - smoothstep(vec2(0.), vec2(1.), dist))
                           * (1. - smoothstep(vec2(.12), vec2(.55), pixel));
                return max(lines.x, lines.y);
            }
            void main() {
                float r = length(xy - center.xy) / extent;
                float fine = lineWeight(xy);
                float major = lineWeight(xy / 5.);
                vec3 deck = mix(vec3(.19,.235,.285), vec3(.29,.36,.43), fine);
                deck = mix(deck, vec3(.39,.49,.56), major);
                fragColor = vec4(deck, (1. - smoothstep(.22,.94,r)) * .90);
            }
        """)
        shader = gpu.shader.create_from_info(info)
        batch = batch_for_shader(shader, 'TRI_STRIP', {'corner': ((-1,-1),(1,-1),(-1,1),(1,1))})
        session.grid = shader, batch
    shader, batch = session.grid
    eye = session.view.view_matrix.inverted_safe().translation
    z = session.world.ground
    if eye.z <= z:
        return
    state = gpu.state.depth_test_get(), gpu.state.depth_mask_get(), gpu.state.blend_get()
    try:
        gpu.state.depth_test_set('LESS')
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set('ALPHA')
        shader.bind()
        shader.uniform_float('mvp', session.view.perspective_matrix)
        shader.uniform_float('center', (eye.x, eye.y, z - .002))
        shader.uniform_float('extent', max(130., 5.*(eye.z-z)))
        batch.draw(shader)
    finally:
        gpu.state.depth_test_set(state[0])
        gpu.state.depth_mask_set(state[1])
        gpu.state.blend_set(state[2])


def draw_model(session):
    _floor_grid(session)
    p = session.player
    if session.playing:
        if not session.third or p.camera_distance < 1.1:
            return
        feet = p.feet
    else:
        feet = session.hit
        if feet is None:
            return
    old = gpu.state.depth_test_get(), gpu.state.depth_mask_get(), gpu.state.blend_get()
    try:
        gpu.state.depth_test_set('LESS_EQUAL')
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set('ALPHA')
        if not session.playing:
            valid = not session.message
            _marker(feet, .34*p.height, session.normal, _MINT if valid else _CORAL)
            if not valid:
                return
        elif p.grounded:
            _marker(feet, .22*p.height, _UP, None)
        session.avatar.draw(feet, session.forward)
        if session.playing and p.jetpack:
            gpu.state.blend_set('ADDITIVE')
            _exhaust(session)
    finally:
        gpu.state.depth_test_set(old[0])
        gpu.state.depth_mask_set(old[1])
        gpu.state.blend_set(old[2])


def overlay(s, context):
    w, h = s.region.width, s.region.height
    launch_height = 0
    scale = min(context.preferences.system.ui_scale, w/364, h/(384 if s.settings else 268+launch_height))
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    s.buttons.clear()

    def panel(x, y, width, height, color=_INK, r=10):
        paint.rounded(shader, x*scale, y*scale, width*scale, height*scale, r*scale, color)

    def text(label, x, y, size=12, color=_WHITE, align='LEFT'):
        paint.text(label, x*scale, y*scale, size*scale, color, align)

    def button(action, label, x, y, width, primary=False):
        rect = (x*scale, y*scale, width*scale, 29*scale)
        s.buttons[action] = rect
        hot = s.hover() == action
        panel(x,y,width,29, _WHITE if hot else _MINT if primary else _DARK, 6)
        text(label, x+width/2, y+10, 12, _INK if hot or primary else _WHITE, 'CENTER')

    # Blender can overlay either header on the window in a compact workspace.
    top = min([s.region.y+h] + [r.y for r in s.area.regions if r.type in {'HEADER', 'TOOL_HEADER'}
                              and r.height > 1 and r.y > s.region.y+h/2])
    W, H = w/scale, (top-s.region.y)/scale
    with paint.canvas(context):
        if s.settings:
            x, y = (W-334)/2, max(4., H-352)
            panel(x-1, y-1, 336, 338, _RIM, 13)
            panel(x, y, 334, 336, _INK, 12)
            text('JETPACK', x+16, y+310, 13, _MINT)
            rate = s.prefs.bbe_walk_burn
            tank = f'{100/rate:.1f} s of boost' if rate else 'Unlimited boost'
            text(tank, x+318, y+310, 12, _WHITE, 'RIGHT')
            for i, (key, title, unit, lo, hi, step, default) in enumerate(walk_controls.JET):
                a, b, width = x+17, y+270-i*48, 300
                current = getattr(s.prefs, 'bbe_walk_'+key)
                value = f'{current:.2f}'.rstrip('0').rstrip('.') + unit
                text(title, a, b+6, 12)
                text(value, a+width, b+6, 12, _MINT, 'RIGHT')
                b -= 8
                s.buttons[key] = (a*scale, (b-10)*scale, width*scale, 22*scale)
                fraction = max(0., min(1., (current-lo)/(hi-lo)))
                panel(a, b, width, 4, _RIM, 2)
                if fraction:
                    panel(a, b, width*fraction, 4, _MINT, 2)
                paint.disc(shader, (a+width*fraction)*scale, (b+2)*scale, 5.5*scale,
                           _WHITE if s.hover()==key or s.drag==key else _MINT)
            text('THIRD PERSON', x+16, y+87, 11, _TEXT)
            button('travel', 'Face travel direction', x+14, y+49, 150, not s.prefs.bbe_walk_strafe)
            button('strafe', 'Strafe', x+170, y+49, 150, s.prefs.bbe_walk_strafe)
            button('reset', 'Reset jetpack', x+14, y+11, 150)
            button('settings', 'Back', x+170, y+11, 150, True)
            return
        if not s.playing or s.paused:
            info = s.suit_info if not s.paused else ''
            extra = launch_height + (21 if info else 0)
            x, y = (W-334)/2, H-197-extra
            panel(x-1, y-1, 336, 183+extra, _RIM, 13)
            panel(x, y, 334, 181+extra, _INK, 12)
            text('WALK AROUND', x+15, y+156+extra, 13, _MINT)
            text('PAUSED' if s.paused else 'Choose a landing spot', x+319, y+156+extra, 11, _TEXT, 'RIGHT')
            view = 'Third person' if s.third else 'First person'
            if s.paused:
                button('pause', 'Resume', x+12, y+111, 310, True)
                button('relocate', 'Move start', x+12, y+76, 152)
                button('view', view, x+170, y+76, 152)
                button('settings', 'Jetpack & movement', x+12, y+41, 152)
                button('exit', 'Return to BBE', x+170, y+41, 152)
                text('Hold middle mouse to orbit    ·    Scroll to zoom' if s.third else 'Move the mouse to look around', x+167, y+15, 11, _TEXT, 'CENTER')
            else:
                button('prev', '‹', x+12, y+111+extra, 36)
                text(s.name, x+167, y+120+extra, 13, _WHITE, 'CENTER')
                button('next', '›', x+286, y+111+extra, 36)
                offset = launch_height - 35
                if info:
                    text(info, x+167, y+150+offset, 11, _TEXT, 'CENTER')
                button('suit', 'My suit', x+12, y+111+offset, 125, s.outfit is not None)
                button('settings', 'Jetpack & movement', x+143, y+111+offset, 179)
                button('view', view, x+12, y+76+offset, 114)
                button('fast', 'Solid' if s.fast else 'Rendered' if s.space.shading.type == 'RENDERED' else 'Material',
                       x+132, y+76+offset, 102, not s.fast)
                button('exit', 'Cancel', x+240, y+76+offset, 82)
                text(s.message or 'Click to walk here', x+167, y+15, 12,
                         _CORAL if s.hit is not None and s.message else _TEXT if s.message else _MINT, 'CENTER')
            return
        if not s.hints:
            return
        p = s.player
        status = ('Boosting' if p.jetpack else 'Airborne' if not p.grounded else
                  'Sprinting' if p.speed > 5. else 'Jogging' if p.speed > 2.4 else
                  'Walking' if p.speed > .08 else s.name.split(' · ')[-1])
        panel(15,H-55,210,39)
        text(status,28,H-40,12,_MINT)
        text((f'{s.fps} fps' if s.fps else 'Walk Around'),211,H-40,11,_TEXT,'RIGHT')
        if W >= 450:
            panel(W-183,H-55,168,39)
            text('Tab   Menu     Esc   Exit',W-99,H-40,12,_WHITE,'CENTER')
        panel(W-211,18,196,57)
        color = _CORAL if p.fuel < .2 else _MINT
        text('JETPACK',W-196,52,11,_TEXT)
        text(f'{round(p.fuel*100)}%',W-30,52,12,color,'RIGHT')
        for i in range(10):
            part = min(1., max(0., p.fuel*10-i))
            panel(W-196+i*17,32,14,8,_RIM,2)
            if part:
                panel(W-196+i*17,32,14*part,8,color,2)
        if W > 680:
            panel(15,18,437,57)
            text('WASD   Move     Alt   Walk     Shift   Sprint     Space   Jump / boost',29,52)
            tip = 'MMB   Orbit' if s.third else 'Mouse   Look'
            text(f'V   View     {tip}     J   Jetpack     R   Respawn     P   Start     H   HUD',29,32,11,_TEXT)
        if not s.third or p.camera_distance < 1.1:
            paint.disc(shader, w/2, h/2, 3*scale, _INK)
            paint.disc(shader, w/2, h/2, 1.7*scale, _WHITE)
