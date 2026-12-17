"""Cheap rejection of irrelevant placement updates before scheduling scene scans."""
import bpy
from . import undo_guard


def placement_only(graph, affects=None):
    """Skip only known transform-only changes. Keep membership, data and history updates.

    Dependency graphs are transient. Never keep IDs across callbacks, and bound
    the extra work when an import or group move touches thousands of objects.
    """
    if not undo_guard.history_ready() or not graph.id_type_updated('OBJECT'):
        return False
    seen = False
    for i, update in enumerate(graph.updates):
        if (i >= 32 or not update.is_updated_transform or update.is_updated_geometry
                or update.is_updated_shading or not isinstance(update.id, bpy.types.Object)):
            return False
        if affects is not None:
            pid = update.id.get('ObjectID')
            if not pid or affects(pid):
                return False
        seen = True
    return seen
