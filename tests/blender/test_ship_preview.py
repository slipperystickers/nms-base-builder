"""Exercise ship previews without importing a build into the scene."""
from copy import deepcopy
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import traceback
from unittest.mock import patch

import bpy

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import QA, module, report
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_ship_link_resilience import fixture

manager = module('save_editor.ship_management')
previews = module('save_editor.ship_preview')
SaveFile = module('save_editor.save_file').SaveFile
SaveManager = module('save_editor.save_manager').SaveManager
window = bpy.context.window


def wait(check, msg):
    start = time.monotonic()
    while not check():
        assert time.monotonic()-start < 12, msg
        yield .06


def test():
    area = next(a for a in window.screen.areas if a.type=='VIEW_3D')
    region = next(r for r in area.regions if r.type=='WINDOW')
    scene_objects = set(bpy.data.objects)
    root = fixture()
    player = manager.core.player(root,'Main')
    fleet = player['ShipOwnership']
    for idx in range(1,12):
        fleet[idx]=deepcopy(fleet[0])
    fleet[1]['Resource']['Filename']='MODELS/UNSUPPORTED.SCENE.MBIN'
    catalogue = previews.hull_catalogue()
    assert {h['kind'] for h in catalogue.values()} >= {'fixed','family'}
    references = list(zip((2,*range(4,12)),catalogue.items()))
    for idx,(resource,reference) in references:
        fleet[idx]['Name'] = reference['label']
        fleet[idx]['Resource']['Filename'] = resource
    base = deepcopy(player['PersistentPlayerBases'][0])
    base.update(UserData=3,Objects=base['Objects'][:1]*(previews.MAX_PARTS+1))
    player['PersistentPlayerBases'].append(base)
    with TemporaryDirectory(dir=QA) as folder:
        path = Path(folder)/'save9.hg'
        save = SaveFile(path)
        save.json_data = root
        save.save()
        original = path.read_bytes()
        with patch.object(SaveManager,'get_current_slot_data',return_value={'saves':[str(path)]}):
            for value in ('PRESS','RELEASE'):
                window.event_simulate(type='ESC',value=value,x=200,y=200)
            yield .35
            with bpy.context.temp_override(area=area,region=region):
                assert bpy.ops.bbe.ship_management('INVOKE_DEFAULT')=={'FINISHED'}
            yield from wait(lambda: manager.ACTIVE_UI and getattr(manager.ACTIVE_UI,'_ship_preview',None),'Missing preview')
            ui = manager.ACTIVE_UI
            preview = ui._ship_preview
            def click(action):
                x,y,w,h,_ = next(b for b in ui._buttons if b[4]==action)
                coords = dict(x=round(region.x+x+w/2),y=round(region.y+y+h/2))
                for value in ('PRESS','RELEASE'):
                    window.event_simulate(type='LEFTMOUSE',value=value,**coords)
            yield from wait(lambda: preview.box and preview.batch,'Corvette proxy did not render')
            cached = preview.batch
            click(('ship_preview',True))
            yield from wait(lambda: preview.expanded and preview.box[2]>300,'Enlarge missed')
            x,y,w,h = preview.box
            x,y = round(region.x+x+w/2),round(region.y+y+h/2)
            for key in ('LEFTMOUSE','RIGHTMOUSE'):
                window.event_simulate(type=key,value='PRESS',x=x,y=y)
                window.event_simulate(type='MOUSEMOVE',value='NOTHING',x=x+26,y=y+13)
                window.event_simulate(type=key,value='RELEASE',x=x+26,y=y+13)
            window.event_simulate(type='WHEELUPMOUSE',value='PRESS',x=x,y=y)
            yield from wait(lambda: preview.camera.revision>=3,'Camera gestures missed')
            assert preview.camera.center.length>0 and preview.camera.zoom>1
            click(('ship_preview',False))
            yield from wait(lambda: not preview.expanded and ui._cells,'Inventory did not return')
            click(('ship',1))
            yield from wait(lambda: preview.key==('Main',1) and not preview.box,'Unknown hull reused another ship')
            click(('ship',3))
            yield from wait(lambda:'Preview limit' in preview.message and not preview.job,'Part cap missed')
            click(('ship',0))
            yield from wait(lambda: preview.box and preview.batch is cached,'Ship cache miss')
            import numpy as np
            for idx,(resource,reference) in references:
                click(('ship',idx))
                yield from wait(lambda: preview.key==('Main',idx) and preview.box,'Missing '+reference['label'])
                assert reference['label'] in preview.message
                assert ('reference' if reference['kind']=='family' else 'fixed hull') in preview.message
                assert len(preview.cache)<=3
                shot = QA/('ship-'+reference['mesh']+'.png')
                with bpy.context.temp_override(area=area,region=region):
                    bpy.ops.screen.screenshot(filepath=str(shot))
                image = bpy.data.images.load(str(shot))
                try:
                    image.colorspace_settings.name='Non-Color'
                    pixels = np.empty(len(image.pixels),'f4')
                    image.pixels.foreach_get(pixels)
                    pixels = pixels.reshape(image.size[1],image.size[0],4)
                    x,y,w,h = map(round,preview.box)
                    x,y = x+region.x,y+region.y
                    crop = pixels[y+2:y+h-2,x+2:x+w-2,:3]
                    visible = np.abs(crop-np.median(crop.reshape(-1,3),axis=0)).max(axis=2)>.12
                    assert visible.sum()>80, reference['label']
                finally:
                    bpy.data.images.remove(image)
            assert set(bpy.data.objects)==scene_objects and not manager.SESSION['dirty']
            click(('close',None))
            yield from wait(lambda: not manager.SESSION,'Close failed')
            assert path.read_bytes()==original
    report('ship_preview',{'part_budget':previews.MAX_PARTS,'triangle_budget':previews.MAX_TRIANGLES,
        'compact_expanded_camera':True,'cache_reuse':True,'save_and_scene_unchanged':True})


steps = test()
def run():
    try:
        return next(steps)
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(9)
bpy.app.timers.register(run,first_interval=1)
