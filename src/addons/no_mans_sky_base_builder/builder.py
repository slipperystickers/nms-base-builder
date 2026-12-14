"""The builder contains all top level scene methods for managing NMS parts."""

# import cProfile
import importlib
import json
import math
import os
import sys
import time
from collections import defaultdict
from copy import copy

import bpy
from mathutils import Matrix

from . import part, preset, group
from .part_overrides import parts_override
from .utils import blend_utils, dictionary, curve_pivot


def native_placeable_objects(objects, bubble_hints=None, *, for_save=False):
    """Reject Blender-only corner proxies until a native duct layout is proven.

    Renaming BASE_BUBPIPE_L to BASE_BUBPIPE produced straight tubes in-game.
    The game selects an elbow from occupied native snap points, so preserving
    the preview transform while swapping IDs silently changes the build.
    """
    if any(item.get("ObjectID") == "^BASE_BUBPIPE_L" for item in objects):
        raise ValueError(
            "Curved Bubble Duct cannot export at its Blender preview position: "
            "No Man's Sky displays it as a straight tube. Save this .blend and "
            "convert the route to connected native bubble-duct placements first."
        )
    from . import bubble_export
    return bubble_export.compile_objects(objects, bubble_hints or {}, for_save=for_save)


class Builder(object):

    # Tool Level Paths ---
    USER_PATH = os.path.join(os.path.expanduser("~"), "NoMansSkyBaseBuilder")
    FILE_PATH = os.path.dirname(os.path.realpath(__file__))
    MODEL_PATH = os.path.join(FILE_PATH, "models")
    MODS_PATH = os.path.join(USER_PATH, "mods")
    PRESET_PATH = os.path.join(USER_PATH, "presets")

    # Load in nice name information.
    nice_name_dictionary = dictionary.get_nice_names_diictionary()
    override_classes = parts_override.override_classes

    def __init__(self):
        """Builder __init__."""

        # Part Cache.
        self.__part_cache = {}
        self.__preset_cache = {}

        # Construct category and OBJ reference.
        # Create default part pack.
        self.available_packs = [("Parts", self.MODEL_PATH)]

        # Find any mods with model packs inside.
        if os.path.exists(self.MODS_PATH):
            mod_folders = os.listdir(self.MODS_PATH)
            for mod_folder in mod_folders:
                full_mod_path = os.path.join(self.MODS_PATH, mod_folder)
                if "models" in os.listdir(full_mod_path):
                    full_model_path = os.path.join(self.MODS_PATH, mod_folder, "models")
                    self.available_packs.append((mod_folder, full_model_path))

        # Find Parts and build a reference dictionary.
        self.part_reference = {}
        for pack_name, pack_folder in self.available_packs:
            for category in self.get_categories(pack=pack_name):
                parts = self.get_objs_from_category(category, pack=pack_name)
                for part in parts:
                    # Get Unique ID.
                    unique_id = os.path.splitext(part)[0]
                    # Construct full path.
                    search_path = pack_folder or self.MODEL_PATH
                    part_path = os.path.join(search_path, category, part)
                    # Place part information into reference.
                    self.part_reference[unique_id] = {
                        "category": category,
                        "full_path": part_path,
                        "pack": pack_name,
                    }

    def clear_caches(self):
        """Clear all the caches we use in this class."""
        self.__part_cache.clear()
        self.__preset_cache.clear()

    def add_to_part_cache(self, object_id, bpy_object):
        """Add item to part cache."""
        self.__part_cache[object_id] = bpy_object.name

    def add_to_preset_cache(self, object_id, bpy_object):
        """Add item to preset cache."""
        self.__preset_cache[object_id] = bpy_object.name

    def find_object_by_id(self, object_id):
        """Get the item from the part cache."""
        part_name = self.__part_cache.get(object_id, None)
        # Return None if not found.
        if not part_name:
            return None
        # If something is found, we need to check if it still exists.
        if part_name in bpy.data.objects:
            bpy_object = bpy.data.objects[part_name]
            return self.get_builder_object_from_bpy_object(bpy_object)
        # If all fails, return None.
        return None
    @classmethod
    def get_part_class(cls, object_id):
        return parts_override.get_override_class(object_id) or part.Part

    def get_builder_object_from_bpy_object(self, bpy_object):
        # Handle Presets.
        if "PresetID" in bpy_object:
            return preset.Preset.deserialise_from_object(
                bpy_object=bpy_object, builder_object=self
            )

        # Handle Parts.
        object_id = None
        if "ObjectID" in bpy_object:
            object_id = bpy_object.get("ObjectID")
        elif "SnapID" in bpy_object:
            object_id = bpy_object.get("SnapID")

        if not object_id:
            return None

        use_class = self.get_part_class(object_id)
        return use_class.deserialise_from_object(
            bpy_object=bpy_object, builder_object=self
        )

    def find_preset_by_id(self, preset_id):
        """Reuse an instance only while it still belongs to the current scene."""
        name = self.__preset_cache.get(preset_id)
        control = bpy.context.scene.objects.get(name) if name else None
        if control is None or control.get("PresetID") != preset_id:
            return None
        return preset.Preset.deserialise_from_object(bpy_object=control, builder_object=self)

    def get_all_parts(
        self, exclude_presets=False, skip_object_type=None, include_lines=False, include_groups = False
    ):
        """Get all NMS parts in the scene.

        Args:
            get_presets (bool): Choose to exclude parts generated via
                preset.
        """
        # Validate skip list
        skip_object_type = skip_object_type or []
        
        flat_parts = []
        for item in bpy.context.scene.objects:
            if "ObjectID" in item:
                obj_id = item.get("ObjectID")
                if obj_id in skip_object_type:
                    continue
                if exclude_presets and item.get("belongs_to_preset",False):
                    continue
                flat_parts.append(item)
            elif include_lines and "SnapID" in item:
                flat_parts.append(item)
                
        flat_parts = sorted(flat_parts, key=Builder.by_order)
        return flat_parts

    def get_all_presets(self):
        """Get all Builder preset items in the scene."""
        return [part for part in bpy.context.scene.objects if "PresetID" in part]
    
    def get_all_groups(self):
        """Get all Builder preset items in the scene."""
        return [part for part in bpy.context.scene.objects if "GroupID" in part]

    def add_part(self, object_id, user_data=None, build_rigs=True):
        """Add an item based on it's object ID."""
        use_class = self.get_part_class(object_id)
        
        active_object = bpy.context.active_object
        from .builder_v2 import placement_from_target
        placement_matrix = placement_from_target(object_id, active_object)
        item = use_class(
            object_id=object_id,
            builder_object=self,
            user_data=user_data,
            build_rigs=build_rigs,
        )
        
        if placement_matrix is not None:
            item.object.matrix_world = placement_matrix
        return item

    def add_preset(self, preset_id):
        """Add an item based on it's preset ID."""
        item = preset.Preset(preset_id=preset_id, builder_object=self)
        return item

    @staticmethod
    def _swap_mesh_for_twin(part_object, twin_id, flip_axis, centered_meshes=None):
        """Point the object at its mirrored/flipped counterpart's mesh.

        This used to be a single `part_object.data.transform(scale -1)`, which
        was fine when every part carried its own fbx mesh. High res parts all
        share one library mesh per ObjectID, so transforming it in place turned
        every other copy of that part in the scene inside out.

        The twin is usually its own model in the library, in which case we just
        point at that mesh and nothing is flipped at all. Otherwise the flip
        happens on a private copy.

        Args:
            part_object (bpy_types.Object): The object being mirrored.
            twin_id (str): The mirrored/flipped ObjectID.
            flip_axis (tuple): Axis to scale by -1 when there is no twin model.
        """
        from . import builder_v2
        from .utils import materials_v2

        centered = curve_pivot.CURVE_OFFSET in part_object.data
        if not materials_v2.is_high_res(part_object) and builder_v2.apply_proxy_mesh(
                part_object, twin_id, part_object.get("UserData", 0), preserve_pivot=False):
            if centered:
                curve_pivot.center_follower(part_object, centered_meshes)
            return

        twin_mesh = builder_v2.load_high_res_mesh(twin_id)
        if twin_mesh is not None:
            part_object.data = twin_mesh
            if centered:
                curve_pivot.center_follower(part_object, centered_meshes)
            return

        # No library counterpart. Reflect the private display mesh and the
        # offset needed to recover its ordinary game placement together.
        part_object.data = part_object.data.copy()
        flip = Matrix.Scale(-1, 4, flip_axis)
        part_object.data.transform(flip)
        if centered:
            from mathutils import Vector
            part_object.data[curve_pivot.CURVE_OFFSET] = list(
                flip.to_3x3() @ Vector(part_object.data[curve_pivot.CURVE_OFFSET]))

    def mirror_part(self, part_object, centered_meshes=None):
        from .utils import mirror_pivot
        object_id = part_object["ObjectID"]
        new_object_id = part.Part.get_mirror_part_id(object_id)
        if new_object_id is None:
            return part_object
        self._swap_mesh_for_twin(part_object, new_object_id, (1, 0, 0), centered_meshes)
        # Update ObjectID and name
        part_object["ObjectID"] = new_object_id
        part_object["SnapID"] = new_object_id
        if part_object.type == 'MESH' and mirror_pivot.has_pivot(new_object_id):
            part_object[mirror_pivot.OBJECT_TAG] = new_object_id
        elif mirror_pivot.OBJECT_TAG in part_object:
            del part_object[mirror_pivot.OBJECT_TAG]
        part_object.name = new_object_id
        # Update cache
        if object_id in self.__part_cache:
            del self.__part_cache[object_id]
        self.__part_cache[new_object_id] = part_object.name
        return part_object

    def flip_part(self, part_object):
        object_id = part_object["ObjectID"]
        new_object_id = part.Part.get_flip_part_id(object_id)
        self._swap_mesh_for_twin(part_object, new_object_id, (0, 1, 0))
        # Update ObjectID and name
        part_object["ObjectID"] = new_object_id
        part_object.name = new_object_id
        # Update cache
        if object_id in self.__part_cache:
            del self.__part_cache[object_id]
        self.__part_cache[new_object_id] = part_object.name
        return part_object

    # Serialising ---
    def object_records(self, *, get_presets=False, include_groups=True, progress=None,
                       progress_range=(.02, .70), for_save=False, sources=None, read_only=False):
        """Collect ordered records. Panel comparisons must only read Blender data."""
        # Get all object part data.
        object_list = []
        bubble_hints = {}

        parts = self.get_all_parts(exclude_presets=get_presets)
        classes = {}
        for index, item in enumerate(parts):
            object_id = item["ObjectID"]
            if object_id not in classes:
                classes[object_id] = self.get_part_class(object_id)
            use_class = classes[object_id]
            if read_only or (use_class is part.Part and item.get("SnapID") == object_id):
                record = use_class.read_record(item)
            else:
                item_obj = use_class.deserialise_from_object(item, builder_object=self)
                record = item_obj.serialise()
            if item.get('bbe_bubble_shape') and object_id == 'BASE_BUBPIPE':
                if get_presets:
                    record['bbe_bubble_shape'] = item['bbe_bubble_shape']
                else:
                    scale = item.matrix_world.to_scale()
                    if min(scale) <= 0 or max(scale) - min(scale) > max(scale) * 1e-4:
                        raise ValueError(f'{item.name}: bubble ducts need the same positive scale on X, Y and Z before exporting.')
                    bubble_hints[len(object_list)] = {'shape': item['bbe_bubble_shape'], 'name': item.name}
            object_list.append(record)
            if sources is not None:
                sources.append((item, ''))
            if progress and (index % 8 == 0 or index + 1 == len(parts)):
                progress.batch(index + 1, len(parts), *progress_range, label='Parts')
            
        # Include object groups?
        if include_groups:
            for item in self.get_all_groups():
                group_hints = {}
                group_objects = group.Group.serialise(item, bubble_hints=group_hints, sources=sources, read_only=read_only)
                if group_objects is not None:
                    if get_presets:
                        for i, hint in group_hints.items():
                            group_objects[i]['bbe_bubble_shape'] = hint['shape']
                    else:
                        bubble_hints.update({len(object_list) + i: hint for i, hint in group_hints.items()})
                    object_list += group_objects

        # BBE project JSON keeps the curved preview ID for later editing.
        # Game-facing clipboard, save and standalone exports use vanilla IDs.
        if not get_presets:
            object_list = native_placeable_objects(object_list, bubble_hints, for_save=for_save)

        return object_list

    def serialise(self, get_presets=False, add_timestamp=False, as_prefab=False,
                  include_groups=True, progress=None, progress_range=(.02, .70), for_save=False,
                  sources=None):
        """Return NMS compatible dictionary.

        Args:
            get_presets (bool): This will generate data for presets. And
                exclude parts generated from presets.
        Returns:
            dict: Dictionary of base information.
        """
        object_list = self.object_records(get_presets=get_presets, include_groups=include_groups,
                                          progress=progress, progress_range=progress_range,
                                          for_save=for_save, sources=sources)

        # Create full dictionary.
        key = "Prefab" if as_prefab else "Objects"
        data = {key: object_list}

        if add_timestamp:
            data["timestamp"] = int(time.time())

        # Add Base Version
        data["BaseVersion"] = 8

        # Add preset information if specified.
        if get_presets:
            preset_list = []
            for _preset in self.get_all_presets():
                preset_obj = preset.Preset.deserialise_from_object(
                    _preset, builder_object=self
                )
                preset_list.append(preset_obj.serialise())
            data["Presets"] = preset_list
            
        

        return data

    def deserialise_from_data(self, data):
        """Given NMS data, reconstruct the base.

        We don't need to create a new class, we can act upon this one.
        """

        from . import stages, progress_ui
        with progress_ui.Activity('Importing models') as progress:
            return self._deserialise_with_progress(data, stages, progress)

    def _deserialise_with_progress(self, data, stages, progress):
        progress.update(.02, 'Preparing scene')
        stages.prepare_import(bpy.context.scene)
        from . import cable_connections
        existing_lines = {obj.session_uid for obj in bpy.context.scene.objects if obj.get('ObjectID') in cable_connections.KINDS}

        base_version = data.get("BaseVersion", 8)

        compensate_normal = True
        if base_version < 5:
            compensate_normal = False

        # Reconstruct objects.
        objects = data.get("Objects", [])
        total = len(objects)
        for index, part_data in enumerate(objects):
            if index % 16 == 0:
                progress.batch(index, total, .06, .87, 'Models')
            object_id = part_data.get("ObjectID").replace("^", "")
            use_class = self.get_part_class(object_id)
            use_class.deserialise_from_data(
                part_data, self, compensate_normal=compensate_normal
            )

        progress.batch(total, total, .06, .87, 'Models')
        progress.update(.92, 'Building presets and connections')
        # Reconstruct presets.
        for preset_data in data.get("Presets", []):
            preset.Preset.deserialise_from_data(
                preset_data, self, compensate_normal=compensate_normal
            )

        # Build Rigs.
        self.build_rigs()
        # Infer attachments only on incoming lines, before joining like endpoints.
        bpy.context.view_layer.update()
        cable_connections.bind_imported(bpy.context.scene, existing_lines)
        self.optimise_control_points()
        progress.update(1.0, 'Import complete')

    @staticmethod
    def by_order(bpy_object):
        """Sorting method to get objects by the order attribute.

        Args:
            bpy_object (bpy.ob): A blender object.

        Returns:
            int: The order of which the item is/was built.
        """
        return bpy_object.get("order", 0)

    # Category Methods ---
    def get_categories(self, pack=None):
        """Get the list of categories.

        Args:
            pack (str): The model pack search under for categories.
                Use this for mod support. Defaults to vanilla 'Parts'.
        Returns:
            list: List of folders underneath category path.
        """
        # Validate Pack name.
        pack = pack or "Parts"
        # Get the associated model path.
        search_path = self.get_model_path_from_pack(pack)
        return os.listdir(search_path)

    def get_preset_categories(self):
        """Get the list of preset categories.

        Returns:
            list: List of folders underneath preset path.
        """
        return [
            item
            for item in os.listdir(preset.Preset.PRESET_PATH)
            if os.path.isdir(os.path.join(preset.Preset.PRESET_PATH, item))
        ]

    def get_uncategorized_presets(self):
        presets = []
        for preset_file in os.listdir(preset.Preset.PRESET_PATH):
            if preset_file.endswith(".json") or preset_file.endswith(".nmsprefab"):
                presets.append(os.path.splitext(preset_file)[0])
        return presets

    def get_presets_from_category(self, category):
        """Get a list of presets underneath a category.

        Args:
            category (str): The name of the category.
        """
        presets = []
        for preset_file in os.listdir(
            os.path.join(preset.Preset.PRESET_PATH, category)
        ):
            if preset_file.endswith(".json") or preset_file.endswith(".nmsprefab"):
                presets.append(os.path.splitext(preset_file)[0])
        return presets

    def get_objs_from_category(self, category, pack=None):
        """Get a list of parts belonging to a category.

        Args:
            category (str): The name of the category.
            pack (str): The model pack search under for categories.
                Use this for mod support. Defaults to vanilla 'Parts'.
        """
        # Validate Pack name.
        pack = pack or "Parts"
        # Get the associated model path.
        search_path = self.get_model_path_from_pack(pack)
        category_path = os.path.join(search_path, category)
        all_objs = [part for part in os.listdir(category_path) if part.endswith(".fbx")]
        file_names = sorted(all_objs)
        return file_names

    def get_obj_path(self, part):
        """Get the path to the OBJ file from a part."""
        part_dictionary = self.part_reference.get(part, {})
        return part_dictionary.get("full_path", None)

    def get_obj_parent_folder(self, part):
        """Get the path to the OBJ file from a part."""
        path = self.get_obj_path(part)
        folder = os.path.dirname(path).split(os.sep)[-1]
        return folder

    def get_model_path_from_pack(self, pack_request):
        """Given a pack name, return it's associated path.

        Args:
            pack_request (str): The name of the pack

        Return:
            str: The model path of the pack.
        """
        for pack_name, pack_path in self.available_packs:
            if pack_name == pack_request:
                return pack_path

    def get_parts_from_category(self, category, pack=None):
        """Get all the parts from a specific category.

        Args:
            category (str): The category to search.
            pack (str): The model pack name. Defaults to vanilla 'Parts'.
        """
        # Validate pack name.
        pack = pack or "Parts"
        parts = []
        for item, value in self.part_reference.items():
            # Get pack and category values.
            part_category = value["category"]
            part_pack = value["pack"]
            # Check both are valid.
            pack_check = part_pack == pack
            category_check = part_category == category
            # Add to parts.
            if pack_check and category_check:
                parts.append(item)
        return sorted(parts)

    def get_nice_name(self, part):
        """Get a nice version of the part id."""
        part = os.path.basename(part)
        nice_name = part.title().replace("_", " ")
        return self.nice_name_dictionary.get(part, nice_name)

    def save_preset_to_file(self, preset_name):
        # Get a file path.
        all_presets = preset.Preset.get_presets()
        if preset_name in preset.Preset.get_presets():
            file_path = all_presets[preset_name]
        else:
            file_path = os.path.join(self.PRESET_PATH, preset_name)
        # Add .json if it's not specified.
        if not file_path.endswith(".nmsprefab"):
            file_path += ".nmsprefab"
        # Save to file path
        with open(file_path, "w") as stream:
            json.dump(self.serialise(add_timestamp=False, as_prefab=True), stream, indent=4)

    def build_rigs(self):
        """Build missing rigs without resetting live connections during paste."""
        from . import cable_connections as cables
        blend_utils.scene_refresh()
        for part in self.get_all_parts(exclude_presets=True):
            if part.get('ObjectID') in cables.COLLECTIONS:
                # Text endpoint names are copied with cached parts. Only live
                # constraint/driver IDs prove this object already has a rig.
                track = next((c.target for c in part.constraints if c.type == 'TRACK_TO'), None)
                animation = part.animation_data
                driven = next((v.targets[0].id for f in animation.drivers
                               if f.data_path == 'location' for v in f.driver.variables
                               if v.targets[0].id is not None), None) if animation else None
                if track is not None and driven is not None:
                    continue
            builder_object = self.get_builder_object_from_bpy_object(part)
            if hasattr(builder_object, "build_rig"):
                builder_object.build_rig()

        imported_pipes = [part for part in bpy.context.scene.objects if 'bbe_pipe_import_up' in part]
        if imported_pipes:
            from .part_overrides.u_pipeline import restore_roll
            bpy.context.view_layer.update()
            for pipe in imported_pipes:
                restore_roll(pipe)

    def optimise_control_points(self):
        """Merge colocated endpoints through all live cable references.

        A junction may serve many cables. The legacy ``power_line`` text
        backlink describes only the last cable and must never decide which
        drivers get rebound before an endpoint is removed.
        """
        from . import cable_connections as cables
        blend_utils.scene_refresh()
        scene = bpy.context.scene
        connections = []
        controls = {}
        for obj in list(scene.objects):
            if obj.get('ObjectID') not in cables.COLLECTIONS:
                continue
            ends = cables.endpoints(obj)
            if not all(ends):
                continue
            connections.append((obj, ends))
            for control in ends:
                if control.get('rig_item'):
                    # Don't merge a control shared with another scene or cable
                    # type; preserving it is safer than changing external rigs.
                    controls.setdefault(control, set()).add(obj.get('ObjectID'))
        unique = {}
        replacements = {}
        multiple_scenes = len(bpy.data.scenes) > 1
        for control, kinds in controls.items():
            if len(kinds) != 1 or (multiple_scenes and len(control.users_scene) > 1):
                continue
            position = tuple(round(v, 3) for v in control.matrix_world.translation)
            owner = cables.control_owner(control) if control.get('bbe_socket_key') else None
            key = (next(iter(kinds)), position, owner,
                   control.get('bbe_socket_key', '') if owner is not None else '')
            if key in unique:
                replacements[control] = unique[key]
            else:
                unique[key] = control
        for cable, (start, end) in connections:
            new_start, new_end = replacements.get(start, start), replacements.get(end, end)
            if new_start != start or new_end != end:
                self.get_builder_object_from_bpy_object(cable).build_rig(new_start, new_end)
        # Keep any endpoint still used by an external driver, parent or constraint.
        unused = [old for old in replacements if old.users <= len(old.users_collection)]
        if unused:
            bpy.data.batch_remove(ids=unused)


