"""Real dialog and progress repaint test, using only generated HG/account files.

Run factory-startup Blender with --enable-event-simulate. NMS_KUMA_TEST_ADDON
selects source/installed code; BBE_UNLOCK_QA_DIR keeps their outputs separate.
"""
from pathlib import Path
import copy
import hashlib
import json
import os
import sys
import traceback
from types import SimpleNamespace
import bpy
sys.path.insert(0,str(Path(__file__).parent))
from test_support import module,QA as DEFAULT_QA
QA=Path(os.environ.get('BBE_UNLOCK_QA_DIR',str(DEFAULT_QA/'unlock-currency-source')))
QA.mkdir(parents=True,exist_ok=True)
(QA/'tmp').mkdir(exist_ok=True)
bpy.context.preferences.filepaths.temporary_directory=str(QA/'tmp')
bpy.context.preferences.view.show_splash=False
ui=module('save_editor.buildable_unlocks_ui')
progress_ui=module('progress_ui')
save_module=module('save_editor.save_file')
manager=module('save_editor.save_manager')
backups=module('save_editor.backup_policy')
core=ui.core
fixture=QA/'generated-account';fixture.mkdir(exist_ok=True)
backups.settings=lambda:(str(QA/'verified-backups'),20)
previous_backups=set((QA/'verified-backups').rglob('*.hg'))
# Large unrelated records exercise real parsing, preservation and compression.
payload=[dict(Index=i,Seed=2**63+i,Text='Unrelated fixture data '+str(i),Values=[i%13,.125,-2]) for i in range(65000)]
original_roots={}
for index,filename in enumerate(('save9.hg','save10.hg')):
    root=dict(BaseContext=dict(PlayerStateData=dict(KnownProducts=['^KEEP_PRODUCT'],KnownTech=['^KEEP_TECH'],
                KnownSpecials=['^KEEP_SPECIAL'],Units=1000+index,Nanites=200+index,Specials=30+index,
                HasDiscoveredPurpleSystems=False, MissionVersion=41,
                MissionProgress=[{'Mission':f'^WATERSTORY{n}', 'Progress':-1,
                                  'Seed':0, 'PreservePoint':index} for n in range(1,6)],
                Inventory={'Preserve':index})),
              ExpeditionContext=dict(PlayerStateData=dict(KnownProducts=['^SEASON_KEEP'],KnownTech=[],KnownSpecials=[],
                Units=11,Nanites=22,Specials=33)),
              CommonStateData={'SaveName':'Disposable currency UI fixture','SaveUniversalId':'0x123456789ABCDEF0'},
              UnrelatedRecords=payload,Unknown={'Sentinel':index,'Unicode':'星🚀'})
    path=fixture/filename
    save=save_module.SaveFile(path);save.json_data=root;save.save()
    original_roots[str(path.resolve())]=root
account={'UserSettingsData':{field:['^ACCOUNT_KEEP'] for field in core.ACCOUNT_FIELDS},'UnknownAccount':{'Keep':987}}
(fixture/'accountdata.hg').write_bytes(json.dumps(account).encode()+b'\0')
(fixture/'mf_accountdata.hg').write_bytes(b'untouched account metadata fixture')
original_bytes={p.name:p.read_bytes() for p in fixture.glob('*.hg')}
paths=list(original_roots)
manager.SaveManager.get_current_slot_data=lambda self:{'saves':paths}
manager.SaveManager.get_current_base_identifiers=lambda self:SimpleNamespace(save_context='Main')
state={'step':0,'populate_calls':0,'frames':[],'samples':{},'waits':0}
window=bpy.context.window
area=next(a for a in window.screen.areas if a.type=='VIEW_3D')
region=next(r for r in area.regions if r.type=='WINDOW')

def view_context():return bpy.context.temp_override(window=window,area=area,region=region)
original_populate=ui._populate
def counted_populate(*args,**kwargs):
    state['populate_calls']+=1
    return original_populate(*args,**kwargs)
