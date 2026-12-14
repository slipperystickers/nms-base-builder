"""A real Blender file load must not discard the updater's result polling timer."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from test_support import module, QA, report
import bpy
from types import SimpleNamespace
from unittest.mock import Mock

updates=module('release_updates')
assert bpy.app.timers.is_registered(updates.poll)
target=QA/'update-lifecycle.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(target))
bpy.ops.wm.open_mainfile(filepath=str(target),load_ui=False)
assert bpy.app.timers.is_registered(updates.poll), 'Updater timer vanished on file load'

from unittest.mock import patch
import time

client = module('furby_updates').ProcessUpdateClient('bbe', '18.1.86', state=QA/'updater-isolated', require_consent=True)
client.set_auto(True)
client.settings['last_attempt'] = 0
client.start = Mock()
app = SimpleNamespace(background=False, online_access=True)
ui_bpy = SimpleNamespace(app=app, context=bpy.context, data=bpy.data)
result = dict(available=True, version='99.0', asset=dict(digest='sha256:test'))
decision = QA/'next-launch.txt'
decision.unlink(missing_ok=True)
with patch.object(updates, 'bpy', ui_bpy), patch.object(updates, '_client', client), \
        patch.object(updates, '_reporter', None), patch.object(updates, '_restart_file', return_value=decision), \
        patch.object(updates, '_in_viewport', return_value=True) as popup, \
        patch.object(sys, '_bbe_startup_check_seen', False, create=True):
    updates._startup_check()
    client.start.assert_called_once_with()
    client.start.reset_mock()
    client.settings['last_checked'] = time.time() - 90000
    for _ in range(3):
        updates.poll()
    updates._startup_check()
    client.start.assert_not_called()

    client.result = result
    updates.poll()
    updates.poll()
    popup.assert_called_once_with(updates._show_release)
    client.start.assert_not_called()
    assert bpy.ops.furby_bbe.defer_update() == {'FINISHED'}
    assert decision.exists()
    updates.poll()
    updates._startup_check()
    client.start.assert_not_called()

    # A new process gets the persisted choice, including when periodic checks are off.
    client.set_auto(False)
    client.result = None
    client.offered_release = None
    sys._bbe_startup_check_seen = False
    updates._startup_check()
    client.start.assert_called_once_with()
    assert not decision.exists()
    client.result = result
    client.start.reset_mock()
    updates.poll()
    client.start.assert_called_once_with('download')

    # Even with a matching version number, another archive needs its own choice.
    client.start.reset_mock()
    client.result = dict(result, asset=dict(digest='sha256:different'))
    updates.poll()
    client.start.assert_not_called()
    assert popup.call_count == 2
    assert bpy.ops.furby_bbe.download_update() == {'FINISHED'}
    client.start.assert_called_once_with('download')

report('update_lifecycle', {'persistent_after_open':True, 'startup_only':True, 'explicit_choices':True,
                            'changed_release_needs_consent':True, 'blender':bpy.app.version_string})
