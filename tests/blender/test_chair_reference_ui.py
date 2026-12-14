"""Click the seat-local character picker in an isolated graphical Blender."""
import sys
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from test_support import module, QA

chair_reference = module('chair_reference')
module('menu_hint').preferences(bpy.context).bbe_menu_guide_version = 3
picker = chair_reference.BBE_GGT_chair_character
draw = picker.draw_prepare
state = {}


def capture(self, context):
    draw(self, context)
    if self.card.hide:
        state['centres'] = {}
        return
    positions = {}
    for button in self.buttons:
        if not button.hide:
            x, y = button.matrix_basis.translation[:2]
            positions[button.text] = (int(context.region.x + x + button.width / 2),
                                      int(context.region.y + y + button.height / 2))
    state['centres'] = positions


def click(label, shift=False):
    x, y = state['centres'][label]
    for kind, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        bpy.context.window.event_simulate(type=kind, value=value, x=x, y=y, shift=shift)
        yield .35


def test():
    bpy.context.window.event_simulate(type='ESC', value='PRESS')
    bpy.context.window.event_simulate(type='ESC', value='RELEASE')
    yield .5
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.context.scene.bbe_detailed_proxies = False
    chair = module('builder').Builder().add_part('S_CHAIR0', build_rigs=False).object
    chair.select_set(True)
    bpy.context.view_layer.objects.active = chair
    area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
    space = area.spaces.active
    space.shading.type = 'SOLID'
    space.show_region_ui = False
    space.show_gizmo = space.show_gizmo_context = True
    space.region_3d.view_rotation = Vector((0, -1, .1)).to_track_quat('Z', 'Y')
    space.region_3d.view_distance = 8
    space.region_3d.view_location = (0, 0, .5)
    area.tag_redraw()
    yield 1.5
    choices = {label for _, label in module('character_references').RACES}
    assert set(state['centres']) == {'Choose character'}, state['centres']
    yield from click('Choose character')
    assert set(state['centres']) == choices | {'Close'}, state['centres']
    original = state['centres']['Gek']
    chair.location.x += 1.5
    bpy.context.view_layer.update()
    area.tag_redraw()
    yield .75
    assert state['centres']['Gek'] == original, state['centres']
    yield from click('Gek')
    model = chair_reference.reference(bpy.context.scene, chair)
    assert model and model['bbe_chair_race'] == 'GEK_DEFAULT'
    assert space.shading.type == 'SOLID'
    assert set(state['centres']) == {'Hide reference'}
    yield from click('Hide reference', shift=True)
    yield from click('Armoured Anomaly')
    assert chair_reference.reference(bpy.context.scene, chair) == model
    assert model['bbe_chair_race'] == 'ASTRO_ARMOURED'
    bpy.ops.screen.screenshot(filepath=str(QA / 'chair-reference-picker.png'))
    yield from click('Hide reference')
    assert model.hide_get()
    yield from click('Show reference')
    assert not model.hide_get() and model['bbe_chair_race'] == 'ASTRO_ARMOURED'
    if module('hd_library').characters_root():
        bpy.context.scene.bbe_detailed_proxies = True
        chair.scale = (.07,) * 3
        bpy.context.view_layer.update()
        area.tag_redraw()
        yield .75  # Wait for the picker to move with the shrunken chair.
        assert space.shading.type == 'SOLID'
        yield from click('Hide reference', shift=True)
        yield from click('Gek')
        assert model['bbe_chair_detailed'] and space.shading.type == 'SOLID'
        assert model.visible_get() and len(model.data.polygons) > 0
        assert max(abs(x - 1) for x in model.matrix_world.to_scale()) < 1.e-5
        space.region_3d.view_location = model.matrix_world @ (sum((Vector(c) for c in model.bound_box), Vector()) / 8)
        space.region_3d.view_rotation = Vector((2, -4, 1)).to_track_quat('Z', 'Y')
        space.region_3d.view_distance = 3.5
        yield 1
        assert space.shading.type == 'SOLID'
        bpy.ops.screen.screenshot(filepath=str(QA / 'chair-reference-picker-hd-solid.png'))
        print('CHAIR_PICKER_HD_SOLID_PASS', flush=True)
    yield from click('Hide reference', shift=True)
    yield from click('Remove')
    assert chair_reference.reference(bpy.context.scene, chair) is None
    assert space.shading.type == 'SOLID'
    assert set(state['centres']) == {'Choose character'}


def run():
    try:
        return next(steps)
    except StopIteration:
        print('CHAIR_PICKER_UI_PASS', flush=True)
    except Exception:
        traceback.print_exc()
        print('CHAIR_PICKER_UI_FAIL', flush=True)
    bpy.ops.wm.quit_blender()


picker.draw_prepare = capture
steps = test()
bpy.app.timers.register(run, first_interval=2)
