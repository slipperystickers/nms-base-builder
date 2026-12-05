"""Legacy skeleton repair, fresh placements and custom-mesh preservation."""
import sys
import time
from pathlib import Path
import bpy
bpy.context.preferences.use_preferences_save = False
sys.path.insert(0, str(Path(__file__).parent))
from test_support import module, report

b = module('builder_v2')
h = module('hab_windows')
repair = module('hab_proxy_repair')
simple = module('simple_library')
# An already-installed add-on receives load_post before the test script starts.
deadline = time.monotonic() + 5
while not h.undo_guard.history_ready():
    assert time.monotonic() < deadline, 'Habitat preview did not resume after file load'
    time.sleep(.05)
results = []
for pid in repair.LEGACY:
    objects = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=b.BUILDER.get_obj_path(pid))
    imported = [o for o in bpy.data.objects if o not in objects]
    old = next(o.data for o in imported if o.type == 'MESH')
    for obj in imported:
        bpy.data.objects.remove(obj, do_unlink=True)
    old.materials.clear()
    old.materials.append(bpy.data.materials.new('User paint ' + pid))
    digest = repair.geometry_digest(old)
    assert digest == repair.LEGACY[pid][2]
    modified = old.copy()
    modified.vertices[0].co.x += .123
    assert repair.closed_source(modified, pid) == modified
    fixed = repair.closed_source(old, pid)
    spec = h.table()[pid]['simple']
    assert (len(fixed.vertices), len(fixed.polygons)) == (spec['vertices'], spec['polygons'])
    assert fixed.materials[0] == old.materials[0]
    assert repair.geometry_digest(old) == digest
    assert repair.closed_source(old, pid) == fixed
    obj = bpy.data.objects.new(pid, old)
    bpy.context.scene.collection.objects.link(obj)
    obj['ObjectID'] = pid
    obj['UserData'] = 0
    obj.location = (12, 34, 56)
    bpy.context.view_layer.update()
    before = obj.matrix_world.copy()
    h.refresh(bpy.context.scene, force=True)
    assert obj.data == fixed and obj.matrix_world == before
    assert not obj.data.get(h.OPEN)
    fresh = b.new_proxy_object(pid, 0)
    assert len(fresh.data.polygons) == spec['polygons']
    assert fresh.data.get(b.MESH_REVISION_TAG) == simple.HAB_REVISIONS[pid]
    # Every wall/deck range used by connection previews is present in the full mesh.
    assert all(last < len(fixed.polygons) for slot in spec['slots'].values()
               for first, last in slot['faces'])
    results.append(dict(id=pid, old_faces=len(old.polygons), closed_faces=len(fixed.polygons)))
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.objects.remove(fresh, do_unlink=True)
report('closed_hab_proxies', dict(cases=results, custom_geometry_preserved=True,
                                paint_preserved=True, old_mesh_unmodified=True))
