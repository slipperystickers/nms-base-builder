"""Exercise drag-swap, context changes, tool selection and stat edits on a disposable save."""
import copy
import os
from pathlib import Path
import sys
import time
import traceback
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module, report
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_ship_link_resilience import fixture as ship_fixture

ui = module('save_editor.equipment_ui')
ship = module('save_editor.ship_management')
navigation = module('save_editor.equipment_manager')
core = module('save_editor.ship_core')
catalogue = module('save_editor.ship_inventory')
manager = module('save_editor.save_manager').SaveManager
SaveFile = module('save_editor.save_file').SaveFile
window = bpy.context.window


def inventory(ids, tech):
    inv = {'Slots': [], 'SpecialSlots': []}
    core.unlock(inv, tech=tech)
    for col, part in enumerate(ids):
        inv['Slots'].append(catalogue.make_item(catalogue.BY_ID[part], (col, 0)))
    return inv


def fixture():
    suit_ids = [i['id'] for i in catalogue.EQUIPMENT_TECHNOLOGY if catalogue.equipment_technology_allowed(i, 'EXOSUIT')][:2]
    tool_ids = [i['id'] for i in catalogue.EQUIPMENT_TECHNOLOGY if catalogue.equipment_technology_allowed(i, 'MULTITOOL')][:2]
    assert len(suit_ids) == len(tool_ids) == 2
    tool = inventory(tool_ids, True)
    tool['Class'] = {'InventoryClass':'B'}
    tool['BaseStatValues'] = [{'BaseStatID':'^WEAPON_DAMAGE','Value':12.0}]
    records = [dict(Seed=[True,'0x1'],Name='Test rifle',Resource={'Filename':'MODELS/COMMON/WEAPONS/MULTITOOL/MULTITOOL.SCENE.MBIN'},
                    Store=copy.deepcopy(tool)),
               dict(Seed=[True,'0x2'],Name='Test pistol',Resource={'Filename':'MODELS/COMMON/WEAPONS/MULTITOOL/PISTOL.SCENE.MBIN'},
                    Store=copy.deepcopy(tool)), dict(Seed=[False,'0x0'])]
    root = ship_fixture()
    core.player(root,'Main')['ArchivedMultitools'] = [dict(MultitoolData=copy.deepcopy(records[-1]),
        ArchivedName='',ArchivedInventoryClass={'InventoryClass':'C'},WeaponClass={'WeaponStatClass':'Pistol'})]
    core.player(root,'Main').update(Inventory=inventory(['SILICON','LAUNCHFUEL'] if 'SILICON' in catalogue.BY_ID else ['LAUNCHFUEL','FUEL1'],False),
                Inventory_TechOnly=inventory(suit_ids,True),Multitools=records,ActiveMultioolIndex=1, WeaponInventory=tool)
    return root


def wait(check, why):
    until = time.monotonic()+10
    while not check():
        assert time.monotonic()<until, why
        yield .08


def point(box):
    panel=ui.ACTIVE_UI
    return (round(panel._region.x+panel._bounds[0]+(box[0]+box[2]/2)*panel._scale),
            round(panel._region.y+panel._bounds[1]+(box[1]+box[3]/2)*panel._scale))


def event(name, value, xy, **args):
    window.event_simulate(type=name,value=value,x=xy[0],y=xy[1],**args)


def check_technology_hover():
    panel = ui.ACTIVE_UI
    occupied = next(box for box in panel._cells if box[4] in ui.SESSION['cells'])
    expected = ui.SESSION['cells'][occupied[4]]
    with patch.object(ship, 'draw_technology_hover', wraps=ship.draw_technology_hover) as card:
        event('MOUSEMOVE', 'NOTHING', point(occupied))
        yield from wait(lambda: any(call.args[0] is expected for call in card.call_args_list),
                        'Moving over technology did not draw its stats')


def orbit_and_zoom(xy):
    destination = (xy[0]+80,xy[1]+42)
    event('RIGHTMOUSE','PRESS',xy)
    event('MOUSEMOVE','NOTHING',destination)
    event('RIGHTMOUSE','RELEASE',destination)
    event('WHEELUPMOUSE','PRESS',xy)


