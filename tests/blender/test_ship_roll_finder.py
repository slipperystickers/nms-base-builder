"""Registered manager integration: sorted browsing, cancellation, draft-only apply."""
import bpy
bpy.context.preferences.use_preferences_save=False
import sys,copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
from test_support import module,report
sys.path.insert(0,str(Path(__file__).parents[1]))
from test_ship_link_resilience import fixture
manager=module('save_editor.ship_management');finder=module('save_editor.ship_roll_finder');catalog=module('save_editor.ship_inventory')
root=fixture('wrong_ship');inv=manager.core.ships(root,'Main')[0]['Inventory_TechOnly'];manager.core.unlock(inv,True)
inv['Slots']=[catalog.make_item(catalog.BY_ID['UP_PULSE4'],(0,0),1,'00000')]
manager.SESSION=dict(root=root,original=copy.deepcopy(root),context='Main',index=0,container='Inventory_TechOnly',selected=(0,0),busy=False,dirty=False,error='',repairs=[],link_issues={},slot_issues={})
before=copy.deepcopy(root)
ui=SimpleNamespace(_area=SimpleNamespace(tag_redraw=lambda:None),_region=SimpleNamespace(x=0,y=0),_drag=None)
manager.ACTIVE_UI=ui
labels=[]
def draw(width):
 ctx=SimpleNamespace(area=ui._area,region=SimpleNamespace(type='WINDOW',width=width,height=900),preferences=bpy.context.preferences)
 with patch.object(manager.bpy,'context',ctx),patch.object(manager,'text',side_effect=lambda x,y,value,*a,**k:labels.append(value)),patch.object(manager,'flush_frame'),patch.object(manager.gpu.state,'blend_set'):
  manager.draw_overlay(ui)
def event(type,value='PRESS',x=0,y=0):
 return SimpleNamespace(type=type,value=value,mouse_x=x,mouse_y=y)
def click(op,arg=None):
 box=next(b for b in ui._roll_buttons if b[4]==(op,arg))
 return manager.BBE_OT_ship_management_window.modal(ui,None,event('LEFTMOUSE',x=box[0]+5,y=box[1]+5))
finder.open_search(manager)
search=manager.SESSION['roll_search']
for width in (1100,1660):
 draw(width)
 for b in ui._roll_buttons:assert b[0]>=0 and b[0]+b[2]<=width and b[1]>=0
 assert len([b for b in ui._roll_buttons if b[4][0]=='select'])<30
 assert len(search.order)==100000
turn=next(i for i,c in enumerate(search.columns) if c['id']=='Ship_BoostManeuverability')
click('sort',turn);assert search.priority[0]==turn
assert root==before and not manager.SESSION['dirty']
manager.BBE_OT_ship_management_window.modal(ui,None,event('END'))
assert search.offset==100000-ui._roll_visible
draw(1100)
last=search.order[-1];click('select',last);assert search.selected==last
click('cancel');assert 'roll_search' not in manager.SESSION and root==before
finder.open_search(manager);draw(1100);search=manager.SESSION['roll_search'];chosen=search.selected
with patch.object(manager.ship_files,'commit') as writer:
 click('apply');writer.assert_not_called()
assert 'roll_search' not in manager.SESSION and manager.SESSION['dirty']
after=copy.deepcopy(root)
after['BaseContext']['PlayerStateData']['ShipOwnership'][0]['Inventory_TechOnly']['Slots'][0]['Id']='^UP_PULSE4#00000'
assert after==before
assert manager.at(manager.current_inventory(),(0,0))['Id']==f'^UP_PULSE4#{chosen:05d}'
finder.open_search(manager);draw(1100)
manager.SESSION['index']=1
click('apply');assert 'target technology changed' in manager.SESSION['roll_search'].error
# The existing Edit / Roll entry point opens the ranked list directly.
manager.SESSION['index']=0
manager.SESSION.pop('roll_search',None)
manager.SESSION['busy']=False
op=SimpleNamespace(action='EDIT',manual=False)
assert manager.BBE_OT_ship_item.invoke(op,None,None)=={'FINISHED'}
assert 'roll_search' in manager.SESSION and not manager.SESSION['busy']
manager.SESSION.pop('roll_search')
# Manual entry remains reachable without routing back into the finder.
manual=SimpleNamespace(action='EDIT',manual=True)
ctx=SimpleNamespace(window_manager=SimpleNamespace(invoke_props_dialog=lambda *a,**k:{'RUNNING_MODAL'}))
assert manager.BBE_OT_ship_item.invoke(manual,ctx,None)=={'RUNNING_MODAL'}
assert 'roll_search' not in manager.SESSION and manual.roll
manager.finish_dialog()
# Popup backgrounds and labels must be a later batch than inventory titles.
manager.SESSION['context_menu']=(350,700)
batches=[]
ctx=SimpleNamespace(area=ui._area,region=SimpleNamespace(type='WINDOW',width=1100,height=900),preferences=bpy.context.preferences)
with patch.object(manager.bpy,'context',ctx),patch.object(manager.gpu.state,'blend_set'),patch.object(manager,'flush_frame',side_effect=lambda:batches.append(copy.deepcopy(manager.FRAME))):
 manager.draw_overlay(ui)
assert len(batches)==2
assert any('Pulse Engine' in t[2] for t in batches[0]['text'])
assert any(t[2]=='Edit / Roll' for t in batches[1]['text'])
assert not any('Pulse Engine' in t[2] for t in batches[1]['text'])
assert batches[1]['colour'] and all(c[3]==1 for c in batches[1]['colour'])
assert 'find_roll' not in {b[4][0] for b in ui._buttons+ui._popup_buttons}
manager.SESSION=None
manager.ACTIVE_UI=None
report('ship_roll_finder' ,dict(virtual_rows=True,header_sort=True,scroll_to_last=True,cancel_unchanged=True,only_seed_changed=True,stale_target_rejected=True,no_save_writes=True,chosen_seed=chosen))