# Public integration hook used by companion add-ons such as Charon Forge.
# Keep one active builder shared by every Base Builder module rather than
# requiring helpers to replace private module globals individually.
_DEFAULT_BUILDER = Builder()
_ACTIVE_BUILDER = _DEFAULT_BUILDER


def get_builder():
    """Return the builder currently used by Base Builder tools."""
    return _ACTIVE_BUILDER


def _sync_builder_references(active):
    prefix = __package__ + "."
    for module_name, module in tuple(sys.modules.items()):
        if module is None or (module_name != __package__ and not module_name.startswith(prefix)):
            continue
        current = getattr(module, "BUILDER", None)
        if isinstance(current, Builder):
            setattr(module, "BUILDER", active)


def set_builder(builder_object):
    """Install a Builder subclass instance, or restore the default with None."""
    global _ACTIVE_BUILDER
    if builder_object is not None and not isinstance(builder_object, Builder):
        raise TypeError("set_builder expects a Builder instance or None")
    _ACTIVE_BUILDER = builder_object or _DEFAULT_BUILDER
    _sync_builder_references(_ACTIVE_BUILDER)
    return _ACTIVE_BUILDER


# Material hooks live in utils.material but are re-exported here to preserve
# the established companion-add-on integration surface.
from .utils.material import (  # noqa: E402
    MaterialProvider,
    get_material_provider,
    set_material_provider,
)
