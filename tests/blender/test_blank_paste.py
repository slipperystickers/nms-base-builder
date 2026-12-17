"""Native Blender clipboard must keep Unmerge inputs out of scene collections."""
import sys
from pathlib import Path
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import module, QA

bl = module('shape_blanks')
ctx = bpy.context
ctx.scene.nms_main.new_file()
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')


def paste(objects):
    bl._focus(ctx, objects)
    before = set(ctx.scene.objects)
    with ctx.temp_override(area=area, region=region):
        assert bpy.ops.view3d.copybuffer() == {'FINISHED'}
        assert bpy.ops.view3d.pastebuffer() == {'FINISHED'}
    ctx.view_layer.update()
    added = set(ctx.scene.objects) - before
    assert len(added) == len(objects), [o.name for o in added]
    assert set(ctx.selected_objects) == added
    return added


a = bl.create(ctx, 'SPHERE')
b = bl.create(ctx, 'CYLINDER')
b.location.z += 3
merged = bl.merge(ctx, all_visible=True)
copy, = paste([merged])
assert copy[bl.BLANK] == 'MERGED'
copy.location.x += 9
bl._focus(ctx, [copy])
restored = bl.unmerge(ctx)
assert len(restored) == 2 and all(abs(o.location.x - 9) < .001 for o in restored)
assert merged in bl.visible(ctx)
# A nested merge and a deliberately selected separate blank must paste together.
c = bl.create(ctx, 'BOX')
c.location.x += 2
bl._focus(ctx, [merged, c])
outer = bl.merge(ctx)
pair = paste([outer, restored[0]])
nested = next(o for o in pair if o.get(bl.SOURCES))
bl._focus(ctx, [nested])
inner = next(o for o in bl.unmerge(ctx) if o.get(bl.SOURCES))
bl._focus(ctx, [inner])
assert len(bl.unmerge(ctx)) == 2
bl._focus(ctx, [outer])
assert len(bl.unmerge(ctx)) == 2
print('PASS native paste, independent Unmerge, nested archives and multi-selection')

# Populate also retains the original blank. Native paste of the root should
# never pull a second, visible copy of that blank into the build.
ctx.scene.nms_main.new_file()
blank = bl.create(ctx, 'SPHERE')
blank.bbe_shape.sculpt_count = 40
root = bl.populate(ctx)
shapes = module('shapes')
added = paste([root, *shapes.shape_parts(root)])
copy_root, = [o for o in added if o.get(shapes.ROOT)]
name = copy_root.name
file = str(QA / 'tmp' / 'clipboard-blank.blend')
bpy.ops.wm.save_as_mainfile(filepath=file)
bpy.ops.wm.open_mainfile(filepath=file)
saved = ctx.scene.objects[name][bl.SOURCES]['0']['source']
assert saved and not saved.users_collection and not bl.visible(ctx)
print('PASS pasted population archive stays private across save and reload')
