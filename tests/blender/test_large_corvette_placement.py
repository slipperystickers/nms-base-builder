"""Pastullio's scene shape, through the sidebar's placement operator and Blender paste."""
from pathlib import Path
import sys
import time

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

# Run with the detailed ship library and an isolated temporary directory (copybuffer).
assert module('hd_library').available()
context = bpy.context
context.scene.bbe_detailed_proxies = True
area = next(area for area in context.screen.areas if area.type == 'VIEW_3D')
region = next(region for region in area.regions if region.type == 'WINDOW')
timings = {}


def add(part_id, sample=None):
    start = time.perf_counter()
    with context.temp_override(area=area, region=region):
        assert bpy.ops.object.nms_asset_browser_object_selected(object_id=part_id) == {'FINISHED'}
    if sample:
        timings[sample] = time.perf_counter() - start
    return context.view_layer.objects.active


seed = add('B_COK_C1')
assert seed.get('ObjectID') == 'B_COK_C1'
batch = [seed]
for index in range(2999):
    obj = seed.copy()
    context.collection.objects.link(obj)
    obj.location = ((index % 50) * 12, (index // 50) * 12, 0)
    if len(batch) < 445:
        batch.append(obj)
context.view_layer.update()
for part_id in ('B_HAB_D', 'B_WNG_Y', 'B_WNG_S', 'B_WNG_T', 'B_WNG_U'):
    batch.append(add(part_id))

image = next(image for image in bpy.data.images if image.filepath and image.users
             and image.source == 'FILE' and not image.packed_file)
orphan_names = {image.copy().name for _ in range(223)}
assert all(bpy.data.images[name].users == 0 for name in orphan_names)
add('B_WNG_U', 'cached_with_orphans_s')
add('B_TRU_H', 'new_asset_with_orphans_s')
assert not orphan_names.intersection(bpy.data.images.keys())

for obj in context.selected_objects:
    obj.select_set(False)
for obj in batch:
    obj.select_set(True)
context.view_layer.objects.active = seed
with context.temp_override(area=area, region=region):
    assert len(context.selected_objects) == 450
    assert bpy.ops.view3d.copybuffer() == {'FINISHED'}
    count = len(context.scene.objects)
    start = time.perf_counter()
    assert bpy.ops.view3d.pastebuffer() == {'FINISHED'}
    context.view_layer.update()
    timings['native_paste_450_s'] = time.perf_counter() - start
    assert len(context.scene.objects) == count + 450
add('B_WNG_U', 'cached_after_paste_s')
add('B_STR_AC_NE', 'new_asset_after_paste_s')
report('large-corvette-placement', dict(parts=len([o for o in context.scene.objects if o.get('ObjectID')]),
       orphans_removed=len(orphan_names), timings=timings))
