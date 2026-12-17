"""Per-object opacity on shared NMS materials, blanks and image references."""
from pathlib import Path
import sys
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, QA

opacity = module('viewport_opacity')
cut = module('viewport_cutaway')
materials = module('cutaway_materials')
blanks = module('shape_blanks')
ctx = bpy.context
ctx.scene.nms_main.new_file()
blank = blanks.create(ctx, 'OBLATE')
blank.name = 'Test blank'
ref = bpy.data.objects.new('Test reference', None)
ctx.collection.objects.link(ref)
ref.empty_display_type = 'IMAGE'
ref.data = bpy.data.images.new('Test image', 48, 48)
ref.color[3] = .68
ref.use_empty_image_alpha = False
panel = addon.BUILDER.add_part('CUBEFLOOR', build_rigs=False).object
panel.name = 'Test hull'
other = panel.copy()
ctx.collection.objects.link(other)
other.location.x += 3
other.name = 'Unchanged hull'
ctx.view_layer.update()
before = addon.BUILDER.serialise(for_save=True)['Objects']
original = tuple(other.color)
assert panel.data == other.data
slot_count = len(blank.material_slots)
assert slot_count == 0
blank.bbe_view_opacity = 21
ref.bbe_view_opacity = 32
panel.bbe_view_opacity = 0
cut.synchronize()
assert ref.use_empty_image_alpha and abs(ref.color[3]-.32) < 1e-5
assert abs(blank.color[3]-.21) < 1e-5 and panel.color[3] == 0
assert tuple(other.color) == original and other.bbe_view_opacity == 100
assert set(opacity.changed(ctx.scene)) == {blank, ref, panel}
assert set(opacity.surfaces(ctx.scene)) == {blank, panel}
assert before == addon.BUILDER.serialise(for_save=True)['Objects']
# Exercise the same transient shader as Material Preview even in background.
materials.dirty()
materials.prepare([], [panel, blank])
assert materials._group and len(blank.material_slots) == 1
assert panel.material_slots[0].material == other.material_slots[0].material
assert any(getattr(n, 'attribute_name', '') == opacity.FADE for n in materials._group.nodes)
path = str(QA/'tmp'/'opacity.blend')
bpy.ops.wm.save_as_mainfile(filepath=path)
bpy.ops.wm.open_mainfile(filepath=path)
cut.synchronize()
blank, panel, other, ref = [ctx.scene.objects[n] for n in
                             ('Test blank', 'Test hull', 'Unchanged hull', 'Test reference')]
assert len(blank.material_slots) == slot_count
assert [o.bbe_view_opacity for o in (blank,panel,other,ref)] == [21,0,100,32]
assert set(opacity.surfaces(ctx.scene)) == {blank,panel}
assert not any(g.get(materials.TAG) for g in bpy.data.node_groups)
assert before == addon.BUILDER.serialise(for_save=True)['Objects']
assert bpy.ops.bbe.opacity_action(action='SELECT',name_key=panel.name) == {'FINISHED'}
assert ctx.active_object == panel and ctx.selected_objects == [panel]
assert bpy.ops.bbe.opacity_action(action='RESET',name_key=panel.name) == {'FINISHED'}
assert not opacity.FADE in panel and tuple(panel.color) == original
panel.bbe_view_opacity = 55
opacity.paint_color(panel, (.1,.4,.8,.7))
assert abs(panel.color[3]-.385)<1e-5
other.select_set(True)
bpy.ops.bbe.opacity_action(action='MATCH')
assert other.bbe_view_opacity == 55
bpy.ops.bbe.opacity_action(action='SELECTION')
assert other.bbe_view_opacity == 100 and abs(panel.color[3]-.7)<1e-5
assert len(opacity.changed(ctx.scene)) == 2
bpy.ops.bbe.opacity_action(action='ALL')
cut.synchronize()
assert not opacity.changed(ctx.scene) and not opacity.surfaces(ctx.scene)
assert not ref.use_empty_image_alpha and abs(ref.color[3]-.68) < 1e-5
assert abs(blank.color[3]-1.) < 1e-5
assert before == addon.BUILDER.serialise(for_save=True)['Objects']
print('PASS: opacity, shared data, references, blanks, draft-free save/reload, selection, reset, export',flush=True)