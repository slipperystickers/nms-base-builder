"""Geometry adapter for Shape Studio gestures on an unpopulated blank."""
import hashlib

import bpy
import numpy as np

from . import shape_deform, shape_surface

REST = '.bbe_blank_rest'
PRISM = 'bbe_blank_prism_geometry'


def _check(obj):
    if obj.library or obj.data.shape_keys or any(m.type == 'MULTIRES' for m in obj.modifiers):
        raise ValueError('Edit a local blank without shape keys or multiresolution data.')
    if not obj.data.vertices:
        raise ValueError('This blank has no vertices to edit.')


def _signature(mesh):
    """Changing the side count replaces topology. Only do this on a known prism."""
    digest = hashlib.blake2s(shape_surface.positions(mesh))
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get('vertex_index', loops)
    digest.update(loops)
    return digest.hexdigest()


def mark_prism(obj):
    if obj.bbe_shape.shell == 'PRISM':
        obj[PRISM] = _signature(obj.data)


def _pristine(obj):
    current = _signature(obj.data)
    if PRISM in obj:
        return current == obj[PRISM]
    # Legacy blanks did not record their generated geometry.
    reference = shape_surface.primitive(obj.bbe_shape)
    try:
        return current == _signature(reference)
    finally:
        bpy.data.meshes.remove(reference)


def _rest(mesh, points, settings):
    """Persist material coordinates through folds, save/reopen and subsequent drags.

    Sculpt and Edit Mode can move vertices between gestures. Invert only those
    edits, starting from the known branch of the bend when one is available.
    """
    dims = np.array(shape_deform.dimensions(settings))
    attr = mesh.attributes.get(REST)
    if attr is None:
        return shape_surface.unmap(points, settings) / dims
    rest = np.empty_like(points)
    attr.data.foreach_get('vector', rest.ravel())
    local = rest * dims
    expected = shape_deform.map_points(local, settings)
    # Preview and Blender both store float32. Comparing the rounded values
    # lets even a light brush stroke survive without inverse drift on untouched vertices.
    changed = np.any(expected.astype(np.float32) != points, axis=1)
    if changed.any():
        rest[changed] = shape_surface.unmap(points[changed], settings, initial=local[changed]) / dims
    return rest


class MeshEdit:
    """One preview transaction, independent of the game-piece layout pipeline."""
    def __init__(self, obj):
        _check(obj)
        self.obj = obj
        self.source = obj.data
        self.before = shape_surface.positions(obj.data)
        self.rest = _rest(obj.data, self.before, obj.bbe_shape).astype(np.float32)
        self.pristine = obj.bbe_shape.shell == 'PRISM' and _pristine(obj)
        self.changed = False

    def preview(self):
        s = self.obj.bbe_shape
        points = shape_deform.map_points(self.rest * np.array(shape_deform.dimensions(s)), s)
        if not np.isfinite(points).all() or np.max(abs(points)) > np.finfo(np.float32).max:
            raise ValueError('This edit would produce invalid coordinates.')
        if not self.changed and (self.source.users > 1 or self.source.library):
            self.obj.data = self.source.copy()
        self.changed = True
        shape_surface.put(self.obj.data, points)

    def commit(self):
        if not self.changed:
            return
        mesh = self.obj.data
        attr = mesh.attributes.get(REST)
        if attr is None:
            attr = mesh.attributes.new(REST, 'FLOAT_VECTOR', 'POINT')
        attr.data.foreach_set('vector', self.rest.ravel())
        if self.pristine:
            mark_prism(self.obj)

    def cancel(self):
        if not self.changed:
            return
        if self.obj.data == self.source:
            shape_surface.put(self.source, self.before)
        else:
            copy = self.obj.data
            self.obj.data = self.source
            if not copy.users:
                bpy.data.meshes.remove(copy)
        self.changed = False


def options(s):
    return {'PRISM': ('sides',), 'TORUS': ('tube_ratio',)}.get(s.shell, ())


def change_option(obj, key, value):
    """Apply the two primitive-specific dimension controls without laying out parts."""
    s = obj.bbe_shape
    if key not in options(s):
        raise ValueError('That option is not available for this blank.')
    old = getattr(s, key)
    if old == value:
        return
    _check(obj)
    if key == 'sides':
        if any(k in obj.data.attributes for k in ('.sculpt_mask', '.sculpt_face_set')) or not _pristine(obj):
            raise ValueError('Changing sides would erase sculpt edits. Use a fresh prism to change the side count.')
        setattr(s, key, value)
        if s.sides == old:
            return
        original = obj.data
        mesh = None
        try:
            mesh = shape_surface.primitive(s, rest_attribute=REST)
            for material in original.materials:
                mesh.materials.append(material)
            obj.data = mesh
        except Exception:
            setattr(s, key, old)
            if mesh and not mesh.users:
                bpy.data.meshes.remove(mesh)
            raise
        if not original.users and not original.library:
            bpy.data.meshes.remove(original)
        mesh.name = obj.name
        mark_prism(obj)
        return
    edit = MeshEdit(obj)
    try:
        s.tube_ratio = value
        # The outer radius stays fixed. Height is a separate dimension.
        xy = edit.rest[:, :2]
        radius = np.linalg.norm(xy, axis=1, keepdims=True)
        xy *= 1 + (1 - s.tube_ratio / old) * (.5 / np.maximum(radius, 1e-8) - 1)
        edit.preview()
        edit.commit()
    except Exception:
        s.tube_ratio = old
        edit.cancel()
        raise