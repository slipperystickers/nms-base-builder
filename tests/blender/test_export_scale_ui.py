"""Graphical scale review, exercised without opening or writing a game save."""
import sys
import traceback
from pathlib import Path
from unittest.mock import patch

import bpy
sys.path.insert(0, str(Path(__file__).parent))
from test_support import module, addon, QA

scale = module('export_scale')
ui = module('menu_surface')
review = module('export_scale_ui')
ctx = bpy.context


def find(test):
    panel = next(p for p in ui._sessions.values() if isinstance(p, review.ScaleReview))
    node, geometry = next((n,g) for n,g in panel.leaves if test(n.options))
    x,y,w,h = panel.rect(geometry)
    return node, (int(panel.region.x+x+w/2),int(panel.region.y+y+h/2))


def click(test):
    _, (x,y) = find(test)
    for kind, value in [('MOUSEMOVE','NOTHING'),('LEFTMOUSE','PRESS'),('LEFTMOUSE','RELEASE')]:
        ctx.window.event_simulate(type=kind,value=value,x=x,y=y)
        yield .2


def test():
    ctx.window.event_simulate(type='ESC',value='PRESS')
    ctx.window.event_simulate(type='ESC',value='RELEASE')
    yield .5
    area = next(a for a in ctx.screen.areas if a.type=='VIEW_3D')
    region = next(r for r in area.regions if r.type=='WINDOW')
    module('menu_hint').preferences(ctx).bbe_menu_guide_version = 3
    def add(pid):
        bpy.ops.mesh.primitive_cube_add()
        obj = ctx.object
        obj.name = pid
        obj['ObjectID'] = pid
        return obj
    parent = add('parent')
    del parent['ObjectID']
    parent.scale.y = 2
    bad = add('W_WALL')
    bad.parent = parent
    for pid in scale.cable_connections.KINDS:
        add(pid).scale.z = 10
    ctx.view_layer.update()
    assert [(i.obj,i.values) for i in list(scale.iter_issues(ctx.scene))] == [(bad,(1,2,1))]
    with ctx.temp_override(area=area,region=region):
        assert bpy.ops.bbe.corvette_export('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    yield .65
    assert find(lambda o:o.get('warning'))[0].options['text']=='EXPORT WARNING · 1 part has uneven scale'
    yield from click(lambda o:o.get('issue'))
    panel = next(p for p in ui._sessions.values() if isinstance(p,review.ScaleReview))
    assert panel.width <= 400 and (panel.left+panel.width/2)*panel.scale < region.width*.45
    def send(kind, value, x, y, char=''):
        ctx.window.event_simulate(type=kind,value=value,x=int(region.x+x),y=int(region.y+y),**({'unicode':char} if char else {}))
    x,y = (panel.left+62)*panel.scale, (panel.top-25)*panel.scale
    left = panel.left
    send('LEFTMOUSE','PRESS',x,y)
    yield .15
    send('MOUSEMOVE','NOTHING',x+55,y-12)
    yield .15
    send('LEFTMOUSE','RELEASE',x+55,y-12)
    yield .3
    assert panel.left > left+40 and not panel.panel_drag
    moved = panel.workspace_position
    x,y = region.width*.8, region.height*.45
    send('MOUSEMOVE','NOTHING',x,y)
    yield .2
    view = area.spaces.active.region_3d
    distance = view.view_distance
    send('WHEELUPMOUSE','PRESS',x,y)
    yield .4
    assert view.view_distance != distance and not panel.closed
    rotation = view.view_rotation.copy()
    send('MIDDLEMOUSE','PRESS',x,y)
    yield .15
    send('MOUSEMOVE','NOTHING',x+44,y+26)
    yield .15
    send('MIDDLEMOUSE','RELEASE',x+44,y+26)
    yield .3
    assert view.view_rotation != rotation and not panel.closed
    for key in ('S','X','TWO','RET'):
        send(key,'PRESS',x,y,{'S':'s','X':'x','TWO':'2'}.get(key,''))
        send(key,'RELEASE',x,y)
        yield .15
    yield .7
    assert abs(bad.scale.x-2)<1e-4 and panel.rows[0].values[0] > 1.99, (tuple(bad.scale), panel.rows, ctx.selected_objects, panel.closed, panel.dirty)
    assert moved == panel.workspace_position
    bad.scale.x=1
    ctx.view_layer.update()
    send('LEFTMOUSE','PRESS',x,y)
    send('LEFTMOUSE','RELEASE',x,y)
    yield .6
    assert not panel.closed
    yield from click(lambda o:o.get('issue'))
    assert ctx.view_layer.objects.active == bad
    yield from click(lambda o:o.get('field')==1)
    ctx.window.event_simulate(type='ONE',value='PRESS',unicode='1')
    yield .2
    ctx.window.event_simulate(type='RET',value='PRESS')
    yield .4
    assert bad.scale.y == 1 and list(scale.iter_issues(ctx.scene))
    yield from click(lambda o:o.get('accept'))
    assert not list(scale.iter_issues(ctx.scene)) and bad.scale.y == .5
    node,_ = find(lambda o:o.get('proceed'))
    assert node.options['primary'] and node.options['text']=='EXPORT'
    assert find(lambda o:'banner' in o)[0].options['warning'] is False
    bpy.ops.screen.screenshot(filepath=str(QA/'export-scale-cleared.png'))
    with patch.object(ui,'operation') as dispatch:
        dispatch.return_value.return_value = {'FINISHED'}
        yield from click(lambda o:o.get('proceed'))
        dispatch.assert_called_with('bbe.corvette_export')
        dispatch.return_value.assert_called_once_with('INVOKE_DEFAULT',scale_reviewed=True,optimized=False)
    bad.scale.z=3
    ctx.view_layer.update()
    with ctx.temp_override(area=area,region=region):
        assert bpy.ops.bbe.optimizer_export('INVOKE_DEFAULT',pinned=True)=={'RUNNING_MODAL'}
    yield .4
    assert not find(lambda o:o.get('proceed'))[0].options['primary']
    with patch.object(ui,'operation') as dispatch:
        dispatch.return_value.return_value={'FINISHED'}
        yield from click(lambda o:o.get('proceed'))
        dispatch.return_value.assert_called_once_with('INVOKE_DEFAULT',scale_reviewed=True,pinned=True)
    with ctx.temp_override(area=area,region=region):
        bpy.ops.bbe.corvette_export('INVOKE_DEFAULT')
    yield .4
    with patch.object(ui,'operation') as dispatch:
        yield from click(lambda o:o.get('text')=='Cancel')
        dispatch.assert_not_called()
    assert not any(isinstance(p,review.ScaleReview) for p in ui._sessions.values())
    bpy.data.objects.remove(bad, do_unlink=True)
    ctx.scene.bbe_detailed_proxies=False
    parts = [addon.BUILDER.add_part(pid, build_rigs=False).object for pid in ('W_FLOOR','W_WALL')]
    parts[0].scale.y=4
    ctx.view_layer.update()
    group = scale.Group.group_objects(parts)
    ctx.view_layer.update()
    problems=list(scale.iter_issues(ctx.scene))
    assert len(problems)==1 and problems[0].pid=='W_FLOOR' and problems[0].obj==group
    scale.apply_values(problems[0],(1,1,1),ctx)
    assert not list(scale.iter_issues(ctx.scene))
    for i in range(15):
        add('W_WALL').scale.z = i+2
    ctx.view_layer.update()
    manager = module('save_editor.save_manager').SaveManager
    with patch.object(manager,'has_selected_base',return_value=True), ctx.temp_override(area=area,region=region):
        assert bpy.ops.object.nms_export_base_to_save('INVOKE_DEFAULT')=={'RUNNING_MODAL'}
    yield .6
    panel=next(p for p in ui._sessions.values() if isinstance(p,review.ScaleReview))
    assert len(panel.rows)==15
    assert find(lambda o:o.get('warning'))[0].options['text']=='EXPORT WARNING · 15 parts have uneven scale'
    _,(x,y)=find(lambda o:o.get('issue'))
    ctx.window.event_simulate(type='WHEELDOWNMOUSE',value='PRESS',x=x,y=y)
    yield .3
    assert panel.offsets['parts']>0
    assert sum('field' in n.options for n,_ in panel.leaves)==3
    yield from click(lambda o:o.get('issue'))
    first=panel.selected
    yield from click(lambda o:o.get('field')==0)
    ctx.window.event_simulate(type='NINE',value='PRESS',unicode='9')
    yield .1
    yield from click(lambda o:o.get('issue') and o['issue']!=first)
    assert first.obj.scale.x==1 and panel.draft==[format(v,'.9g') for v in panel.selected.values]
    chosen=panel.selected
    for axis in range(3):
        yield from click(lambda o:o.get('field')==axis)
        ctx.window.event_simulate(type='TWO',value='PRESS',unicode='2')
        yield .1
    assert tuple(chosen.obj.scale)==chosen.values
    yield from click(lambda o:o.get('accept'))
    assert tuple(chosen.obj.scale)==(2,2,2) and len(panel.rows)==14
    yield from click(lambda o:o.get('issue'))
    panel.selected.obj.scale = (.04, .03639586, .1727313)
    ctx.view_layer.update()
    yield .4
    for node, geometry in panel.leaves:
        if 'field' in node.options:
            width = panel.rect(geometry)[2]
            axis = node.options['field']
            value = node.options['text']
            assert value == format(panel.selected.values[axis], '.7g')
            assert panel.draft[axis] == format(panel.selected.values[axis], '.9g')
            shown = ui.trim(value, width-23*panel.scale, 13*panel.scale)
            assert shown.startswith(value[:value.index('.')+5]), shown
    bpy.ops.screen.screenshot(filepath=str(QA/'export-scale-review.png'))
    yield from click(lambda o:o.get('text')=='Cancel')
    print('SCALE REVIEW GUI PASS',flush=True)


steps=test()
def run():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        print('SCALE REVIEW GUI FAIL',flush=True)
    bpy.ops.wm.quit_blender()
bpy.app.timers.register(run,first_interval=2)

