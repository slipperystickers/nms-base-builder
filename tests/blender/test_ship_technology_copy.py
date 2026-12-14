"""Real registered operators, isolated synthetic draft; no game save I/O."""
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import bpy

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module, report
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
spec=importlib.util.spec_from_file_location('technology_fixture_tests',Path(__file__).resolve().parents[1]/'test_ship_technology_copy.py')
fixtures=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixtures)
manager=module('save_editor.ship_management');core=module('save_editor.ship_core')
root=fixtures.technology_fixture()
before=copy.deepcopy(root)
manager.SESSION=dict(root=root,original=copy.deepcopy(root),context='Main',index=0,
                     container='Inventory_TechOnly',selected=(0,0),busy=False,dirty=False,
                     error='',repairs=[])
manager.refresh_status(manager.SESSION)
assert bpy.ops.bbe.ship_copy_technology()=={'FINISHED'}
assert not manager.SESSION['dirty'] and root==before
manager.SESSION['index']=1
failures=[]
review=SimpleNamespace(fail=lambda exc: failures.append(str(exc)) or {'CANCELLED'})
context=SimpleNamespace(window_manager=SimpleNamespace(invoke_props_dialog=lambda *a,**k:{'RUNNING_MODAL'}))
assert manager.BBE_OT_ship_paste_technology.invoke(review,context,None)=={'RUNNING_MODAL'}
assert root==before and manager.SESSION['busy']
manager.BBE_OT_ship_paste_technology.cancel(review,context)
assert not manager.SESSION['busy'] and root==before
assert manager.BBE_OT_ship_paste_technology.invoke(review,context,None)=={'RUNNING_MODAL'}
manager.SESSION['index']=0
assert manager.BBE_OT_ship_paste_technology.execute(review,context)=={'CANCELLED'}
assert root==before
manager.SESSION['index']=1
assert manager.BBE_OT_ship_paste_technology.invoke(review,context,None)=={'RUNNING_MODAL'}
with patch.object(manager.ship_files,'commit') as writer:
    assert manager.BBE_OT_ship_paste_technology.execute(review,context)=={'FINISHED'}
    writer.assert_not_called()
assert manager.SESSION['dirty'] and not manager.SESSION['busy']
source=core.inventory(root,'Main',0,'Inventory_TechOnly')
target=core.inventory(root,'Main',1,'Inventory_TechOnly')
for field in core.TECHNOLOGY_LAYOUT_FIELDS:assert target[field]==source[field]
assert target['Class']['InventoryClass']=='C'
assert core.ships(root,'Main')[0]==core.ships(before,'Main')[0]
core.validate_draft(before,root)

# Draw the actual overlay into a recording frame to check clickable geometry
# at normal and narrower window sizes, before/after copying and in Cargo.
labels=[]
manager.SESSION['link_issues']={};manager.SESSION['slot_issues']={}
ui=SimpleNamespace(_area=bpy.context.area)
for width in (1660,1100):
    ctx=SimpleNamespace(area=ui._area,region=SimpleNamespace(type='WINDOW',width=width,height=910),preferences=bpy.context.preferences)
    with patch.object(manager.bpy,'context',ctx),patch.object(manager,'rect'), \
         patch.object(manager,'text',side_effect=lambda x,y,value,*a,**k:labels.append(value)), \
         patch.object(manager,'icon_overlay'),patch.object(manager,'flush_frame'), \
         patch.object(manager.gpu.state,'blend_set'):
        manager.draw_overlay(ui)
        actions={box[4][0]:box for box in ui._buttons}
        assert 'copy_technology' in actions and 'paste_technology' in actions
        for name in ('copy_technology','paste_technology'):
            box=actions[name];assert box[0]+box[2]<=width
        clipboard=manager.SESSION.pop('technology_clipboard')
        manager.draw_overlay(ui)
        assert 'paste_technology' not in {b[4][0] for b in ui._buttons}
        manager.SESSION['technology_clipboard']=clipboard
        manager.SESSION['container']='Inventory'
        manager.draw_overlay(ui)
        assert not {'copy_technology','paste_technology'} & {b[4][0] for b in ui._buttons}
        manager.SESSION['container']='Inventory_TechOnly'
assert 'Copy all technology' in labels and 'Paste all technology' in labels
manager.SESSION=None
report('ship_technology_copy',dict(exact_layout=True,cancel_unchanged=True,stale_target_rejected=True,
       no_save_writes=True,toolbar_clickable=True,widths=[1660,1100],failures_expected=failures))
