"""Return a populated 3D shell to its editable blank without remeshing it."""
import json

import bpy
import numpy as np
from mathutils import Matrix

from . import shape_blanks as blanks, shape_surface as surface, shape_surface_health, shape_layout, shapes


def _members(root):
    """Only generated children belong to the fill, never hand-parented details."""
    if root.get(surface.DRAFT):
        raise ValueError('Apply or cancel your sculpt preview first.')
    parts = shapes.shape_parts(root)
    if len({p[shapes.INDEX] for p in parts}) != len(parts):
        raise ValueError('Use Separate Copies before depopulating this shape.')
    removing = {root, *parts}
    control = surface.control(root)
    if control and (control.type != 'MESH' or 'settings' not in control):
        raise ValueError('The saved sculpt surface is invalid. The pieces have been kept.')
    if control:
        removing.add(control)
    elif root.get(surface.KEY) or root.get(blanks.SOURCES):
        raise ValueError('The saved sculpt surface is missing. The pieces have been kept.')
    children = root.children_recursive
    for child in children:
        if child.get(shapes.HELPER):
            owner = child.parent
            while owner != root and owner.get(shapes.HELPER):
                owner = owner.parent
            if owner in removing:
                removing.add(child)
    if any(not obj.is_editable or len(obj.users_scene) != 1 for obj in removing):
        raise ValueError('Make this shape local to one scene before depopulating.')
    attached = [child for child in children if child not in removing and child.parent in removing]
    if any(not child.is_editable for child in attached):
        raise ValueError('Detach linked objects before depopulating this shape.')
    return removing, attached, control


def _restore_mesh(context, root, control, obj, original):
    if not control:
        # Ordinary Shape Studio primitives have a recipe instead of an archive.
        if root.get('bbe_shape_sculpt'):
            surface.migrate(root, obj)
    else:
        # The hidden control contains later brush strokes. Its coordinates are
        # relative to the shell centre, not the original blank's local axes.
        points = surface.transport(surface.positions(control.data),
                                   json.loads(control['settings']), root.bbe_shape)
        matrix = obj.matrix_world.inverted() @ control.matrix_world
        points = points @ np.asarray(matrix.to_3x3()).T + np.asarray(matrix.translation)
        if not np.isfinite(points).all():
            raise ValueError('The sculpt surface has invalid coordinates.')
        if original:
            evaluated = obj.evaluated_get(context.evaluated_depsgraph_get()).data
            if len(evaluated.vertices) == len(points) and np.allclose(
                    surface.positions(evaluated), points, atol=2.e-6, rtol=1.e-6):
                # Preserve modifiers, rest coordinates and the exact original
                # mesh when only the piece layout or object position changed.
                return
            # The current sculpt already includes evaluated modifiers.
            obj.modifiers.clear()
            previous = obj.data
            obj.data = control.data.copy()
            if not previous.users:
                bpy.data.meshes.remove(previous)
        surface.put(obj.data, points)
        if matrix.to_3x3().determinant() < 0:
            obj.data.flip_normals()
    topology = shape_surface_health.topology(obj.data)
    if topology['boundary'] and obj.bbe_shape.shell == 'DOME':
        blanks._close_dome(obj.data)
        topology = shape_surface_health.topology(obj.data)
    if not obj.data.polygons or topology['boundary'] or topology['invalid']:
        raise ValueError('A blank needs a closed surface. The pieces have been kept.')


def _target_count(root):
    """Reverse the size-based refill even in files retaining the initial blank count."""
    if not root.get(surface.KEY):
        count = root.get('bbe_shape_count', root.bbe_shape.sculpt_count)
    else:
        stored = json.loads(root[surface.KEY])
        count = root.bbe_shape.sculpt_count
        if 'density_count' in stored and 'density_size' in stored:
            count = round(stored['density_count'] * (stored['density_size'] / stored['size'])**2)
        elif count == 320 and abs(len(stored['frames']) - count) > count * .2:
            # Older layouts have only actual frames. Include intentionally
            # deleted slots so holes don't lower the next whole-shell budget.
            count = len(stored['frames'])
    return min(shape_layout.MAX_PARTS, max(32, count))


def depopulate(context, root):
    context.view_layer.update()
    removing, attached, control = _members(root)
    archived = root.get(blanks.SOURCES, {}).get('0', {})
    original = archived.get('source')
    settings = root.bbe_shape
    if original:
        pose = shapes.decode(archived['pose'])
        if not blanks._blank(original):
            raise ValueError('The archived blank is invalid. The pieces have been kept.')
        obj = original.copy()
    else:
        mesh = control.data.copy() if control else surface.primitive(settings)
        obj = bpy.data.objects.new('Blank | ' + shape_layout.LABELS[settings.shell], mesh)
        obj[blanks.BLANK] = settings.shell
        pose = Matrix.Identity(4)
    detached = []
    try:
        if original:
            obj.data = original.data.copy()
        else:
            shapes.copy_settings(settings, obj.bbe_shape)
        blank = obj.bbe_shape
        shapes.use_id(blank, settings.part_id, settings.paint)
        blank.face, blank.sculpt_count = settings.face, _target_count(root)
        blank.offset, blank.turn, blank.size = settings.offset, settings.turn, settings.size
        blank.tile_source = settings.tile_source
        blank.studio_tab = 'HOME'
        for collection in root.users_collection:
            collection.objects.link(obj)
        if context.space_data and getattr(context.space_data, 'local_view', None):
            obj.local_view_set(context.space_data, True)
        obj.matrix_world = root.matrix_world @ pose
        context.view_layer.update()
        _restore_mesh(context, root, control, obj, original)
        if not obj.visible_get() or obj.hide_select:
            raise ValueError('Show the shape collection and enable selection before depopulating.')
        for child in attached:
            world = child.matrix_world.copy()
            detached.append((child, child.parent, world))
            child.parent = root.parent
            child.matrix_world = world
        blanks._focus(context, [obj])
    except Exception:
        for child, parent, world in detached:
            child.parent, child.matrix_world = parent, world
        surface.erase([obj])
        raise
    # Commit only after a complete, selectable replacement exists.
    surface.erase(list(removing))
    if original and not original.users and not original.library and not original.override_library and not original.data.library:
        name = original.name
        surface.erase([original])
        obj.name = name
    context.view_layer.update()
    return obj


class BBE_OT_depopulate_shape(bpy.types.Operator):
    bl_idname = 'bbe.depopulate_shape'
    bl_label = 'Depopulate shape'
    bl_description = 'Remove generated pieces and select the editable blank. Keep the sculpture and its part settings'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        root = shapes.selected_root(context)
        return context.mode == 'OBJECT' and root is not None and root.bbe_shape.dimension == 'D3'

    def invoke(self, context, event):
        root = shapes.selected_root(context)
        self.owner_id = root.session_uid
        return context.window_manager.invoke_confirm(
            self, event, title='Return to the editable blank?',
            message='Keeps the sculpt. Removes generated pieces and their individual edits.',
            confirm_text='Depopulate', icon='QUESTION')

    def execute(self, context):
        root = shapes.selected_root(context)
        if not root or root.session_uid != getattr(self, 'owner_id', root.session_uid):
            return {'CANCELLED'}
        try:
            depopulate(context, root)
        except (ValueError, RuntimeError, KeyError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, 'Blank restored. Sculpt it or choose Populate shell to refill.')
        return {'FINISHED'}