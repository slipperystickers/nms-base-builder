"""Static placement index for a single Walk Around session.

Use Blender's own lazy, per-evaluated-mesh BVH. Thousands of placements of
one part share the same triangle index. Only transforms and bounds are copied.
"""
from math import frexp

import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree


_MISS = None, None, None, None
# Settlement rank holograms have a visible surface but no walking collider.
# Keep the rule shared between spawn picking, feet, head and chase camera.
_PASS_THROUGH = frozenset(('SET_CLASS_A', 'SET_CLASS_B', 'SET_CLASS_S',
                          'CLASSMARKER_A', 'CLASSMARKER_B', 'CLASSMARKER_S'))

_GUIDES = (
    'bbe_character_reference', 'bbe_pilot_reference', 'bbe_chair_reference',
    'bbe_boundary', 'bbe_stage_owned', 'bbe_asset_browser_pin', 'bbe_bend_surface',
    'bbe_sculpt_surface', 'bbe_sculpt_preview', 'zk_sieve_part',
)


def _guide(obj):
    return (str(obj.get('ObjectID', '')).lstrip('^').upper() in _PASS_THROUGH or
            obj.get('SnapID') == 'POWER_CONTROL' or
            any(obj.get(key) for key in _GUIDES))


class World:
    """Snapshot visible mesh placements, including collection instances."""

    def __init__(self, context, *, ground=False):
        self.ground = None
        self._graph = context.evaluated_depsgraph_get()
        self._parts = []
        self._trees = []
        self.bounds = None
        visible = {obj.as_pointer() for obj in context.visible_objects}
        buckets = {}
        for instance in self._graph.object_instances:
            obj = instance.object
            if (obj.type != 'MESH' or not instance.show_self or
                    obj.display_type in {'WIRE', 'BOUNDS'} or not obj.data.polygons):
                continue
            owner = instance.parent if instance.is_instance else obj
            if (not owner or owner.original.as_pointer() not in visible or
                    _guide(obj) or (instance.is_instance and _guide(owner))):
                continue
            matrix = instance.matrix_world.copy()
            try:
                inverse = matrix.inverted()
            except ValueError:
                continue  # zero-scale proxy
            box = obj.bound_box
            a, b = Vector(box[0]), Vector(box[6])
            center = matrix @ ((a + b) * .5)
            half = (b - a) * .5
            # Exact world AABB of a rotated or mirrored local box.
            radius = Vector([sum(abs(row[k]*half[k]) for k in range(3)) + 1e-5
                             for row in matrix.to_3x3()])
            size = radius.length
            bucket = frexp(size)[1]
            index = len(self._parts)
            buckets.setdefault(bucket, []).append((center, index, size))
            # Never retain evaluated instance handles beyond the iterator.
            self._parts.append((obj.original, inverse, tuple(center-radius), tuple(center+radius)))

        for group in buckets.values():
            tree = KDTree(len(group))
            for center, index, _ in group:
                tree.insert(center, index)
            tree.balance()
            self._trees.append((tree, max(row[2] for row in group)))
        if self._parts:
            self._boxes = np.array([row[2:] for row in self._parts]).transpose(1, 2, 0).copy()
            self.bounds = Vector(self._boxes[0].min(axis=1)), Vector(self._boxes[1].max(axis=1))

        if ground:
            # Keep the grid at world zero unless that would cut through a ship.
            self.ground = min(0., self.bounds[0].z + 1e-5) if self.bounds else 0.

    @property
    def count(self):
        return len(self._parts)

    def close(self):
        self._graph = self._boxes = self.bounds = None
        self.ground = None
        self._trees.clear()
        self._parts.clear()

    def _long_ray(self, origin, direction, distance):
        """Cull distant placements before picking a spawn from an orbit view."""
        direction = np.asarray(direction)[:, None]
        low, high = ((self._boxes - np.asarray(origin)[:, None]) /
                     np.where(direction == 0, 1e-30, direction))
        entry = np.minimum(low, high).max(axis=0)
        leave = np.maximum(low, high).min(axis=0)
        hits = np.flatnonzero(np.maximum(entry, 0) <= np.minimum(leave, distance))
        return hits[np.argsort(entry[hits])]

    def _nearby(self, origin, direction, distance):
        # Only a short segment around the player matters during locomotion.
        # Bucket by size so a giant hull doesn't make every small prop a candidate.
        half = distance*.5
        center = origin + direction*half
        for tree, radius in self._trees:
            for _, index, _ in tree.find_range(center, radius+half):
                yield index

    def ray_cast(self, origin, direction, distance):
        """Nearest world-space hit, BVHTree compatible. The index is a placement index."""
        if distance <= 0 or direction.length_squared == 0:
            return _MISS
        direction = direction.normalized()
        result = _MISS
        if self.ground is not None and direction.z < -1e-8:
            depth = (self.ground - origin.z) / direction.z
            if 0. <= depth <= distance:
                point = origin + direction * depth
                point.z = self.ground
                result = point, Vector((0., 0., 1.)), -1, depth
                distance = depth
        if not self._parts:
            return result
        candidates = (self._long_ray(origin, direction, distance) if distance > 8
                      else self._nearby(origin, direction, distance))
        x, y, z = origin
        dx, dy, dz = direction
        ix, iy, iz = 1/(dx or 1e-30), 1/(dy or 1e-30), 1/(dz or 1e-30)
        for index in candidates:
            obj, inverse, lo, hi = self._parts[index]
            x0, x1 = (lo[0]-x)*ix, (hi[0]-x)*ix
            y0, y1 = (lo[1]-y)*iy, (hi[1]-y)*iy
            z0, z1 = (lo[2]-z)*iz, (hi[2]-z)*iz
            start = max(0., x0 if ix>0 else x1, y0 if iy>0 else y1, z0 if iz>0 else z1)
            end = min(distance, x1 if ix>0 else x0, y1 if iy>0 else y0, z1 if iz>0 else z0)
            if end < start:
                continue
            linear = inverse.to_3x3()
            ray = linear @ direction
            scale = ray.length
            if not scale:
                continue
            # Start just ahead of the box to keep long orthographic picks
            # accurate even for very small parts and far clipping distances.
            offset = max(start - .001, 0.)
            local = inverse @ Vector((x+dx*offset, y+dy*offset, z+dz*offset))
            hit, point, normal, _ = obj.ray_cast(local, ray / scale,
                                                 distance=(distance-offset)*scale, depsgraph=self._graph)
            if hit:
                distance = offset + (point-local).length/scale
                hit_point = Vector((x+dx*distance, y+dy*distance, z+dz*distance))
                hit_normal = (linear.transposed() @ normal).normalized()
                result = (hit_point, hit_normal, int(index), distance)
        return result