ui._populate=counted_populate
menus=module('menu_surface')

def panel():
    return next(p for p in menus._sessions.values() if p.menu == 'PROGRESSION_REWARDS')

def click(predicate):
    surface = panel()
    node, geometry = next((n, g) for n, g in surface.leaves if predicate(n.options) and n.can_click)
    x, y, w, h = surface.rect(geometry)
    assert surface.visible((x, y, w, h)), node.options
    yield from click_at(x+w/2, y+h/2)

def click_at(x, y):
    for kind, value in [('MOUSEMOVE','NOTHING'), ('LEFTMOUSE','PRESS'), ('LEFTMOUSE','RELEASE')]:
        window.event_simulate(type=kind, value=value, x=int(region.x+x), y=int(region.y+y))
        yield .22

def enter_text(text):
    digits = ('ZERO','ONE','TWO','THREE','FOUR','FIVE','SIX','SEVEN','EIGHT','NINE')
    for character in text:
        if character.isdigit():
            key = digits[int(character)]
        else:
            key = {' ': 'SPACE', ',': 'COMMA'}.get(character, character.upper())
        window.event_simulate(type=key,value='PRESS',unicode=character)
        window.event_simulate(type=key,value='RELEASE')
    yield .3

original_update=progress_ui.Activity.update
def activity_update(self,fraction,detail=None):
    state['samples'].setdefault(self.title,[]).append(float(fraction))
    return original_update(self,fraction,detail)
progress_ui.Activity.update=activity_update
original_redraw=progress_ui.Activity._redraw
def capture_redraw(self,force=False):
    before=self._last_draw
    result=original_redraw(self,force)
    if self._last_draw!=before and self._owns_ui:
        kind='opening' if self.title.startswith('Opening') else 'saving' if self.title.startswith('Saving') else 'other'
        existing=[f for f in state['frames'] if f['kind']==kind]
        if kind!='other' and len(existing)<8:
            path=QA/f'{kind}-progress-{len(existing):02}.png'
            with view_context():bpy.ops.screen.screenshot(filepath=str(path))
            state['frames'].append(dict(kind=kind,fraction=self.fraction,detail=self.detail,path=str(path)))
    return result
progress_ui.Activity._redraw=capture_redraw

def finish(passed,error=''):
    result={key:value for key,value in state.items() if key not in ('dialog','selected_row')}
    result.update(status='PASS' if passed else 'FAIL',error=error,addon=str(Path(ui.__file__).parents[1]),
                  only_generated_save_files=True,requested_balances={'Units':4294967295,'Nanites':654321,'Quicksilver':123456})
    (QA/'result.json').write_text(json.dumps(result,indent=2))
    print('UNLOCK_CURRENCY_PROGRESS_UI_'+result['status'],error,flush=True)
    bpy.ops.wm.quit_blender()

