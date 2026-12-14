"""Exercise native Move/Rotate/Scale axis drags on a selected BBE curve row."""
import os
import json
from unittest.mock import patch
import numpy as np
import sys
import traceback
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, addon, module


def exercise():
    ctx = bpy.context
    win = ctx.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    overlay = area.spaces.active.overlay
    mx, my = region.x + region.width//2, region.y + region.height//2

    def capture(label):
        path = QA / (label + '.png')
        bpy.ops.screen.screenshot(filepath=str(path))
        image = bpy.data.images.load(str(path), check_existing=False)
        try:
            image.colorspace_settings.name = 'Non-Color'
            pixels = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(pixels)
            return pixels.reshape(image.size[1], image.size[0], 4)[
                region.y+80:my, region.x+95:region.x+region.width-90, :3].copy()
        finally:
            bpy.data.images.remove(image)

    def key(code):
        for value in ('PRESS', 'RELEASE'):
            win.event_simulate(type=code, value=value, x=mx, y=my)

    ctx.preferences.view.show_splash = False
    prefs = ctx.preferences.addons[addon.__name__].preferences
    prefs.bbe_menu_guide_seen = True
    prefs.bbe_menu_guide_version = 99
    for code in ('ESC','LEFTMOUSE','LEFTMOUSE','ESC'):
        key(code)
        yield .2
    studio = module('curve_studio')
    ctx.scene.nms_main.new_file()
    with ctx.temp_override(area=area, region=region):
        seed = module('builder_v2').add_part('W_FLOOR', high_res=False).object
        guide = module('curve_tools').new_curve(ctx, 'ARC')
        studio.choose(ctx, [guide,seed])
        ctx.scene.nms_build_tool.duplicate_along_curve(10)
        bpy.data.objects.remove(seed,do_unlink=True)
        studio.select_children(ctx,guide)
    assert studio.transform_settings(ctx.scene) == ('LOCAL', 'INDIVIDUAL_ORIGINS')
    for code, ending, overlays_on in [('G','ESC',True),('R','RET',True),('S','ESC',False)]:
        if code == 'R':
            with ctx.temp_override(area=area, region=region):
                bpy.ops.view3d.view_axis(type='FRONT')
        overlay.show_overlays = overlays_on
        area.tag_redraw()
        yield .4
        if overlays_on:
            capture('native-grid-' + code)
        key(code)
        yield .2
        key('Y')
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=mx+45,y=my+30)
        yield .3
        ops = [op for op in win.modal_operators if op and op.bl_idname.startswith('TRANSFORM_OT_')]
        assert ops, code
        assert not overlay.show_overlays and area.spaces.active.show_gizmo, code
        if overlays_on:
            with_grid = capture('curve-grid-' + code)
            overlay.show_floor = False
            overlay.show_ortho_grid = False
            area.tag_redraw()
            yield .3
            without_grid = capture('curve-no-grid-' + code)
            count = np.any(np.abs(with_grid - without_grid) > 2/255, axis=2).sum()
            assert count > 300, (code, count)
            overlay.show_floor = overlay.show_ortho_grid = True
        key(ending)
        yield .3
        assert overlay.show_overlays == overlays_on, (code, ending)
    studio.end_transform_session(ctx.scene)
    ctx.scene.nms_main.new_file()
    folder = QA / 'grid-prefabs'
    folder.mkdir(exist_ok=True)
    (folder / 'Grid Pair.nmsprefab').write_text(json.dumps({'BaseVersion': 5, 'Prefab': [
        dict(ObjectID='^W_FLOOR', Position=[x,0,0], Up=[0,1,0], At=[0,0,1],
             UserData=0, Timestamp=1) for x in (0,4)]}))
    with patch.object(module('preset').Preset, 'PRESET_PATH', str(folder)), ctx.temp_override(area=area, region=region):
        assert bpy.ops.object.nms_asset_browser_object_selected(object_id='Grid Pair', is_preset=True) == {'FINISHED'}
        assert ctx.active_object.get('PresetID') == 'Grid Pair' and len(ctx.active_object.children) == 2
    prefab = ctx.active_object
    overlay.show_overlays = True
    for item in ('prefab', 'part'):
        if item == 'part':
            with ctx.temp_override(area=area, region=region):
                bpy.ops.object.select_all(action='DESELECT')
                part = module('builder_v2').add_part('W_FLOOR', high_res=False)
                part.select()
                assert ctx.active_object.get('ObjectID')
        else:
            assert ctx.active_object == prefab
        for code, ending in [('G','RET'), ('R','ESC')]:
            key(code)
            yield .2
            win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=mx+40, y=my+25)
            yield .3
            assert any(op.bl_idname.startswith('TRANSFORM_OT_') for op in win.modal_operators)
            assert overlay.show_overlays and overlay.show_ortho_grid, (item, code)
            key(ending)
            yield .3
            assert overlay.show_overlays
    print('PASS prefab move/rotate with native grid',flush=True)
    # Check actual outline pixels, not just the overlay switch. Both spheres
    # stay entirely inside an opaque cube during the move.
    ctx.scene.nms_main.new_file()
    space = area.spaces.active
    with ctx.temp_override(area=area, region=region):
        bpy.ops.mesh.primitive_cube_add(size=6, location=(0, 0, 0))
        bpy.ops.mesh.primitive_uv_sphere_add(radius=.7, location=(0, 0, 0))
        item = ctx.active_object
        item['ObjectID'] = 'SPHERESHAPE'
        from mathutils import Vector
        space.shading.type = 'SOLID'
        space.shading.show_xray = False
        view = space.region_3d
        view.view_location = (0, 0, 0)
        view.view_rotation = Vector((0,-1,0)).to_track_quat('Z','Y')
        view.view_perspective = 'ORTHO'
        view.view_distance = 8
        ctx.scene.transform_orientation_slots[0].type = 'LOCAL'
        ctx.scene.tool_settings.transform_pivot_point = 'INDIVIDUAL_ORIGINS'
        overlay.show_outline_selected = True
        area.tag_redraw()
    yield .5
    for count in (1, 2):
        if count == 2:
            copy = item.copy()
            ctx.collection.objects.link(copy)
            copy.location.x = -1.6
            copy.select_set(True)
            ctx.view_layer.update()
            yield .3
        key('G')
        yield .3
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=mx+55, y=my-65)
        yield .4
        assert any(op and op.bl_idname == 'TRANSFORM_OT_translate' for op in win.modal_operators)
        assert overlay.show_overlays == (count == 1)
        visible = capture(f'inside-{count}')
        overlay.show_outline_selected = False
        area.tag_redraw()
        yield .4
        hidden = capture(f'inside-no-outline-{count}')
        changed = np.any(np.abs(visible-hidden) > 4/255, axis=2)
        # The capture starts at region x+95 and ends at the vertical midpoint.
        mid = region.width//2 - 95
        assert changed[-145:,mid:mid+145].sum() > 100
        if count == 2:
            assert changed[-145:,mid-155:mid].sum() > 100
        key('ESC')
        yield .4
        assert overlay.show_overlays and not overlay.show_outline_selected
        assert not module('transform_outline')._views
        overlay.show_outline_selected = True
    print('PASS occluded single and multi-selection outlines while moving', flush=True)
    print('PASS Move, Rotate and Scale with local Y, gizmos enabled, confirm/cancel and existing overlay state',flush=True)
    bpy.ops.wm.quit_blender()


steps = exercise()
def advance():
    try:
        return next(steps,None)
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)

bpy.app.timers.register(advance,first_interval=1.5)
