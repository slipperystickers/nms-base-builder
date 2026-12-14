"""Chair placement must not trigger a viewport shader change, even with HD assets."""
from pathlib import Path
import sys
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

chair_preview = module('chair_reference')
characters = module('character_references')
ctx = bpy.context
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
modes = ('SOLID', 'WIREFRAME', 'MATERIAL', 'RENDERED')
has_pack = characters.character_pack_available()

with ctx.temp_override(area=area, region=region):
    ctx.scene.bbe_detailed_proxies = False
    chair = module('builder').Builder().add_part('S_CHAIR0', build_rigs=False).object
    chair.scale = (.07,) * 3
    ctx.view_layer.update()
    shading = ctx.space_data.shading
    for detailed in (False, True):
        ctx.scene.bbe_detailed_proxies = detailed
        for mode in modes:
            shading.type = mode
            shading.color_type = 'OBJECT'
            chair.select_set(True)
            ctx.view_layer.objects.active = chair
            assert bpy.ops.bbe.chair_character_preview(action='SHOW', race='GEK_DEFAULT') == {'FINISHED'}
            assert (shading.type, shading.color_type) == (mode, 'OBJECT')
            model = chair_preview.reference(ctx.scene, chair)
            assert model.visible_get() and len(model.data.polygons)
            assert model[chair_preview.DETAIL] == (detailed and has_pack)

            identifier = characters.asset_id('GEK_DEFAULT', 'CHAIR')
            assert bpy.ops.object.nms_asset_browser_object_selected(object_id=identifier) == {'FINISHED'}
            assert (shading.type, shading.color_type) == (mode, 'OBJECT')
            assert ctx.active_object.get(characters.TAG) and ctx.active_object.data == model.data

report('chair_reference_shading', dict(modes=modes, pack=has_pack, picker=True, browser=True))