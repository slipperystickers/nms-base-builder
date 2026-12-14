"""Exercise the compact Ship Manager over three viewport layouts using disposable saves."""
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module, report
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_ship_link_resilience import fixture

manager = module('save_editor.ship_management')
catalog = module('save_editor.ship_inventory')
save_manager = module('save_editor.save_manager').SaveManager
files = module('save_editor.ship_files')
native_windows = module('tools.asset_browser_operators').get_process_window_handles
wm = bpy.context.window_manager
window = bpy.context.window
scene = window.scene
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
if hasattr(bpy.context.preferences.extensions, 'use_online_access_handled'):
    bpy.context.preferences.extensions.use_online_access_handled = True


def view():
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return area, region


def current_layout():
    return (window.workspace.name, window.screen.show_fullscreen,
            [(a.type, a.x, a.y, a.width, a.height) for a in window.screen.areas])


def viewport_settings():
    area, _ = view()
    space = area.spaces.active
    controls = ('show_region_ui', 'show_region_toolbar', 'show_region_header', 'show_region_tool_header',
                'show_region_hud', 'show_region_asset_shelf', 'show_gizmo')
    object_filters = sorted(p.identifier for p in space.bl_rna.properties
                            if p.identifier.startswith('show_object_viewport_'))
    return ([getattr(space, name) for name in (*controls, *object_filters)],
            space.shading.type, space.overlay.show_overlays, space.region_3d.view_perspective,
            tuple(space.region_3d.view_rotation), tuple(space.region_3d.view_location), space.region_3d.view_distance)


def scene_snapshot():
    return (scene.as_pointer(), sorted((obj.name, obj.as_pointer(), tuple(tuple(row) for row in obj.matrix_world))
                                       for obj in scene.objects),
            sorted(o.name for o in bpy.context.selected_objects))


def wait_for(check, message, timeout=10):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, message
        yield .12


def press(event_type, at, char=None):
    kwargs = dict(unicode=char) if char else {}
    window.event_simulate(type=event_type, value='PRESS', x=at[0], y=at[1], **kwargs)
    window.event_simulate(type=event_type, value='RELEASE', x=at[0], y=at[1])


def inventory_fixture():
    root = fixture()
    for kind, ids in (
        ('Inventory_TechOnly', ('SHIPJUMP1', 'HDRIVEBOOST1', 'HDRIVEBOOST4', 'UP_PULSE4')),
        ('Inventory', ('LAUNCHFUEL', 'ANTIMATTER', 'HYPERFUEL1', 'CLAMPEARL', 'FUEL1', 'OXYGEN', 'ASTEROID2', 'CASING')),
    ):
        inv = manager.core.inventory(root, 'Main', 0, kind)
        manager.core.unlock(inv, tech=kind == 'Inventory_TechOnly')
        inv['Slots'] = [catalog.make_item(catalog.BY_ID[part], (col, 0)) for col, part in enumerate(ids)]
        if kind == 'Inventory':
            # Procedural salvage uses a different Product ID in a saved slot.
            inv['Slots'].append(dict(Id='^UP_FRHYP#14939', Type={'InventoryType':'Product'},
                                     Index={'X':0, 'Y':1}, Amount=1, MaxAmount=1))
        manager.core.set_inventory(root, 'Main', 0, kind, inv)
    return root


def click(action):
    ui = manager.ACTIVE_UI
    x, y, width, height, _ = next(b for b in ui._buttons if b[4] == action)
    at = int(ui._region.x + x + width*.8), int(ui._region.y + y + height/2)
    press('LEFTMOUSE', at)
    return at


