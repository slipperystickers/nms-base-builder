"""Run twice with BBE_UPDATE_PHASE=offer/resume and the same isolated profile."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from unittest.mock import Mock

import bpy

root = Path(os.environ['BBE_TEST_ARTIFACTS']).parent.resolve()
assert Path(bpy.utils.user_resource('CONFIG')).resolve().is_relative_to(root)
phase = os.environ['BBE_UPDATE_PHASE']
release = dict(available=True, version='99.0.0', message='Test release available',
               asset=dict(name='test.zip', digest='sha256:test'))
actions = []
original_popen = subprocess.Popen


def launch(args, *rest, **kwargs):
    if '--worker' not in args or not str(args[1]).endswith('furby_updates.py'):
        return original_popen(args, *rest, **kwargs)
    job = Path(args[-1])
    action = json.loads((job/'request.json').read_text())['action']
    actions.append(action)
    # Stop at the download boundary. No package or network access is needed.
    result = {'release': release} if action == 'check' else {'error': 'QA download boundary'}
    (job/'result.json').write_text(json.dumps(result))
    return Mock(poll=Mock(return_value=0))


subprocess.Popen = launch
sys.path.insert(0, str(Path(__file__).parent))
from test_support import module
updates = module('release_updates')
decision = updates._restart_file()
deadline = time.monotonic() + 20


def verify():
    try:
        assert time.monotonic() < deadline, (actions, updates._client.message)
        if phase == 'offer':
            if not getattr(updates._client, 'offered_release', None):
                return .25
            assert actions == ['check']
            assert bpy.ops.furby_bbe.defer_update() == {'FINISHED'}
            assert decision.read_text() == '99.0.0/sha256:test'
            for _ in range(4):
                updates.poll()
            assert actions == ['check']
        else:
            if 'download' not in actions:
                return .25
            assert actions == ['check', 'download'] and not decision.exists()
        (root/(phase + '.pass')).write_text(str(actions))
        bpy.ops.wm.quit_blender()
    except BaseException:
        (root/(phase + '.error')).write_text(traceback.format_exc())
        os._exit(1)


bpy.app.timers.register(verify, first_interval=1)