def test_bulk_cancel():
    before={p.name:p.read_bytes() for p in fixture.glob('*.hg')}
    backups_before=set((QA/'verified-backups').rglob('*.hg'))
    with view_context():
        assert bpy.ops.bbe.buildable_unlocks('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .5
    review=ui._state(bpy.context)
    def checked():
        return {row.item_key for row in review.items if row.selected}
    def bulk(scope):
        return click(lambda o:o.get('bulk_scope')==scope)
    def master_state(scope):
        return next(n.options['bulk_state'] for n,_ in panel().leaves if n.options.get('bulk_scope')==scope)
    save={row.item_key for row in review.items if row.supported and not row.already_known and not row.account_reward}
    account={row.item_key for row in review.items if row.supported and not row.already_known and row.account_reward}
    assert save and account and not checked()
    yield from click(lambda o:o.get('tab')=='Currencies')
    yield from click(lambda o:o.get('key')=='selected' and o['data'].name=='Nanites')
    amounts=[(r.name,r.amount,r.selected) for r in review.currencies]
    yield from click(lambda o:o.get('tab')=='Blueprints')
    yield from click(lambda o:o.get('text')=='Filters')
    yield from click(lambda o:o.get('key')=='category')
    surface=panel()
    x,top,width,count=surface.choice_geometry()
    category='Construction / Advanced Technology'
    index=next(i for i,v in enumerate(surface.dropdown['items']) if v[0]==category)
    assert index<count
    yield from click_at(x+width/2, top-(index+.5)*31*surface.scale)
    assert review.category==category
    filtered={row.item_key for row in review.items if row.category==category and row.item_key in save|account and row.section=='Blueprints'}
    assert len(filtered)>sum('toggle_index' in n.options for n,_ in panel().leaves)
    yield from click(lambda o:'toggle_index' in o)
    assert master_state('MATCHES')=='PARTIAL' and len(checked())==1
    yield from bulk('MATCHES')
    assert checked()==filtered and master_state('MATCHES')=='ALL'
    with view_context():
        bpy.ops.screen.screenshot(filepath=str(QA/'bulk-category.png'))
    yield from bulk('MATCHES')
    assert not checked() and master_state('MATCHES')=='EMPTY'
    yield from bulk('SAVE')
    assert checked()==save and master_state('SAVE')=='ALL'
    yield from bulk('ACCOUNT')
    assert checked()==save|account and master_state('ACCOUNT')=='ALL'
    yield from bulk('SAVE')
    assert checked()==account
    yield from bulk('ACCOUNT')
    assert not checked()
    yield from bulk('SAVE')
    assert [(r.name,r.amount,r.selected) for r in review.currencies]==amounts
    yield from click(lambda o:o.get('text')=='Cancel')
    assert ui.SESSION is None
    assert before=={p.name:p.read_bytes() for p in fixture.glob('*.hg')}
    assert set((QA/'verified-backups').rglob('*.hg'))==backups_before
    state['bulk_scopes_verified']=['MATCHES','SAVE','ACCOUNT']
    state['bulk_cancel_write_free']=True

def test():
    window.event_simulate(type='ESC',value='PRESS')
    window.event_simulate(type='ESC',value='RELEASE')
    yield .5
    with view_context():
        assert bpy.ops.bbe.buildable_unlocks('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
        assert any(p.menu == 'PROGRESSION_REWARDS' for p in menus._sessions.values()), (list(menus._sessions),bpy.context.area)
    yield .6
    assert state['populate_calls'] == 1
    assert {p.name:p.read_bytes() for p in fixture.glob('*.hg')} == original_bytes
    assert progress_ui._active is None
    review=ui._state(bpy.context)
    assert ui.SESSION and len(review.currencies)==3 and not any(row.selected for row in review.currencies)
    assert all(row.mixed for row in review.currencies)
    assert panel().width < 700
    assert not next(n for n,_ in panel().leaves if n.options.get('proceed')).can_click
    for tab in ('Blueprints', 'Progression', 'Rewards'):
        yield from click(lambda o:o.get('tab') == tab)
        if tab == 'Blueprints':
            yield from click(lambda o:'item_index' in o and bool(review.items[o['item_index']].object_ids))
            assert any('selected_preview' in n.options for n,_ in panel().leaves)
        if tab == 'Progression':
            with view_context():
                bpy.ops.screen.screenshot(filepath=str(QA/'progression-catalog.png'))
            reason_index = next(n.options['reason_index'] for n,_ in panel().leaves if 'reason_index' in n.options)
            unavailable = review.items[reason_index]
            assert unavailable.reason and not unavailable.selected
            for control in ('item_index', 'reason_index'):
                yield from click(lambda o: o.get(control) == reason_index)
                assert review.active == reason_index and not unavailable.selected
                assert any(n.options.get('text') == unavailable.reason and 'detail_lines' in n.options
                           for n,_ in panel().leaves)
            yield from click(lambda o:'toggle_index' in o and review.items[o['toggle_index']].item_id == 'PURPLE_SYSTEMS')
            yield from click(lambda o:o.get('key')=='search')
            yield from enter_text('dreams')
            window.event_simulate(type='RET',value='PRESS')
            yield .3
            yield from click(lambda o:'toggle_index' in o and review.items[o['toggle_index']].item_id == 'WATERSTORY')
        with view_context():
            bpy.ops.screen.screenshot(filepath=str(QA/f'{tab.lower()}.png'))
    yield from click(lambda o:'toggle_index' in o and review.items[o['toggle_index']].account_reward)
    reward = next(row for row in review.items if row.selected and row.account_reward)
    state['selected_reward_key'] = reward.item_key
    reward_spec=next(i for i in ui.SESSION['catalogue']['items'] if core.item_key(i)==reward.item_key)
    yield from click(lambda o:o.get('tab')=='Currencies')
    with view_context():
        bpy.ops.screen.screenshot(filepath=str(QA/'currency-dialog-before.png'))
    for name, amount in {'Units':'4,294,967,295','Nanites':'654,321','Quicksilver':'123,456'}.items():
        yield from click(lambda o:o.get('key')=='selected' and o['data'].name==name)
        yield from click(lambda o:o.get('key')=='amount' and o['data'].name==name)
        yield from enter_text(amount)
        window.event_simulate(type='RET', value='PRESS')
        yield .3
    yield from click(lambda o:o.get('key')=='game_closed')
    with view_context():
        bpy.ops.screen.screenshot(filepath=str(QA/'currency-dialog-ready.png'))
    yield from click(lambda o:o.get('proceed'))
    assert ui.SESSION is None
    assert progress_ui._active is None
    for path,original in original_roots.items():
        actual=save_module.SaveFile(path).load()
        assert {name:core.currency_value(actual,'Main',name) for name in core.CURRENCY_FIELDS}=={
            'Units':4294967295,'Nanites':654321,'Quicksilver':123456}
        assert actual['ExpeditionContext']==original['ExpeditionContext']
        assert actual['UnrelatedRecords']==original['UnrelatedRecords'] and actual['Unknown']==original['Unknown']
        assert actual['BaseContext']['PlayerStateData']['Inventory']==original['BaseContext']['PlayerStateData']['Inventory']
        assert '^KEEP_PRODUCT' in actual['BaseContext']['PlayerStateData']['KnownProducts']
        player=actual['BaseContext']['PlayerStateData']
        assert player['HasDiscoveredPurpleSystems'] and '^HDRIVEBOOST4' in player['KnownTech']
        assert [row['Progress'] for row in player['MissionProgress']]==[11,12,12,8,38]
        assert '^MOONPOOL' in player['KnownProducts'] and '^SPEC_DIVEHELMET' in player['KnownSpecials']
    actual_account=json.loads((fixture/'accountdata.hg').read_bytes().rstrip(b'\0'))
    expected_account=copy.deepcopy(account)
    expected_account['UserSettingsData'][reward_spec['account_field']].append('^'+reward_spec['account_id'].lstrip('^'))
    assert actual_account==expected_account
    assert (fixture/'mf_accountdata.hg').read_bytes()==original_bytes['mf_accountdata.hg']
    copies=set((QA/'verified-backups').rglob('*.hg')) - previous_backups
    assert {p.name for p in copies}==set(original_bytes)
    assert all(p.read_bytes()==original_bytes[p.name] for p in copies)
    for kind in ('opening','saving'):
        frames=[f for f in state['frames'] if f['kind']==kind]
        assert frames and any(0<f['fraction']<1 for f in frames), (kind,frames)
    for samples in state['samples'].values():
        assert samples==sorted(samples) and samples[-1]==1.,samples
    state['backup_files_verified']=len(copies)
    state['all_unrelated_data_preserved']=True
    yield from test_bulk_cancel()
    finish(True)

steps=test()
def run():
    try:
        return next(steps)
    except StopIteration:
        return None
    except Exception as error:
        traceback.print_exc();finish(False,str(error));return None
bpy.app.timers.register(run,first_interval=2)