def inspect_item_drag(ui, tab):
    source, destination = (0, 0), (1, 0)
    slot = lambda pos: manager.at(manager.current_inventory(), pos)['Id']
    before = slot(source), slot(destination)
    def point(pos):
        x, y, w, h, _ = next(b for b in ui._cells if b[4] == pos)
        return round(ui._region.x+x+w*.3), round(ui._region.y+y+h*.7)
    def send(kind, value, at):
        window.event_simulate(type=kind, value=value, x=at[0], y=at[1])
    def icon_position():
        icons = manager.FRAME['icons']
        if ui._drag and icons and icons[0][2] == before[0] and len(icons) <= 2:
            return icons[0][3:5]
    start, end = point(source), point(destination)
    send('LEFTMOUSE', 'PRESS', start)
    yield from wait_for(icon_position, 'Held item did not draw above the grid')
    initial = icon_position()
    send('MOUSEMOVE', 'NOTHING', end)
    yield from wait_for(lambda: icon_position() and icon_position() != initial, 'Held item did not follow the mouse')
    for axis in (0, 1):
        assert abs((icon_position()[axis]-initial[axis])*ui._panel_scale - (end[axis]-start[axis])) < 1
    assert (slot(source),slot(destination)) == before
    with bpy.context.temp_override(window=window,area=ui._area,region=ui._region):
        bpy.ops.screen.screenshot(filepath=str(QA / ('ship-manager-drag-' + tab + '.png')))
    send('LEFTMOUSE', 'RELEASE', end)
    yield from wait_for(lambda: not ui._drag and (slot(source),slot(destination)) == before[::-1],
                        'Release did not swap both items')
    send('LEFTMOUSE', 'PRESS', end)
    send('MOUSEMOVE', 'NOTHING', start)
    send('ESC', 'PRESS', start)
    send('LEFTMOUSE', 'RELEASE', start)
    yield .15
    assert not ui._drag and (slot(source),slot(destination)) == before[::-1]


def inspect_panel(mode):
    ui = manager.ACTIVE_UI
    region = ui._region
    x, y, w, h = ui._panel_bounds
    assert 0 <= x < x + w < region.width and 0 <= y < y + h < region.height, ui._panel_bounds
    assert len(ui._cells) == 60
    for bx, by, bw, bh, action in ui._buttons + ui._cells:
        assert x <= bx <= bx+bw <= x+w+1 and y <= by <= by+bh <= y+h+1, action
    if mode == 'normal':
        outside = (round(region.x + x + w/2), round(region.y + y/2))
        view_state = ui._area.spaces.active.region_3d
        distance = view_state.view_distance
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=outside[0], y=outside[1])
        yield .2
        press('WHEELUPMOUSE', outside)
        yield from wait_for(lambda: view_state.view_distance != distance, 'Exposed viewport did not receive zoom')
        view_state.view_distance = distance
        # Drag from the title at the left of the three equipment tabs.
        sx = round(region.x + x + .13*w)
        sy = round(region.y + y + h - .022*h)
        dx = 28 if region.width-x-w > x else -28
        dy = 18 if region.height-y-h > y else -18
        window.event_simulate(type='LEFTMOUSE', value='PRESS', x=sx, y=sy)
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=sx+dx, y=sy+dy)
        window.event_simulate(type='LEFTMOUSE', value='RELEASE', x=sx+dx, y=sy+dy)
        yield from wait_for(lambda: tuple(ui._panel_bounds[:2]) != (x,y), 'Title drag did not move the panel')
        for container, tab in (('Inventory', 'cargo'), ('Inventory_TechOnly', 'technology')):
            click(('container', container))
            yield from wait_for(lambda: manager.SESSION['container'] == container, 'Panel tabs missed the click after drag')
            items = manager.current_inventory()['Slots']
            artwork = module('save_editor.ship_inventory_art')
            session = manager.SESSION
            ship = manager.core.ships(session['root'],session['context'])[session['index']]
            overrides = manager.corvette_art(session, ship)
            keys = {artwork.icon_key(item['Type']['InventoryType'], item['Id'], overrides) for item in items}
            for item in items:
                grade = artwork.class_badge(item['Type']['InventoryType'], item['Id'])
                if grade:
                    keys.add(artwork.icon_key('Badge', grade))
            def page_drawn():
                atlas = manager.SESSION.get('inventory_icon_atlas') or {}
                return atlas.get('texture') is not None and keys <= atlas['bounds'].keys()
            yield from wait_for(page_drawn, f'Artwork did not reach the GPU for {tab}')
            if tab == 'cargo':
                x, y, width, height, _ = next(cell for cell in ui._cells if cell[4] == (0, 1))
                press('LEFTMOUSE', (round(region.x+x+width/2), round(region.y+y+height/2)))
                yield from wait_for(lambda: manager.SESSION['selected'] == (0, 1), 'Second cargo row missed the click')
            with bpy.context.temp_override(window=window,area=ui._area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA / ('ship-manager-' + tab + '.png')))
            bounds = {pos: list(cell) for *cell, pos in ui._cells}
            report('ship_manager_' + tab + '_layout', {
                'panel': list(ui._panel_bounds), 'region_origin': [region.x, region.y],
                'occupied': [[item['Id'], bounds[(item['Index']['X'], item['Index']['Y'])]] for item in items
                             if (item['Index']['X'], item['Index']['Y']) in bounds],
            })
            yield from inspect_item_drag(ui, tab)
            if tab == 'technology':
                # The charge changes independently of any technology in the cell.
                for col in range(5):
                    cell = (col, 4)
                    bx,by,bw,bh,_ = next(box for box in ui._cells if box[4]==cell)
                    press('LEFTMOUSE',(round(region.x+bx+bw/2),round(region.y+by+bh/2)))
                    yield from wait_for(lambda: session['selected']==cell and any(
                        b[4]==('add_special',None) for b in ui._buttons),'Add hyperslot missing')
                    click(('add_special',None))
                    yield from wait_for(lambda: any(b[4]==('remove_special',None) for b in ui._buttons),
                                        'Ship hyperslot addition failed')
                assert len(manager.current_inventory()['SpecialSlots']) >= 5
                click(('remove_special',None))
                yield from wait_for(lambda: any(b[4]==('add_special',None) for b in ui._buttons),
                                    'Ship hyperslot removal failed')