def pan_and_return(camera, xy):
    center = camera.center.copy()
    rotation, zoom = camera.rotation.copy(), camera.zoom
    goal = (xy[0]+32, xy[1]-17)
    for start,end in ((xy,goal),(goal,xy)):
        revision = camera.revision
        event('LEFTMOUSE','PRESS',start)
        event('MOUSEMOVE','NOTHING',end)
        event('LEFTMOUSE','RELEASE',end)
        yield from wait(lambda: camera.revision>revision and camera.drag is None,'Preview pan missed')
        if start == xy:
            assert camera.center.x>center.x and camera.center.y<center.y
    assert (center-camera.center).length < .0001
    assert camera.rotation == rotation and camera.zoom == zoom


def click(action):
    xy=point(next(b for b in ui.ACTIVE_UI._buttons if b[4]==action))
    event('LEFTMOUSE','PRESS',xy)
    event('LEFTMOUSE','RELEASE',xy)
    return xy


def click_ship(action):
    host = ship.ACTIVE_UI
    x,y,w,h,_ = next(b for b in host._buttons if b[4]==action)
    xy = round(host._region.x+x+w/2), round(host._region.y+y+h/2)
    event('LEFTMOUSE','PRESS',xy)
    event('LEFTMOUSE','RELEASE',xy)
    return xy


def staff_point(view, box):
    x,y,w,h=box
    ox,oy=view['origin']
    region=view['region']
    return (round(region.x+ox+(x+w/2)*view['scale']),round(region.y+oy+(y+h/2)*view['scale']))


def click_staff(view,key):
    xy=staff_point(view,view['buttons'][key])
    event('LEFTMOUSE','PRESS',xy)
    event('LEFTMOUSE','RELEASE',xy)
    return xy


def assert_rendered_preview(panel,area,region):
    import numpy as np
    path=QA/'equipment-tool-first-expanded.png'
    with bpy.context.temp_override(area=area,region=region):
        bpy.ops.screen.screenshot(filepath=str(path))
    image=bpy.data.images.load(str(path))
    try:
        width,height=image.size
        rgba=np.empty(width*height*4,dtype=np.float32)
        image.pixels.foreach_get(rgba)
        pixels=rgba.reshape(height,width,4)
        x,y,w,h=panel._preview_box
        x=round(region.x+panel._bounds[0]+x*panel._scale)
        y=round(region.y+panel._bounds[1]+y*panel._scale)
        # The panel's already-drawn background can conceal a missing first blit.
        canvas=pixels[y+4:y+round(h*panel._scale)-4,x+4:x+round(w*panel._scale)-4,:3]
        visible=np.any(np.abs(canvas-canvas[0,0])>.01,axis=2)
        assert visible.mean()>.02,'Expanded preview has no visible model on its first frame'
    finally:
        bpy.data.images.remove(image)


