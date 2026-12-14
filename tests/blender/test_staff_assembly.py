"""Render every assembly and exercise a clean draft through disposable paired saves."""
import copy
import hashlib
import itertools
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

import bpy

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import QA, module, report
staff = module('save_editor.equipment_staff')
parts = module('save_editor.staff_parts')
ui = module('save_editor.equipment_ui')
files = module('save_editor.equipment_files')
window = bpy.context.window
# Keep the separate updater's first-run prompt out of this disposable GUI test.
module('release_updates')._client.settings['auto_update_consent'] = 'declined'
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
if hasattr(bpy.context.preferences.extensions, 'use_online_access_handled'):
    bpy.context.preferences.extensions.use_online_access_handled = True


def confirm():
    for value in ('PRESS','RELEASE'):
        window.event_simulate(type='RET',value=value,x=window.width//2,y=window.height//2)


def click(x, y):
    for button, value in (('MOUSEMOVE','NOTHING'),('LEFTMOUSE','PRESS'),('LEFTMOUSE','RELEASE')):
        window.event_simulate(type=button, value=value, x=x, y=y)
        yield .08


def choose_paint(view, *, hex_code=None, cancel=False):
    """Interact with the real native popup and inspect its redraw and committed result."""
    form = view['operator']
    before = form._colours()
    draw = staff.BBE_OT_staff_colour.draw
    opened = {}
    def observe(op, context):
        draw(op, context)
        opened.update(region=context.region_popup, op=op)

    with patch.object(staff.BBE_OT_staff_colour, 'draw', observe):
        x,y,w,h = view['buttons']['colour','paint']
        scale = view['scale']
        rx,ry = view['region'].x,view['region'].y
        ox,oy = view['origin']
        anchor_x = round(rx+ox+(x+w/2)*scale)
        anchor_y = round(ry+oy+(y+h/2)*scale)
        yield from click(anchor_x, anchor_y)
        # Native popups determine their final position after their first layout.
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=anchor_x+2, y=anchor_y)
        yield .2
        assert view['colour_popup'], 'The release that opened the picker also dismissed it'
        popup = opened['region']
        assert popup.width > 0, 'Native picker bounds unavailable'
        def point(x_fraction, y_fraction):
            return round(popup.x+popup.width*x_fraction), round(popup.y+popup.height*y_fraction)
        # Fractions within the native popup work even when Blender flips it above the cursor.
        accept_xy = point(.27,.13)
        cancel_xy = point(.72,.13)
        if hex_code is None:
            original_hex = opened['op'].hex_value
            yield from click(*point(.465,.37))  # Red part of the wheel.
            assert opened['op'].hex_value != original_hex
        else:
            tx,ty = point(.49,.255)
            yield from click(tx,ty)
            window.event_simulate(type='A',value='PRESS',x=tx,y=ty,ctrl=True)
            number_keys = ('ZERO','ONE','TWO','THREE','FOUR','FIVE','SIX','SEVEN','EIGHT','NINE')
            for char in hex_code:
                key = number_keys[int(char)] if char.isdigit() else char.upper()
                window.event_simulate(type=key,value='PRESS',x=tx,y=ty,unicode=char)
            # A single click on Apply should accept a hex value still being typed.
            if cancel:
                window.event_simulate(type='RET',value='PRESS',x=tx,y=ty)
                yield .2
                assert opened['op'].hex_value == '#'+hex_code.upper()
        if not hex_code or cancel:
            assert tuple(form.paint) != before[0]
            assert view['render_stamp'][0][1] == form._colours()
        yield from click(*(cancel_xy if cancel else accept_xy))
        yield .2
        assert not view['colour_popup']
    after = form._colours()
    assert after[1:] == before[1:]
    if cancel:
        assert after == before
    elif hex_code:
        # Independent sRGB decode, verifying what will be written to the game.
        rgb = [int(hex_code[i:i+2],16)/255 for i in (0,2,4)]
        linear = [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb]
        assert max(abs(a-b) for a,b in zip(after[0],linear)) < .0001, (after[0], linear)
    else:
        assert after[0][0] > 3*max(after[0][1:]), after[0]
    assert view['render_stamp'][0][1] == after
    return after[0]


