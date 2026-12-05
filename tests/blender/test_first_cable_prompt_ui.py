"""Fresh startup regression. Run with Blender --enable-event-simulate in an isolated profile."""
import os
import sys
import traceback
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module


def exercise():
    ctx = bpy.context
    window = ctx.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    viewport = dict(window=window, area=area, region=region)
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    ctx.preferences.view.show_splash = False
    logic = module('logic_dropdown')
    strip = module('asset_strip')
    cables = module('cable_targets')
    routing = module('corvette_cables')

    def click(key, position):
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type=key, value=value, **position)
            # The original bug needs the deferred tool to launch while LMB is held.
            yield .25

    center = dict(x=region.x + region.width // 2, y=region.y + region.height // 2)
    # Dismiss Blender's first-run setup in a newly created test profile.
    for key in ('ESC', 'LEFTMOUSE', 'LEFTMOUSE', 'ESC'):
        yield from click(key, dict(x=220, y=275))
    assert routing.mode(ctx.scene) == 'UNKNOWN'
    for entry in ('Logic', 'Asset Browser'):
        with ctx.temp_override(**viewport):
            ctx.scene.nms_main.deserialise_from_data({'BaseType': {'PersistentBaseTypes':
                'PlayerShipBase' if entry == 'Logic' else 'HomePlanetBase'}})
            if entry == 'Logic':
                bpy.ops.bbe.logic_dropdown('INVOKE_DEFAULT', anchor_x=center['x'], anchor_y=center['y'])
                menu = logic._sessions[-1]
                rect = menu.bounds(next(row for row in menu.elements() if row[0] == 'place'))
            else:
                state = strip.state_for(ctx)
                state.update(enabled=True, search='U_POWERLINE', height=148)
                area.tag_redraw()
        yield .4
        if entry == 'Asset Browser':
            rect = dict(state['targets'])['part:U_POWERLINE']
        x, y, width, height = rect
        point = dict(x=round(region.x + x + width / 2), y=round(region.y + y + height / 2))
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', **point)
        yield .1
        yield from click('LEFTMOUSE', point)
        assert routing.mode(ctx.scene) == 'UNKNOWN' and not cables.session(ctx), entry
        if entry == 'Logic':
            yield from click('ESC', point)
            assert routing.mode(ctx.scene) == 'UNKNOWN' and not cables.session(ctx)
    for key in ('HOME', 'DOWN_ARROW', 'RET'):
        yield from click(key, point)
    assert routing.mode(ctx.scene) == 'COLLISION_SAFE'
    assert cables.session(ctx)['kind'] == 'U_POWERLINE'
    yield from click('ESC', point)
    with ctx.temp_override(**viewport):
        bpy.ops.bbe.logic_dropdown('INVOKE_DEFAULT', anchor_x=center['x'], anchor_y=center['y'])
        menu = logic._sessions[-1]
    for key in ('NORMAL', 'COLLISION_SAFE', 'NORMAL'):
        item = next(row for row in menu.elements() if row[0] == 'distance_'+key)
        x, y, width, height = menu.bounds(item)
        yield from click('LEFTMOUSE', dict(x=round(region.x+x+width/2), y=round(region.y+y+height/2)))
        assert routing.mode(ctx.scene) == key
        with ctx.temp_override(**viewport):
            tree = module('menu_surface').draw_definition('LOGIC', ctx)
            nodes = [tree]
            toggles = {}
            while nodes:
                node = nodes.pop()
                nodes.extend(node.children)
                if node.options.get('identifier') == 'bbe.set_cable_build_mode':
                    toggles[node.options['props'].mode] = node.options['depress']
            assert toggles == {choice: choice == key for choice, _, _ in routing.CHOICES}, toggles
    yield from click('ESC', center)
    with ctx.temp_override(**viewport):
        bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind='U_BYTEBEATLINE')
    yield .4
    assert routing._chooser is None and cables.session(ctx)['kind'] == 'U_BYTEBEATLINE'
    yield from click('ESC', center)
    with ctx.temp_override(**viewport):
        connections = module('cable_connections')
        span = connections.connect(None, '', None, '', connections.POWER,
                                   module('builder').get_builder(), free_start=(0,0,0), free_end=(4,0,0))
        module('utils.blend_utils').select(span)
        assert bpy.ops.object.nms_delete() == {'FINISHED'}
        assert not any(o.get('ObjectID') in connections.KINDS for o in ctx.scene.objects)
        bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=connections.POWER)
    yield .4
    assert routing._chooser is None and cables.session(ctx)['kind'] == connections.POWER
    yield from click('ESC', center)
    with ctx.temp_override(**viewport):
        bpy.ops.object.nms_new_file()
        assert routing.mode(ctx.scene) == 'NORMAL'
        ctx.scene.nms_main.deserialise_from_data({'BaseType': {'PersistentBaseTypes':'PlayerShipBase'}})
        assert routing.mode(ctx.scene) == 'UNKNOWN'
        bpy.ops.ed.undo_push(message='Fresh build before choosing cable distances')
        bpy.ops.bbe.set_cable_build_mode(mode='COLLISION_SAFE')
        bpy.ops.ed.undo_push(message='Cable style chosen')
        bpy.ops.ed.undo()
    yield .3
    assert routing.mode(ctx.scene) == 'COLLISION_SAFE'
    with ctx.temp_override(**viewport):
        tree = module('menu_surface').draw_definition('BUILDER', ctx)
        nodes = [tree]
        states = {}
        while nodes:
            node = nodes.pop()
            nodes.extend(node.children)
            if node.options.get('identifier') == 'bbe.set_cable_build_mode':
                states[node.options['props'].mode] = node.options['depress']
        assert states == {'NORMAL':False, 'COLLISION_SAFE':True}, states
    print('PASS last cable deletion, clear scene, new build, undo and Builder toggle')
    print('PASS first cable waits for a separate choice from Logic and the asset strip', flush=True)


steps = exercise()


def advance():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(advance, first_interval=1.5)

