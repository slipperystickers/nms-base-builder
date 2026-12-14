"""Exercise sculpt draft lifetimes, surface picking and blank archive ownership."""
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, report

ctx = bpy.context
blanks = module('shape_blanks')
surface = module('shape_surface')
shapes = module('shapes')
ctx.scene.nms_main.new_file()

# Two copies can share archived source IDs. Only the last unmerge should
# release those objects, and independent object or mesh references must win.
sources = [blanks.create(ctx, kind) for kind in ('SPHERE', 'CYLINDER', 'BOX')]
names = [(obj.name, obj.data.name) for obj in sources]
other = blanks.create(ctx, 'DOME')
other['kept'] = sources[2]
shared_mesh = sources[1].copy()
ctx.collection.objects.link(shared_mesh)
merged = blanks.create(ctx, 'SPHERE')
merged[blanks.BLANK] = 'MERGED'
blanks._archive(merged, sources)
copy = merged.copy()
ctx.collection.objects.link(copy)
ctx.view_layer.update()
blanks._focus(ctx, [merged])
first = blanks.unmerge(ctx)
assert len(first) == 3
assert {entry['source'] for entry in copy[blanks.SOURCES].values()} == set(sources)
blanks._focus(ctx, [copy])
second = blanks.unmerge(ctx)
assert len(second) == 3
assert all(a.data != b.data for a, b in zip(first, second))
assert names[0][0] not in bpy.data.objects and names[0][1] not in bpy.data.meshes
assert names[1][0] not in bpy.data.objects and shared_mesh.data.name == names[1][1]
assert other['kept'] == sources[2] and other['kept'].data.name == names[2][1]
print('PASS release only unreferenced archived inputs')

# Shared mesh instances must not inherit the bounds of another part's helper.
grid = module('shape_grid')
panel = blanks.create(ctx, 'BOX', 3., 2., 1.)
plain = panel.copy()
helper = panel.copy()
ctx.collection.objects.link(plain)
ctx.collection.objects.link(helper)
helper.parent = panel
helper.location.x = 5.
ctx.view_layer.update()
centers, _, sizes, _ = grid.measure([panel, plain], [Matrix.Identity(4)]*2, ['+Z']*2)
np.testing.assert_allclose(sizes, [[8., 2.], [3., 2.]], atol=1.e-5)
assert centers[0, 0] > 2 and abs(centers[1, 0]) < 1.e-5

ctx.scene.nms_main.new_file()
ctx.scene.bbe_shape.shell = 'SPHERE'
root = shapes.build(ctx, new=True)
piece = shapes.shape_parts(root)[0]
helper = bpy.data.objects.new('Nested helper', None)
ctx.collection.objects.link(helper)
helper.parent = piece
helper[shapes.HELPER] = True
helper.hide_render = True
unrelated = helper.copy()
ctx.collection.objects.link(unrelated)
unrelated.parent = root
ctx.view_layer.update()
objects, meshes = set(bpy.data.objects), set(bpy.data.meshes)

# Initializing a legacy sculpt can fail after its scratch object was linked.
with patch.object(surface, 'exclude_faces', side_effect=ValueError('invalid exclusion')):
    try:
        surface.begin(ctx, root)
    except ValueError as error:
        assert str(error) == 'invalid exclusion'
    else:
        raise AssertionError('Expected failed initialization')
assert not root.get(surface.DRAFT)
assert set(bpy.data.objects) == objects and set(bpy.data.meshes) == meshes

surface.begin(ctx, root)
control = surface.control(root)
ctx.view_layer.update()
assert helper.hide_get() and not unrelated.hide_get()
assert 'backup' not in control and set(bpy.data.meshes) - meshes == {control.data}
origin, direction = root.matrix_world @ Vector((.03, -40, .1)), Vector((0, 1, 0))
seed, hit, normal = surface.pick(root, origin, direction)
assert normal.dot(direction) < -.9 and surface.pick(root, origin, -direction) is None
stroke = surface.Patch(root)
before = stroke.output.copy()
stroke.brush('EXPAND', seed, np.asarray(root.matrix_world.inverted() @ hit), .9, .25)
result = stroke.output.copy()
assert not np.allclose(result, before)
# A second pick must see the modified surface, even before a viewport redraw.
assert surface.pick(root, origin, direction)[1].y < hit.y
# Local strain checks must agree with the full surface for a steep drag.
proposed = result.copy()
proposed[seed] += (0, 3, 0)
np.testing.assert_allclose(stroke.safe_step(result, proposed, [seed]), stroke.safe_step(result, proposed))
stroke.cancel()
np.testing.assert_allclose(surface.pick(root, origin, direction)[1], hit, atol=1.e-5)
surface.cancel(root)
assert not helper.hide_get() and helper.hide_render and not unrelated.hide_get()
assert set(bpy.data.objects) == objects and set(bpy.data.meshes) == meshes
report('shape_resources', dict(shared_archive=True, draft_rollback=True, hover_refresh=True, cancel=True))