def test():
    import numpy as np
    from zipfile import ZipFile
    finish = module('save_editor.tool_finish')
    orbit = module('save_editor.equipment_orbit')
    with ZipFile(orbit.ARCHIVE) as archive:
        for part in archive.namelist():
            if not part.startswith('STAFF_'):
                diffuse,mask=finish.baked_faces(part)
                assert diffuse.shape==(len(orbit.mesh(part)[1]),3) and len(mask)==len(diffuse)
    saved = {'Colours':[dict(Palette=dict(Palette='Paint',ColourAlt='Primary',Index=-1),Colour=[0,0,1,1])]}
    tint = finish.saved_finish(ui.core.translate(saved,False))
    assert tint==finish.saved_finish(saved)
    original = finish.face_colours('multitool',finish.saved_finish({}))
    tinted = finish.face_colours('multitool',tint)
    mask = finish.baked_faces('multitool')[1]==finish.palette_channels()['Paint','Primary']
    assert mask.any() and np.any(tinted[mask]!=original[mask]) and np.all(tinted[mask,:2]==0)
    assert np.array_equal(tinted[~mask],original[~mask])
    for model in ('retromultitool','swarmmultitool'):
        diffuse, mask = finish.baked_faces(model)
        assert not mask.any() and len(np.unique(diffuse,axis=0))>100
    own = parts.new_staff('Existing')
    combos = itertools.product(*(dict(rows) for rows in parts.PARTS.values()))
    signatures = {hashlib.sha256(staff._image((ids,parts.DEFAULT_COLOURS))).digest() for ids in combos}
    assert len(signatures) == 252
    assert staff.is_modular(ui.core.translate(own,False))
    fake = {'Palette':{'Palette':'Sky','ColourAlt':'Primary','Index':9},'Colour':[.5,.3,.4,.9]}
    own['CustomisationData']['Colours'].append(fake)
    baseline = copy.deepcopy(own['CustomisationData'])
    changed = parts.customise(baseline,parts.groups(own),{2:(.1,.2,.3)})
    assert changed['Colours'][0] == fake and baseline == own['CustomisationData']
    assert parts.colours(changed)[2] == (.1,.2,.3)
    area = next(a for a in window.screen.areas if a.type=='VIEW_3D')
    region = next(r for r in area.regions if r.type=='WINDOW')
    yield .3
    for value in ('PRESS','RELEASE'):
        window.event_simulate(type='ESC',value=value,x=area.width//2,y=area.height//2)
    yield .35
    with tempfile.TemporaryDirectory(dir=QA) as folder:
        paths = [Path(folder)/name for name in ('save9.hg','save10.hg')]
        for i,path in enumerate(paths):
            stored = copy.deepcopy(own)
            parts.set_colour(stored['CustomisationData'], parts.PALETTES[0], (.2+i*.1,.4,.6))
            equipped = copy.deepcopy(stored['CustomisationData'])
            parts.set_colour(equipped, parts.PALETTES[0], (.8,.1,.4))
            point = files.SaveFile(path)
            point.json_data={'BaseContext':{'PlayerStateData':{'Multitools':[stored,{'Seed':[False,'0x0']}],
                'ActiveMultioolIndex':0,'CharacterCustomisationData':[{}, {}, {'CustomData':equipped}]}},
                'Unrelated':i}
            point.save()
        ui.SESSION = files.open_session(paths)
        s = ui.SESSION
        s.update(kind='MULTITOOL',tab=ui.TECH,index=0,dirty=False,busy=False)
        ui.reset_selection()
        window.event_simulate(type='MOUSEMOVE',value='NOTHING',x=window.width//2,y=window.height//2)
        yield .25
        def open_dialog(action):
            with bpy.context.temp_override(window=window,area=area,region=region):
                return bpy.ops.bbe.equipment_staff('INVOKE_DEFAULT',action=action)
        with patch.object(files.raw_json_core,'game_running',return_value=False), \
             patch.object(files.ship_files.backup_policy,'settings',return_value=(str(Path(folder)/'backups'),10)):
            for action in ('EDIT','CREATE'):
                assert not s['dirty']
                assert open_dialog(action) == {'RUNNING_MODAL'}
                yield .6
                assert staff.DIALOG_VIEW.get('render_target')
                if action == 'EDIT':
                    form=staff.DIALOG_VIEW['operator']
                    form.head='STAFF_HEAD_5A'
                    area.tag_redraw()
                    yield .15
                    edited_paint = yield from choose_paint(staff.DIALOG_VIEW)
                    yield from choose_paint(staff.DIALOG_VIEW, hex_code='349aed', cancel=True)
                else:
                    created_paint = yield from choose_paint(staff.DIALOG_VIEW, hex_code='19a4df')
                with bpy.context.temp_override(area=area,region=region):
                    bpy.ops.screen.screenshot(filepath=str(QA/('staff-'+action.lower()+'.png')))
                assert not s['dirty']
                confirm()
                yield .6
                assert s['dirty'] and not s['busy'], (action,s['dirty'],s['busy'])
                files.save_session(s)
                for i,path in enumerate(paths):
                    result=files.SaveFile(path).load()
                    rec=ui.data.tool(result,'Main',0)
                    assert parts.groups(rec)[0]=='STAFF_HEAD_5A'
                    assert parts.colours(rec['CustomisationData'])[0] == edited_paint
                    assert rec['CustomisationData']['Colours'][0] == fake
                    assert rec['CustomisationData'] == ui.core.player(result,'Main')['CharacterCustomisationData'][2]['CustomData']
                    if action=='CREATE':
                        created = ui.data.tool(result,'Main',1)
                        assert parts.is_modular(created)
                        assert parts.colours(created['CustomisationData'])[0] == created_paint
                    assert result['Unrelated'] == i
            before = copy.deepcopy(s['root'])
            assert open_dialog('CREATE') == {'CANCELLED'}
            assert before == s['root'] and not s['dirty'] and not s['busy']
        ui.release_view()
    report('staff_assembly',{'distinct_combinations':252,'clean_edit_and_create':True,'pair_saved':True,
                             'full_rack':True,'wheel_apply':True,'hex_apply':True,'picker_cancel':True})


steps=test()
def run():
    try: return next(steps)
    except StopIteration: bpy.ops.wm.quit_blender()
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(9)
bpy.app.timers.register(run,first_interval=1)