def test():
    from tempfile import TemporaryDirectory
    area=next(a for a in window.screen.areas if a.type=='VIEW_3D')
    region=next(r for r in area.regions if r.type=='WINDOW')
    event('ESC','PRESS',(region.x+30,region.y+30))
    event('ESC','RELEASE',(region.x+30,region.y+30))
    yield .4
    with TemporaryDirectory(dir=QA) as folder:
        path=Path(folder)/'save9.hg'
        save=SaveFile(path)
        save.json_data=fixture()
        save.save()
        original=path.read_bytes()
        with patch.object(manager,'get_current_slot_data',return_value={'saves':[str(path)]}):
            with bpy.context.temp_override(area=area,region=region):
                assert bpy.ops.bbe.equipment_management('INVOKE_DEFAULT')=={'FINISHED'}
            tabs = [('manager_tab',key) for key in ('SHIPS','EXOSUIT','MULTITOOL')]
            yield from wait(lambda: ship.ACTIVE_UI and all(
                action in [b[4] for b in ship.ACTIVE_UI._buttons] for action in tabs),'Ship tab header missing')
            host, handler = ship.ACTIVE_UI, ship.HANDLER
            assert navigation.active_tab()=='SHIPS' and ui.ACTIVE_UI is None
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-ships.png'))
            click_ship(('manager_tab','EXOSUIT'))
            yield from wait(lambda: ui.ACTIVE_UI and len(ui.ACTIVE_UI._cells)==60,'Suit grid missing')
            panel=ui.ACTIVE_UI
            assert [b[4] for b in panel._buttons if b[4][0]=='manager_tab']==tabs
            assert all(b[4][0]!='kind' for b in panel._buttons)
            yield from check_technology_hover()
            empty=point(panel._cells[2])
            event('LEFTMOUSE','PRESS',empty)
            event('LEFTMOUSE','RELEASE',empty)
            yield from wait(lambda: any(b[4]==('add',None) for b in panel._buttons),'Add item unavailable')
            at=click(('add',None))
            yield from wait(lambda: ui.SESSION['busy'],'Item search did not open')
            yield .3
            event('RET','PRESS',at)
            event('RET','RELEASE',at)
            yield from wait(lambda: (2,0) in ui.SESSION['cells'] and not ui.SESSION['busy'],'Item search did not insert technology')
            click(('tab',ui.CARGO))
            yield from wait(lambda: ui.SESSION['tab']==ui.CARGO,'Cargo tab missed click')
            panel=ui.ACTIVE_UI
            a,b=(point(panel._cells[i]) for i in (0,1))
            first=ui.SESSION['cells'][(0,0)]['Id']
            second=ui.SESSION['cells'][(1,0)]['Id']
            event('LEFTMOUSE','PRESS',a)
            event('MOUSEMOVE','NOTHING',b)
            yield from wait(lambda: panel._drag,'Drag failed to capture cargo')
            event('LEFTMOUSE','RELEASE',b)
            yield from wait(lambda: ui.SESSION['cells'][(0,0)]['Id']==second,'Swap did not commit')
            assert ui.SESSION['cells'][(1,0)]['Id']==first
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-exosuit.png'))
            click(('manager_tab','MULTITOOL'))
            yield from wait(lambda: ui.SESSION['kind']=='MULTITOOL' and ui.SESSION['index']==1,'Equipped tool missed')
            yield from wait(lambda: any(b[4]==('stat','Damage') for b in panel._buttons),'Stat field missing')
            yield from check_technology_hover()
            click(('tool',0))
            yield from wait(lambda: ui.SESSION['index']==0,'Tool selector missed click')
            xy=click(('stat','Damage'))
            yield from wait(lambda: ui.SESSION['edit'],'Stat field focus missed')
            event('NINE','PRESS',xy,unicode='9')
            event('RET','PRESS',xy)
            yield from wait(lambda: ui.SESSION['stats']['Damage']==9.0,'Inline edit failed')
            assert ui.data.tool_stats(ui.SESSION['root'],'Main',1)['Damage']==12
            carried = next(b for b in panel._buttons if b[4]==('rack_view',False))
            rack_tab = next(b for b in panel._buttons if b[4]==('rack_view',True))
            assert carried[1]==rack_tab[1] and carried[0]+carried[2] <= rack_tab[0]
            click(('tool_class','S'))
            yield from wait(lambda: ui.data.tool_class(ui.SESSION['root'],'Main',0)=='S','Carried class change missed')
            xy=click(('rename',None))
            yield from wait(lambda: ui.SESSION.get('name_edit'),'Rename pencil missed')
            event('N','PRESS',xy,unicode='N')
            event('ESC','PRESS',xy)
            yield from wait(lambda: not ui.SESSION.get('name_edit'),'Rename cancel missed')
            assert ui.SESSION['tool']['Name']=='Test rifle'
            click(('rename',None))
            yield from wait(lambda: ui.SESSION.get('name_edit'),'Carried rename missed')
            for letter in 'Orbit':
                event(letter.upper(),'PRESS',xy,unicode=letter)
            event('RET','PRESS',xy)
            yield from wait(lambda: ui.SESSION['tool']['Name']=='Orbit','Carried name was not applied')
            click(('manager_tab','SHIPS'))
            yield from wait(lambda: navigation.active_tab()=='SHIPS' and any(
                b[4]==('save',None) for b in host._buttons),'Ship view missed staged equipment changes')
            assert ship.ACTIVE_UI is host and ship.HANDLER==handler
            click_ship(('manager_tab','EXOSUIT'))
            yield from wait(lambda: navigation.active_tab()=='EXOSUIT' and ui.ACTIVE_UI._cells,
                            'Exosuit tab failed to reopen')
            assert ui.ACTIVE_UI is panel and ui.SESSION['tab']==ui.CARGO
            assert ui.SESSION['cells'][(1,0)]['Id']==first and ui.SESSION['selected']==(1,0)
            click(('manager_tab','MULTITOOL'))
            yield from wait(lambda: navigation.active_tab()=='MULTITOOL' and ui.ACTIVE_UI._cells,
                            'Multi-tool tab failed to reopen')
            assert ui.SESSION['index']==0 and ui.SESSION['stats']['Damage']==9.0
            assert module('save_editor.staff_parts').model_name(ui.SESSION['tool'])=='multitool'
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-multitool.png'))
            click(('preview_expand',True))
            yield from wait(lambda: panel._preview_box and panel._preview_box[2]>900,'Enlarged preview missing')
            assert_rendered_preview(panel,area,region)
            camera=panel._camera
            orbit_and_zoom(point(panel._preview_box))
            yield from wait(lambda: camera.zoom>1 and camera.revision>=2,'Tool orbit or zoom failed')
            yield from pan_and_return(camera,point(panel._preview_box))
            click(('preview_expand',False))
            yield from wait(lambda: panel._preview_box and panel._preview_box[2]<900,'Return to inventory failed')
            staff=module('save_editor.equipment_staff')
            at=click(('staff','CREATE'))
            yield from wait(lambda: ui.SESSION['busy'] and staff.DIALOG_VIEW and staff.DIALOG_VIEW.get('render_target'),'Staff preview missing')
            view=staff.DIALOG_VIEW
            preview_center=staff_point(view,staff.staff_builder_ui.PREVIEW)
            orbit_and_zoom(preview_center)
            yield from wait(lambda: view['camera'].zoom>1 and view['render_stamp'][1]>=2,'Staff orbit and zoom failed')
            yield from pan_and_return(view['camera'],preview_center)
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-staff-initial.png'))
            for field,options in staff.staff_parts.PARTS.items():
                click_staff(view,('gallery',field))
                yield from wait(lambda: all(('choose',key) in view['buttons'] for key,_ in options),'Options missing')
                assert all(staff.staff_builder_ui.ship_inventory_art.pixels_for('Product',staff.staff_builder_ui.PART_PRODUCTS[name])
                           for _,name in options)
                with bpy.context.temp_override(area=area,region=region):
                    bpy.ops.screen.screenshot(filepath=str(QA/('equipment-staff-'+field+'.png')))
                chosen=options[-1][0]
                click_staff(view,('choose',chosen))
                yield from wait(lambda: chosen in view['render_stamp'][0][0] and view['gallery'] is None,'Part choice failed')
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-staff-create.png'))
            event('ESC','PRESS',at)
            event('ESC','RELEASE',at)
            yield from wait(lambda: not ui.SESSION['busy'],'Staff cancel failed')
            assert len(ui.SESSION['tools'])==2
            click(('staff','CREATE'))
            yield from wait(lambda: staff.DIALOG_VIEW and ('grade','S') in staff.DIALOG_VIEW['buttons'],'Class picker missing')
            view=staff.DIALOG_VIEW
            name_xy=click_staff(view,('name',None))
            yield from wait(lambda: view.get('name_edit'),'New staff name editor missing')
            for letter in 'Beacon':
                event(letter.upper(),'PRESS',name_xy,unicode=letter)
            event('RET','PRESS',name_xy)
            yield from wait(lambda: view['operator'].name=='Beacon','New staff name did not apply')
            click_staff(view,('grade','S'))
            yield from wait(lambda: view['operator'].grade=='S','Staff class click missed')
            click_staff(view,('accept',None))
            yield from wait(lambda: not ui.SESSION['busy'] and len(ui.SESSION['tools'])==3,'Staff creation failed')
            assert ui.SESSION['index']==2 and ui.SESSION['dirty']
            assert ui.SESSION['tool']['Name']=='Beacon'
            assert ui.SESSION['tool']['Store']['Class']['InventoryClass']=='S'
            assert len(ui.SESSION['special'])==4
            extra_cell = next(pos for pos in sorted(ui.SESSION['valid']) if pos not in ui.SESSION['special'])
            extra_xy = point(next(b for b in panel._cells if b[4]==extra_cell))
            event('LEFTMOUSE','PRESS',extra_xy)
            event('LEFTMOUSE','RELEASE',extra_xy)
            yield from wait(lambda: ui.SESSION['selected']==extra_cell and any(
                b[4]==('add_special',None) for b in panel._buttons),'Missing Add hyperslot')
            click(('add_special',None))
            yield from wait(lambda: len(ui.SESSION['special'])==5 and any(
                b[4]==('remove_special',None) for b in panel._buttons),'Could not create a fifth hyperslot')
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-extra-hyperslot.png'))
            click(('remove_special',None))
            yield from wait(lambda: len(ui.SESSION['special'])==4,'Could not remove the extra hyperslot')
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-staff-created.png'))
            click(('staff','CREATE'))
            yield from wait(lambda: 'No free carried slot' in ui.SESSION['error'],'Missing capacity warning')
            staff_record = copy.deepcopy(ui.SESSION['tool'])
            click(('archive',None))
            yield from wait(lambda: any(b[4]==('retrieve',0) for b in panel._buttons),'Rack transfer missing')
            rack = core.get(core.player(ui.SESSION['root'],'Main'),'ArchivedMultitools')
            assert rack[0]['MultitoolData']==staff_record and rack[0]['WeaponClass']['WeaponStatClass']=='Staff'
            click(('tool_class','A'))
            yield from wait(lambda: rack[0]['ArchivedInventoryClass']['InventoryClass']=='A','Rack class missed')
            xy=click(('rename',None))
            yield from wait(lambda: ui.SESSION.get('name_edit'),'Rack rename pencil missed')
            for letter in 'Nova':
                event(letter.upper(),'PRESS',xy,unicode=letter)
            event('RET','PRESS',xy)
            yield from wait(lambda: rack[0]['ArchivedName']=='Nova','Rack name was not applied')
            staff_record = copy.deepcopy(rack[0]['MultitoolData'])
            files = module('save_editor.equipment_files')
            def verify_transfers():
                draft = ui.SESSION
                replay = files.apply_changes(draft['original'],draft['root'],copy.deepcopy(draft['original']),
                                             draft['rack_transfers'])
                assert replay == draft['root']
            verify_transfers()
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.screen.screenshot(filepath=str(QA/'equipment-weapon-rack.png'))
            click(('retrieve',0))
            yield from wait(lambda: not ui.SESSION['rack_view'] and ui.SESSION['tool']==staff_record,'Retrieve failed')
            verify_transfers()
            click(('close',None))
            yield from wait(lambda: ship.SESSION['busy'],'Missing discard prompt')
            event('RET','PRESS',xy)
            event('RET','RELEASE',xy)
            yield from wait(lambda: ui.SESSION is None,'Discard failed')
            assert ship.ACTIVE_UI is None and ship.HANDLER is None and path.read_bytes()==original
            with bpy.context.temp_override(area=area,region=region):
                bpy.ops.bbe.equipment_management('INVOKE_DEFAULT',kind='MULTITOOL')
            yield from wait(lambda: ui.ACTIVE_UI and any(
                b[4]==('tool_class','S') for b in ui.ACTIVE_UI._buttons),'Multi-Tool tab failed to reopen')
            click(('tool_class','S'))
            yield from wait(lambda: ui.SESSION['dirty'] and len(ui.SESSION['special'])==4,
                            'Class change did not populate the equipment draft')
            with patch.object(files.raw_json_core,'game_running',return_value=False), \
                    patch.object(manager,'refresh_bases_list'), \
                    patch.object(files.ship_files.backup_policy,'settings',return_value=(str(QA/'backups'),10)):
                click(('save',None))
                yield from wait(lambda: not navigation.dirty(),'Equipment tab required additional save confirmation')
            saved=core.player(SaveFile(path).load(),'Main')
            assert len(saved['Multitools'][1]['Store']['SpecialSlots'])==4
            assert saved['WeaponInventory']['SpecialSlots']==saved['Multitools'][1]['Store']['SpecialSlots']
            click(('close',None))
            yield from wait(lambda: ship.SESSION is None,'Saved manager did not close')
    report('equipment_manager',{'add_technology':True,'cargo_swap':True,'default_equipped':True,'select_other_tool':True,
        'inline_stats':True,'staff_live_head':True,'staff_create_and_cancel':True,'discard':True,
        'tool_and_staff_preview_pan_orbit_zoom':True,
        'single_host':True,'three_header_tabs':True,'draft_and_selection_across_tabs':True})


steps=test()
def run():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(9)

bpy.app.timers.register(run,first_interval=1)

