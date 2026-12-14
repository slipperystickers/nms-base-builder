"""Snapshot a group or prefab as one reusable Shape Studio tile."""
import json
from pathlib import Path
from uuid import uuid4

import bpy
from mathutils import Matrix

from .group import Group
from .shape_layout import MAX_PARTS


def owner(hit):
    part = None
    while hit:
        if 'GroupID' in hit or 'PresetID' in hit:
            return hit
        if part is None and hit.get('ObjectID'):
            part = hit
        hit = hit.parent
    return part


def discard_unused(tile):
    if tile is None or tile.users:
        return
    mesh = tile.data
    bpy.data.objects.remove(tile)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def snapshot(context, *, obj=None, prefab=None):
    from . import builder_v2
    from .preset import Preset
    from .utils import materials_v2
    before = set(bpy.data.objects)
    selection, active = list(context.selected_objects), context.view_layer.objects.active
    result = None
    try:
        if prefab is not None:
            path = Preset.get_presets().get(prefab)
            if not path:
                raise ValueError('This prefab is no longer in the asset browser.')
            payload = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            if not isinstance(payload, dict):
                raise ValueError('Expected a prefab containing NMS part records.')
            records = payload.get('Prefab', payload.get('Objects', []))
            if not isinstance(records, list) or not 1 <= len(records) <= MAX_PARTS:
                raise ValueError('Choose a prefab with 1 to 4,096 native parts.')
            members = []
            with materials_v2.defer_shared_data():
                for record in records:
                    cls = builder_v2.BUILDER.get_part_class(record['ObjectID'].lstrip('^'))
                    member = cls.deserialise_from_data(
                        record, builder_v2.BUILDER, build_rigs=False,
                        compensate_normal=payload.get('BaseVersion', 4) >= 5, high_res=True)
                    members.append(member.object)
            context.view_layer.update()
            tile = Group.group_objects(members)
            label = prefab
        elif 'GroupID' in obj:
            tile = obj.copy()
            tile.data = obj.data.copy()
            label = obj.name
        else:
            # Grouping consumes its inputs. Only feed it detached copies of the prefab members.
            members = []
            for child in obj.children_recursive:
                if not child.get('ObjectID') and 'GroupID' not in child:
                    continue
                clone = child.copy()
                context.collection.objects.link(clone)
                clone.parent = None
                clone.matrix_world = obj.matrix_world.inverted_safe() @ child.matrix_world
                members.append(clone)
            context.view_layer.update()
            tile = Group.group_objects(members, flatten_groups=True) if members else None
            label = obj.get('PresetID', obj.name)
        if tile is None or not tile.get('child_cache'):
            raise ValueError('This tile needs a group or prefab containing native NMS parts.')
        for coll in tuple(tile.users_collection):
            coll.objects.unlink(tile)
        tile.parent = None
        tile.matrix_world = Matrix.Identity(4)
        for key in ('bbe_shape_frame', 'bbe_shape_slot'):
            if key in tile:
                del tile[key]
        tile['GroupID'] = str(uuid4())
        tile['bbe_tile_kind'] = 'Prefab' if prefab is not None or 'PresetID' in obj else 'Group'
        tile['bbe_tile_label'] = label
        tile['bbe_tile_key'] = uuid4().hex
        result = tile
        return tile
    except (KeyError, OSError, TypeError, UnicodeError) as error:
        raise ValueError(f'Could not read the tile source: {error}') from error
    finally:
        leftovers = set(bpy.data.objects) - before
        leftovers.discard(result)
        if leftovers:
            bpy.data.batch_remove(leftovers)
        from .shapes import choose
        choose(context, selection)
        context.view_layer.objects.active = active
