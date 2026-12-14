"""Run against a disposable Blender UI to verify viewport-only bend control visibility."""
from pathlib import Path
import os
import sys
import traceback

import bpy

assert os.environ.get('BLENDER_USER_CONFIG')
assert Path(bpy.utils.user_resource('CONFIG')).resolve() == Path(os.environ['BLENDER_USER_CONFIG']).resolve()
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_support import QA, module

bend = module('shape_bend')
view = module('shape_bend_view')
builder = module('builder_v2')
studio = module('curve_studio')
ctx = bpy.context
ctx.preferences.use_preferences_save = False
flags = ('show_gizmo', 'show_gizmo_tool', 'show_gizmo_object_translate',
         'show_gizmo_object_rotate', 'show_gizmo_object_scale')
baseline = (True, True, False, True, True)
editing = (True, False, False, False, False)


def values(space):
    return tuple(getattr(space, name) for name in flags)


def exercise():
    win = ctx.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    # A second visible viewport in this disposable screen has separate settings.
    other = next(a for a in win.screen.areas if a.type == 'PROPERTIES')
    other.type = 'VIEW_3D'
    untouched = values(other.spaces.active)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with ctx.temp_override(window=win, area=area, region=region):
        ctx.scene.nms_main.new_file()
        parts = [builder.add_part('STORAGEPANEL', high_res=False).object for _ in range(3)]
        for obj in parts:
            obj.rotation_euler = (0, 0, 0)
        ctx.view_layer.update()
        for i, obj in enumerate(parts):
            obj.location.x = i * obj.dimensions.x * .95
        ctx.view_layer.update()
        rig = bend.commit(ctx, bend.prepare(ctx, parts, (0, 0, 0), (0, -1, 0), (1, 0, 0)))
        studio.choose(ctx, [rig])
        bpy.ops.wm.tool_set_by_id(name='builtin.move')
        for name, value in zip(flags, baseline):
            setattr(ctx.space_data, name, value)
        assert bpy.ops.bbe.bend_existing_parts() == {'FINISHED'}
        assert values(ctx.space_data) == editing
        assert values(other.spaces.active) == untouched
        bpy.ops.wm.tool_set_by_id(name='builtin.select_box')
        view.watch()
        assert ctx.space_data.show_gizmo_tool
        bpy.ops.wm.tool_set_by_id(name='builtin.move')
        view.watch()
        assert values(ctx.space_data) == editing
        path = QA / 'tmp' / 'bend-view.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
        assert values(ctx.space_data) == editing
        bpy.ops.bbe.bend_surface_action(action='DONE')
        assert values(ctx.space_data) == baseline
        bpy.ops.bbe.bend_existing_parts()
        studio.choose(ctx, [])
        view.watch()
        assert values(ctx.space_data) == baseline
        studio.choose(ctx, [rig])
        bpy.ops.bbe.bend_existing_parts()
        bpy.ops.ed.undo_push(message='Undo bend viewport check')
        bpy.ops.ed.undo_push(message='Return to bend')
        assert bpy.ops.ed.undo() == {'FINISHED'}
        assert values(ctx.space_data) == baseline
        assert values(other.spaces.active) == untouched
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=True)
    win = ctx.window_manager.windows[0]
    original = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    assert values(original.spaces.active) == baseline
    assert not view._sessions
    print('PASS native Move hidden only in editing area; other tools, Done, selection, undo and saved viewport settings restored', flush=True)


def check():
    try:
        exercise()
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
    def quit_after_load():
        with ctx.temp_override(window=ctx.window_manager.windows[0]):
            bpy.ops.wm.quit_blender()
    bpy.app.timers.register(quit_after_load, first_interval=.5)
    return None


bpy.app.timers.register(check, first_interval=2)
