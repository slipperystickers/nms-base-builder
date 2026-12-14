"""Settle Blender's pending file-load callback before testing native curve moves."""
import bpy
from test_support import module


def finish_curve_load():
    # Installed extensions receive load_post during Blender startup. A synchronous
    # background script gets no event-loop tick for the deferred tracking reset.
    guard = module('undo_guard')
    if guard._curve_reseed_pending:
        callback = guard._reseed_curves_when_idle
        assert bpy.app.timers.is_registered(callback)
        guard._resume_at = 0.
        assert callback() is None
        bpy.app.timers.unregister(callback)
    assert guard.curve_tracking_ready()
