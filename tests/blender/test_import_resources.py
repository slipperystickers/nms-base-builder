"""Repeated imports should share painted proxies and release only unused copies."""
from pathlib import Path
import sys
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import addon, module, report

models = module("builder_v2")
scene = bpy.context.scene
scene.nms_main.new_file()
scene.bbe_detailed_proxies = False
rows = [dict(ObjectID="^BUILDFLATPANEL", UserData=i % 3, Timestamp=1700000000+i,
             Position=[i * 3., 0., 0.], Up=[0., 1., 0.], At=[0., 0., 1.]) for i in range(60)]
rows[0]["Message"] = "First placement only"
other = bpy.data.scenes.new("Other build")
unrelated = bpy.data.meshes.new("Unrelated project mesh")
unrelated_name = unrelated.name


def tagged():
    return [m for m in bpy.data.meshes if models.IMPORT_MESH_TAG in m]


for i in range(3):
    models.deserialise_from_data(dict(Objects=rows, BaseVersion=8))
    bpy.context.view_layer.update()
    parts = addon.BUILDER.get_all_parts()
    assert len(parts) == 60 and len(tagged()) == 3
    assert parts[0].get("Message") == rows[0]["Message"]
    assert all(not obj.get("Message") for obj in parts[1:])
    for j, obj in enumerate(parts):
        first = parts[j % 3]
        assert obj.data == first.data and tuple(obj.color) == tuple(first.color)
        assert obj.get("SnapID") == "BUILDFLATPANEL"
    records = scene.nms_main.serialise(objects_only=True, for_save=True)
    assert len(records) == len(rows)
    for record, row in zip(records, rows):
        for field in ("ObjectID", "UserData", "Timestamp"):
            assert record[field] == row[field], (field, record, row)
        assert max(abs(x-y) for x, y in zip(record["Position"], row["Position"])) < 1e-4
    if i == 2:
        shared = parts[0]
        other.collection.objects.link(shared)
    scene.nms_main.new_file()
    assert not scene.objects
    assert bpy.data.meshes.get(unrelated_name) == unrelated
    assert len(tagged()) == (1 if i == 2 else 0)
assert shared.name in other.objects and shared.data == tagged()[0]
assert models.load_proxy_mesh("BUILDFLATPANEL") not in tagged()
fallback = [dict(row, ObjectID="^BBE_UNKNOWN_TEST") for row in rows[:6]]
with patch.object(models, "improt_fbx_from_disk", wraps=models.improt_fbx_from_disk) as disk:
    models.deserialise_from_data(dict(Objects=fallback, BaseVersion=8))
    assert disk.call_count == 1
    assert len(tagged()) == 4
scene.nms_main.new_file()
assert tagged() == [shared.data]
report("import_resources", dict(cycles=3, shared=True, fallback_loads=1))