def edit_ship_name(s):
    ship = manager.core.ships(s['root'],'Main')[0]
    original = manager.core.get(ship,'Name')
    for value,key in [('x','ESC'),('Nova','RET')]:
        at = click(('rename',None))
        yield from wait_for(lambda: s.get('name_edit',{}).get('geometry'), 'Ship name field did not open')
        for letter in value:
            press(letter.upper(),at,letter)
        yield from wait_for(lambda: s['name_edit']['text']==value, 'Ship name field did not capture typing')
        press(key,at)
        yield from wait_for(lambda: 'name_edit' not in s, 'Ship name editor did not finish')
        assert manager.core.get(ship,'Name') == (original if key=='ESC' else value)


def edit_ship_stat(s):
    initial = manager.core.get(manager.ship_stats(manager.core.ships(s['original'], 'Main')[0])[3], 'Value')
    assert len([b for b in manager.ACTIVE_UI._buttons if b[4][0] == 'stat_field']) == 4
    at = click(('stat_field', 3))
    yield from wait_for(lambda: s.get('stat_edit',{}).get('row') == 3, 'Click did not focus Maneuverability')
    assert not s['busy'] and len(wm.windows) == 1
    for key, char in [('NINE','9'), ('ONE','1'), ('PERIOD','.'), ('FIVE','5')]:
        press(key, at, char)
    yield from wait_for(lambda: s['stat_edit']['text'] == '91.5' and 'bounds' in s['stat_edit'], 'Inline field lost text')
    ui = manager.ACTIVE_UI
    with bpy.context.temp_override(window=window, area=ui._area, region=ui._region):
        bpy.ops.screen.screenshot(filepath=str(QA / 'ship-manager-stat-edit.png'))
    press('RET', at)
    yield from wait_for(lambda: 'stat_edit' not in s and s.get('dirty'), 'Enter did not stage edited stat')
    assert manager.core.get(manager.ship_stats(manager.core.ships(s['root'], 'Main')[0])[3], 'Value') == 91.5
    assert manager.core.get(manager.ship_stats(manager.core.ships(s['original'], 'Main')[0])[3], 'Value') == initial


