"""Interactive HD placement must avoid whole-file repair and preserve live shader links."""
from pathlib import Path
import sys
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module

materials = module('utils.materials_v2')
hd_library = module('hd_library')

mesh = bpy.data.meshes.new('incoming')
mat = bpy.data.materials.new('incoming')
mesh.materials.append(mat)
mat.use_nodes = True
nodes = mat.node_tree.nodes
group = bpy.data.node_groups.new('NMS_Colourise', 'ShaderNodeTree')
group.interface.new_socket(name='Strength', in_out='INPUT', socket_type='NodeSocketFloat')
group.interface.new_socket(name='Amount', in_out='OUTPUT', socket_type='NodeSocketFloat')
group.nodes.new('NodeGroupOutput')
dup = group.copy()
node = nodes.new('ShaderNodeGroup')
node.node_tree = dup
node.inputs['Strength'].default_value = .375
mat.node_tree.links.new(node.outputs['Amount'], nodes.get('Principled BSDF').inputs['Roughness'])
unrelated = group.copy()
unrelated.name = 'NMS_Colourise Custom'
different = group.copy()
different.interface.new_socket(name='Extra', in_out='OUTPUT', socket_type='NodeSocketFloat')
edited = group.copy()
edited.nodes.new('ShaderNodeMath').operation = 'MULTIPLY'
protected = group.copy()
protected.use_fake_user = True

# Use real file-backed image IDs, including zero-user copies sorting before the live one.
texture = bpy.data.images.new('source', 2, 2)
filename = str(QA/'tmp'/'placement-dedupe.png')
texture.filepath_raw = filename
texture.save()
bpy.data.images.remove(texture)
image = bpy.data.images.load(filename, check_existing=False)
image.name = 'Z-live'
for _ in range(2):
    nodes.new('ShaderNodeTexImage').image = image
image_copy = image.copy()
nested = bpy.data.node_groups.new('nested shader', 'ShaderNodeTree')
nested_tex = nested.nodes.new('ShaderNodeTexImage')
nested_tex.image = image_copy
orphan = image.copy()
orphan.name = 'A-orphan'
other_settings = image.copy()
other_settings.colorspace_settings.name = 'Non-Color'
keep = image.copy()
keep.use_fake_user = True

# An unrelated material family may have been pasted before this placement.
# Comparing every shader in that family is expensive and unrelated to this mesh.
for name in ('other A','other B'):
    other = bpy.data.materials.new(name)
    other.use_nodes = True
    other['nms_material_path'] = 'UNRELATED'
materials.note_appended_data(mesh)
with patch.object(hd_library,'relink_texture_images',side_effect=AssertionError('redundant relink')), \
     patch.object(materials,'_repoint_nodes',side_effect=AssertionError('global node walk')), \
     patch.object(materials,'_native_material_signature',side_effect=AssertionError('unrelated material family')):
    removed = materials.dedupe_appended_data(only_if_pending=True, placed_mesh=mesh)
    assert removed == (2, 1), removed
    assert materials.dedupe_appended_data(only_if_pending=True,placed_mesh=mesh) == (0,0)
assert node.node_tree == group and node.outputs['Amount'].links[0].is_valid
assert node.inputs['Strength'].default_value == .375
assert nested_tex.image == image
assert keep.users == 1 and other_settings.users == 0
assert unrelated.name in bpy.data.node_groups and different.name in bpy.data.node_groups
assert edited.name in bpy.data.node_groups and protected.name in bpy.data.node_groups

# Even a full cleanup of an old scene must not read shader trees just to
# drop zero-user image IDs. A solo file-backed orphan stays in the file.
copies = [image.copy() for _ in range(223)]
with patch.object(materials, '_trees_using', side_effect=AssertionError('orphan ownership walk')):
    assert materials.dedupe_appended_data() == (len(copies), 0)
assert other_settings.name in bpy.data.images

# More than one outstanding append cannot be scoped to the last mesh.
materials.note_appended_data(mesh)
other_mesh = bpy.data.meshes.new('second append')
materials.note_appended_data(other_mesh)
with patch.object(hd_library,'relink_texture_images') as relink:
    materials.dedupe_appended_data(only_if_pending=True,placed_mesh=other_mesh)
    relink.assert_called_once_with()
print('PASS scoped placement, preserved group sockets, nested image users and authored data', flush=True)