def open_and_close(mode, paths, save_edits):
    print(f'Ship Manager GUI: {mode} source, opening', flush=True)
    initial, settings, objects = current_layout(), viewport_settings(), scene_snapshot()
    handles = set(native_windows())
    initial_bytes = [path.read_bytes() for path in paths]
    area, region = view()
    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.bbe.ship_management('INVOKE_DEFAULT') == {'FINISHED'}
    yield from wait_for(lambda: manager.ACTIVE_UI and manager.ACTIVE_UI._buttons, 'Manager did not draw', 20)
    assert manager.MANAGER_WINDOW == window and window.scene == scene
    assert len(wm.windows) == 1 and set(native_windows()) <= handles
    assert current_layout() == initial
    ui = manager.ACTIVE_UI
    assert viewport_settings() == settings
    yield from inspect_panel(mode)
    region = ui._region
    size = [window.width, window.height, region.x, region.y, region.width, region.height]
    assert scene_snapshot() == objects
    s = manager.SESSION
    yield from edit_ship_name(s)
    yield from edit_ship_stat(s)
    at = click(('close', None))
    yield from wait_for(lambda: s['busy'], 'Close skipped the dirty draft review')
    press('ESC', at)
    yield from wait_for(lambda: not s['busy'], 'Cancel did not return to Ship Manager')
    assert manager.SESSION is s and manager.ACTIVE_UI is ui and s['dirty']
    assert manager.core.get(manager.ship_stats(manager.core.ships(s['root'], 'Main')[0])[3], 'Value') == 91.5
    assert initial_bytes == [path.read_bytes() for path in paths]
    if save_edits:
        click(('save', None))
        yield from wait_for(lambda: not s['busy'] and not s['dirty'], 'One-click save did not finish')
        expected = inventory_fixture()
        manager.core.rename_ship(expected,'Main',0,'Nova')
        manager.core.put(manager.ship_stats(manager.core.ships(expected,'Main')[0])[3], 'Value', 91.5)
        assert all(files.SaveFile(path).load() == expected for path in paths)
        click(('close', None))
    else:
        at = click(('close', None))
        yield from wait_for(lambda: s['busy'], 'Discard skipped review')
        press('RET', at)
    yield from wait_for(lambda: manager.SESSION is None and manager.ACTIVE_UI is None and
                        manager.MANAGER_WINDOW is None and current_layout() == initial, 'Builder layout was not restored')
    assert len(wm.windows) == 1 and set(native_windows()) <= handles
    assert window.scene == scene and viewport_settings() == settings and scene_snapshot() == objects
    if not save_edits:
        assert initial_bytes == [path.read_bytes() for path in paths]
    print(f'Ship Manager GUI: {mode} source restored', flush=True)
    return size


def test():
    yield .5
    # Dismiss Blender's first-run updater prompt in the disposable offline
    # profile before checking whether the manager passes viewport input through.
    _, region = view()
    press('ESC', (region.x + region.width//2, region.y + region.height//2))
    yield .25
    marker = bpy.data.objects.new('Ship Manager restoration fixture', None)
    scene.collection.objects.link(marker)
    marker.location = (13., -7., .5)
    bpy.context.view_layer.update()
    paths = []
    with tempfile.TemporaryDirectory(prefix='ship-manager-fixture-',dir=QA) as temp:
        folder = Path(temp)
        for name in ('save9.hg', 'save10.hg'):
            path = folder / name
            save = files.SaveFile(path)
            save.json_data = inventory_fixture()
            save.save()
            paths.append(path)
        with patch.object(save_manager,'get_current_slot_data',return_value={'saves': [str(p) for p in paths]}), \
             patch.object(save_manager,'get_current_base_identifiers',return_value=SimpleNamespace(save_context='Main',user_data=0)), \
             patch.object(save_manager,'refresh_bases_list'), \
             patch.object(files.backup_policy, 'settings', return_value=(str(folder/'backups'), 10)):
            # Discard exercises the dirty close path and keeps these generated HGs intact.
            size = yield from open_and_close('normal', paths, False)
            original = current_layout()
            for mode, hide_panels in (('maximized', False), ('fullscreen', True)):
                area, region = view()
                with bpy.context.temp_override(window=window, area=area, region=region):
                    assert bpy.ops.screen.screen_full_area(use_hide_panels=hide_panels) == {'FINISHED'}
                yield .5
                yield from open_and_close(mode, paths, save_edits=hide_panels)
                area, region = view()
                with bpy.context.temp_override(window=window, area=area, region=region):
                    assert bpy.ops.screen.screen_full_area(use_hide_panels=hide_panels) == {'FINISHED'}
                yield from wait_for(lambda: current_layout() == original, 'Original screen topology changed')
    report('ship_manager_window_chrome', {'version': bpy.app.version_string, 'window_and_content_bounds': size,
                                         'same_window': True, 'compact_viewport_panel': True, 'normal_maximized_and_fullscreen_restored': True,
                                         'dirty_cancel_discard_and_save_verified': True})


steps = test()


def run():
    try:
        assert len(wm.windows) == 1, 'Ship Manager opened another Blender window'
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        import os
        os._exit(9)


bpy.app.timers.register(run, first_interval=.8)

