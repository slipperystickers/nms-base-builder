from . import i18n
from .reload_support import prepare_package as _prepare_package
_prepare_package(globals())

from . import curve_links
from .furby_errors import report_error
import json
import base64
import os
import subprocess
import sys
import webbrowser

import bpy
import bpy.ops
import bpy.utils
import bpy.utils.previews
import math
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)
from bpy.types import Panel, PropertyGroup
from pathlib import Path

from . import builder, icons, part, preset, group, builder_v2, viewport_overlay, undo_guard, interchange, project_recovery, progress_ui, compatibility, wasd_navigation
from . import build_metadata, build_metadata_ui
from .charon_upload import UploadToCharon
from .base_properties import NMSBaseProperties
from .addon_preferences import NMSAddonPreferences
from .part_overrides import line
from .save_editor import save_editor_operators, save_editor_utils, station_reference
from .save_editor.save_editor_presentation import NMS_PT_save_editor_panel, BBE_OT_backup_settings, BBE_OT_choose_backup_folder, BBE_OT_refresh_save_counts, BBE_OT_save_refresh_notice
from .save_editor.save_manager import SaveManager
from .save_editor import save_manager

from .tools import batch_tool_operators, build_tool_operators, prooperties_operators, asset_browser_operators
from .tools_menu import base_builder_menu, base_builder_menu_operators
from .tools.batch_tool import BatchTool
from .tools.batch_tool_presentation import NMS_PT_batch_tools_panel
from . import part_counts, build_timer
from .tools.build_tool import BuildTool
from .tools.build_tool_presentation import NMS_PT_tools_panel
from .tools.properties import Properties
from .tools.properties_presentation import NMS_PT_base_prop_panel, NMS_PT_transformation_panel
from .tools.asset_browser import AssetBrowser, NMSCategoryOrderItem
from .tools import asset_browser_presentation

from .utils import blend_utils, curve, dictionary
from .utils import material as _material
from .utils import materials_v2 as _materials_v2
from .utils import userdata as _userdata
from .utils import python as python_utils
from .utils import workspace



FILE_PATH = os.path.dirname(os.path.realpath(__file__))
USER_PATH = os.path.join(os.path.expanduser("~"), "NoMansSkyBaseBuilder")
PRESET_PATH = os.path.join(USER_PATH, "presets")
ASSET_BROWSER_PATH = os.path.join(FILE_PATH, "asset_browser")

BUILDER = builder.get_builder()
GHOSTED_JSON = os.path.join(FILE_PATH, "resources", "ghosted.json")
ghosted_reference = python_utils.load_dictionary(GHOSTED_JSON)
GHOSTED_ITEMS = ghosted_reference["GHOSTED"]
nice_name_dictionary = dictionary.get_nice_names_diictionary()

ADDON_ID = __package__


def _clear_build_source(scene):
    # Keep the old Text block for Blender's undo history, but stop saving an
    # orphaned package once no scene refers to it.
    old_name = scene.get('bbe_build_source_text')
    block = bpy.data.texts.get(old_name) if old_name else None
    if block and not any(other != scene and other.get('bbe_build_source_text') == old_name
                         for other in bpy.data.scenes):
        block.use_fake_user = False
    for key in ('bbe_build_source_text', 'bbe_build_source_suffix', 'bbe_ship_source_error', 'bbe_ship_export_origin'):
        if key in scene:
            del scene[key]


def _store_build_source(scene, build_file, suffix):
    from uuid import uuid4
    block = bpy.data.texts.new('BBE build source ' + uuid4().hex[:10])
    # The retained package is one ASCII line. Assign it in bulk: Text.write
    # performs editor insertion and gets progressively slower on long lines.
    block.lines[0].body = base64.b64encode(build_file.source_bytes).decode('ascii')
    block.use_fake_user = True  # retain package metadata across .blend saves
    scene['bbe_build_source_text'] = block.name
    scene['bbe_build_source_suffix'] = suffix.lower()


def _restore_build_source(scene):
    name = scene.get('bbe_build_source_text')
    block = bpy.data.texts.get(name) if name else None
    if block is None:
        return None
    try:
        raw = base64.b64decode(block.as_string(), validate=True)
        return interchange.BuildFile.from_bytes(raw, scene['bbe_build_source_suffix'])
    except (KeyError, ValueError) as exc:
        raise ValueError('The source build stored in this .blend is damaged; import the original file again') from exc
# Use the installed manifest for both sidebar and updater version labels.
import tomllib
with open(Path(FILE_PATH) / "blender_manifest.toml", "rb") as _manifest_stream:
    ADDON_VERSION = tomllib.load(_manifest_stream)["version"]


# Setting Support Methods ---
def ShowMessageBox(message="", title="Message Box", icon="INFO"):
    def draw(self, context):
        i18n.localized_layout(self.layout).label(text=message)

    bpy.context.window_manager.popup_menu(draw, title=title, icon=icon)


def get_line_type_from_enum(context):
    return {"POWER": "U_POWERLINE", "TELEPORT": "U_PORTALLINE",
            "BYTEBEAT": "U_BYTEBEATLINE", "SUPPLY":"U_PIPELINE"}[context.scene.nms_main.line_switch]


def cable_choice(settings):
    # Older scenes may contain the retired Pipe (3) or Automatic (4) value.
    value = settings.get("line_switch", 0)
    return value if value in (0, 1, 2, 5) else 0


def set_cable_choice(settings, value):
    settings["line_switch"] = value


# Core Settings Class
def _finish_build_import(context, data, previous_objects):
    from . import import_view
    station_reference.finish_transfer_import(context, data, previous_objects)
    parts = (obj for obj in context.scene.objects
             if obj not in previous_objects and obj.get('ObjectID'))
    import_view.finish(context, parts)


class NMSMain(PropertyGroup):
    material_category: EnumProperty(
        name="Palette",
        description="Choose a family of colour swatches",
        items=_material.CATEGORY_ITEMS,
        get=_material.get_palette_category,
        set=_material.set_palette_category,
    )

    material_switch: EnumProperty(translation_context="BBEExtendedInterface", 
        name="Material Palette",
        description="Decide what type of material to apply",
        items=_material.BAKED_PALETTES_UI,
    )

    line_switch: EnumProperty(translation_context="BBEExtendedInterface", 
        name="line_switch",
        description="Decide what type of cable to build",
        items=[
            ("POWER", "Electrical Wire", "Electrical Wire", 0),
            ("TELEPORT", "Teleport Wire", "Teleport Wire", 1),
            ("BYTEBEAT", "Byte-Beat Cable", "Byte-Beat Cable", 2),
            ("SUPPLY", "Supply Pipe", "Gas and mineral supply connections", 5),
        ],
        get=cable_choice, set=set_cable_choice, default="POWER",
    )

    preset_name: StringProperty(
        name="preset_name", description="The of a preset.", default="", maxlen=1024
    )

    is_workspace_cleaned: BoolProperty(
        name="Is Workspace Cleaned", description="Check if workspace has been cleaned by user", default=False
    )

    room_vis_switch: IntProperty(name="room_vis_switch", default=0)

    color_picker: bpy.props.PointerProperty(
        name="Colour Picker",
        type=bpy.types.Object,
        options={'SKIP_SAVE'},
        description = "Pick an object to use are reference for colouring",
        update = lambda self, context: self.on_color_picked()
    )


    check_export_objects_only: bpy.props.BoolProperty(
        name="Objectsd Only",
        description="Checking this will only export objects when export button is clicked",
        default=False,
    )

    def deserialise_from_data(self, nms_data, start_new_file=True, *, keep_cable_mode=False):
        if start_new_file:
            # Start new file
            self.new_file(keep_cable_mode=keep_cable_mode)

        base_props = bpy.context.scene.nms_base_tool
        base_props.deserialise_from_data(nms_data)

    def serialise(self, get_presets=False, objects_only=False, progress=None,
                  progress_range=(.02, .70), for_save=False, sources=None):
        """Export the data in the blender scene to NMS compatible data.

        This will slot the data into the clip-board so you can easy copy
        and paste data back and forth between the tool.
        """

        from . import corvette_cables
        corvette_cables.flush(bpy.context.scene)
        # Capture Individual Objects
        objects_data = BUILDER.serialise(get_presets=get_presets, progress=progress,
                                         progress_range=progress_range, for_save=for_save, sources=sources)
        if objects_only:
            return objects_data["Objects"]

        base_props = bpy.context.scene.nms_base_tool
        data = base_props.serialise()

        data.update(objects_data)
        return data

    # Import and Export Methods ---
    def import_nms_data(self, clipboard_data=None):
        """Import and build a base based on the contents of user clipboard.

        The clipboard should contain a copy of the base data found in the
        No Man's Sky Save Editor.
        """
        # Read clipboard data.
        if clipboard_data is None:
            clipboard_data = bpy.context.window_manager.clipboard
        try:
            with progress_ui.Activity('Reading clipboard build') as progress:
                progress.update(.1, 'Parsing parts')
                nms_import_data = json.loads(clipboard_data)
                progress.update(1.0, 'Importing models')
        except:
            message = (
                "Could not import base data, are you sure you copied "
                "the data to the clipboard? (Ctrl+C from No Man's Sky Save Editor)"
            )
            ShowMessageBox(message=message, title="Import")
            return

        # Start a new file
        if isinstance(nms_import_data, list):
            nms_import_data = {"Objects": nms_import_data}
        # An Objects-only paste replaces the parts, not the destination build's
        # identity. In particular, keep the Corvette package stored in the
        # .blend so the new parts can still be exported as a .nmsship.
        parts_only = (isinstance(nms_import_data, dict)
                      and 'Objects' in nms_import_data
                      and 'BaseType' not in nms_import_data)
        if parts_only:
            scene = bpy.context.scene
            previous_metadata = scene.nms_base_tool.serialise()
            previous_owner_save = scene.nms_base_tool.metadata_owner_to_save
            previous_owner_reviewed = scene.nms_base_tool.metadata_owner_reviewed
            source_name = scene.get('bbe_build_source_text')
            source_suffix = scene.get('bbe_build_source_suffix')
            source_error = scene.get('bbe_ship_source_error')
        self.deserialise_from_data(nms_import_data, keep_cable_mode=parts_only)
        if parts_only:
            scene.nms_base_tool.deserialise_from_data(previous_metadata)
            scene.nms_base_tool.metadata_owner_to_save = previous_owner_save
            scene.nms_base_tool.metadata_owner_reviewed = previous_owner_reviewed
            source_block = bpy.data.texts.get(source_name) if source_name else None
            if source_block and source_suffix:
                source_block.use_fake_user = True
                scene['bbe_build_source_text'] = source_block.name
                scene['bbe_build_source_suffix'] = source_suffix
            if source_error:
                scene['bbe_ship_source_error'] = source_error
        previous_objects = set(bpy.context.scene.objects)
        builder_v2.deserialise_from_data(nms_import_data)
        _finish_build_import(bpy.context, nms_import_data, previous_objects)
        #BUILDER.deserialise_from_data(nms_import_data)

    def export_nms_data(self, objects_only=False):
        """Generate data and place it into the user's clipboard.

        This generates a flat set of individual base parts for NMS to read.
        All preset information is lost in this process.
        """
        with progress_ui.Activity('Exporting to clipboard') as progress:
            data = self.serialise(objects_only=objects_only, progress=progress,
                                  progress_range=(.02, .82))
            progress.update(.86, 'Encoding clipboard data')
            bpy.context.window_manager.clipboard = json.dumps(data, indent=4)
            progress.update(1.0, 'Clipboard ready')

    def import_build_file(self, file_path, parts_base_type='HomePlanetBase'):
        """Open a standalone build without touching any game save."""
        path = Path(file_path)
        with progress_ui.Activity('Opening build file') as progress:
            progress.update(.1, f'Reading {path.name}')
            build_file = interchange.BuildFile.read(path)
            progress.update(1.0, 'Importing models')
        data = build_file.import_document(parts_base_type, path.stem)
        self.deserialise_from_data(data)
        previous_objects = set(bpy.context.scene.objects)
        builder_v2.deserialise_from_data(data)
        _finish_build_import(bpy.context, data, previous_objects)
        _store_build_source(bpy.context.scene, build_file, path.suffix)
        return len(build_file.objects), build_file.kind

    def export_base_file(self, file_path):
        with progress_ui.Activity('Exporting base file') as progress:
            return self._export_base_file(file_path, progress)

    def _export_base_file(self, file_path, progress):
        data = self.serialise(progress=progress, progress_range=(.02, .76))
        base_type = data.get('BaseType', {}).get('PersistentBaseTypes')
        if base_type == 'PlayerShipBase':
            raise ValueError('Corvettes use Export Ship Package or Export Build JSON')
        if base_type not in interchange.BASE_TYPES:
            raise ValueError('Choose a supported base type in I/O metadata first')
        progress.update(.80, 'Preparing base package')
        source = _restore_build_source(bpy.context.scene)
        if source and source.kind == 'base':
            data = source.with_scene(data)
        data.pop('Presets', None)  # Prefabs are a BBE project feature, not a base-file payload.
        interchange.BuildFile.from_bytes(interchange._encode(data), '.nmsbase')
        progress.update(.92, 'Writing base file')
        interchange.atomic_write(file_path, interchange._encode(data))
        progress.update(1.0, 'Base file ready')
        return len(data['Objects']), base_type

    def export_ship_file(self, file_path, template_path='', use_selected_save=False, warnings=None):
        with progress_ui.Activity('Exporting Corvette package') as progress:
            return self._export_ship_file(file_path, template_path, progress, use_selected_save, warnings)

    def _export_ship_file(self, file_path, template_path, progress, use_selected_save=False, warnings=None):
        data = self.serialise(objects_only=True, progress=progress,
                              progress_range=(.02, .72))
        progress.update(.76, 'Reading ship package metadata')
        from .save_editor import ship_package
        source = (ship_package.selected_save_source(bpy.context) if use_selected_save
                  else _restore_build_source(bpy.context.scene))
        if source is None or source.kind != 'ship':
            if template_path:
                source = interchange.BuildFile.read(template_path)
            else:
                if bpy.context.scene.get('bbe_build_source_suffix') == '.nmsship':
                    raise ValueError('The imported ship metadata is unavailable. Re-import its .nmsship or choose a complete ship template to preserve its inventory and stats.')
                source = ship_package.new_corvette_source()
                if warnings is not None:
                    warnings.append('Used new Corvette defaults for class, inventory, technology and appearance.')
        if source.kind != 'ship':
            raise ValueError('Ship template must be a complete .nmsship package')
        payload = source.ship_bytes(data, bpy.context.scene.nms_base_tool.string_base,
                                    metadata=build_metadata.export_package_metadata(
                                        bpy.context.scene.nms_base_tool, source))
        from .save_editor.ship_repair import cockpit_warning
        if warnings is not None and cockpit_warning(data):
            warnings.append(cockpit_warning(data))
        progress.update(.92, 'Writing Corvette package')
        interchange.atomic_write(file_path, payload)
        progress.update(1.0, 'Corvette package ready')
        return len(data)

    # Save and Load Methods ---
    def save_nms_data(self, file_path):
        """Generate data and place it into a json file.

        This preserves any presets built in scene.

        Args:
            file_path (str): The path to the json file.
        """
        with progress_ui.Activity('Saving BBE project JSON') as progress:
            return self._save_nms_data(file_path, progress)

    def _save_nms_data(self, file_path, progress):
        data = self.serialise(get_presets=True, progress=progress,
                              progress_range=(.02, .75))
        progress.update(.78, 'Preparing project data')
        source = _restore_build_source(bpy.context.scene)
        if source and source.kind == 'base':
            data = source.with_scene(data)
        path = Path(file_path)
        if path.suffix.lower() != '.json':
            path = path.with_suffix('.json')
        progress.update(.91, 'Writing project JSON')
        interchange.atomic_write(path, interchange._encode(data))
        progress.update(1.0, 'Project JSON ready')

    def load_nms_data(self, file_path):
        # First load
        with progress_ui.Activity('Opening BBE project JSON') as progress:
            with open(file_path, "r") as stream:
                try:
                    progress.update(.1, 'Reading project data')
                    save_data = json.load(stream)
                    progress.update(1.0, 'Importing models')
                except BaseException:
                    message = (
                        "Could not load base data, are you sure you chose the "
                        "correct file? (.json)"
                    )
                    ShowMessageBox(message=message, title="Import")
                    return
        # Build from Data
        if isinstance(save_data, list):
            save_data = {"Objects": save_data}
        self.deserialise_from_data(save_data)
        previous_objects = set(bpy.context.scene.objects)
        BUILDER.deserialise_from_data(save_data)
        _finish_build_import(bpy.context, save_data, previous_objects)
        from . import bubble_preview
        bubble_preview.inspect_loaded_tubes(bpy.context.scene)

    def new_file(self, *, keep_cable_mode=False):
        """Clear the current build's objects, helpers, collections and metadata."""
        from . import stages, scene_cleanup
        build_timer.clear_build(bpy.context.scene)
        bpy.context.scene.bbe_optimizer_order.clear()
        bpy.context.scene.pop('bbe_optimizer_order_revision', None)
        from . import base_boundary
        base_boundary.clear(bpy.context.scene)
        from . import viewport_cutaway
        viewport_cutaway.clear_build(bpy.context.scene)

        _clear_build_source(bpy.context.scene)
        stages.prepare_import(bpy.context.scene)

        BUILDER.clear_caches()

        base_props = bpy.context.scene.nms_base_tool
        base_props.new_file()
        base_props.string_base_type = 'HomePlanetBase'
        from . import corvette_cables
        if not keep_cable_mode:
            corvette_cables.start_build(bpy.context.scene)

        station_reference.clear_reference(bpy.context.scene)
        bpy.context.scene.bbe_stage.collection = None
        scene_cleanup.clear(bpy.context.scene)
        bpy.context.scene.nms_save_data.station_key = ""
        bpy.context.scene.nms_save_data.station_transfer_reference = False
        # Reset room vis
        self.room_vis_switch = 0

    def toggle_room_visibility(self):
        """Cycle through room visibilities.

        Note:
            Visibility types are...
                0: Normal
                1: Ghosted
                2: Invisible
        """
        # Increment Room Vis
        if self.room_vis_switch < 2:
            self.room_vis_switch += 1
        else:
            self.room_vis_switch = 0

        # Set Shading.
        if self.room_vis_switch in [0, 1, 2]:
            bpy.context.space_data.shading.type = "SOLID"
            bpy.context.scene.render.engine = "BLENDER_EEVEE_NEXT"

        # Set Hide
        hidden = True
        if self.room_vis_switch in [0, 1]:
            hidden = False

        # Transparency.
        show_transparent = False
        if self.room_vis_switch in [1]:
            show_transparent = True

        # Hide Select.
        hide_select = False
        if self.room_vis_switch in [1]:
            hide_select = True

        # Iterate materials for transparency.
        # NOTE: Seems in 2.8 you can't set per object alpha toggling anymore :/
        for material in bpy.data.materials:
            if "transparent" in material.name:
                material.diffuse_color[3] = 0.07 if show_transparent else 1.0

        # Iterate object for selection.
        for ob in bpy.data.objects:
            if "ObjectID" in ob:
                if ob["ObjectID"] in GHOSTED_ITEMS:
                    is_preset = ob.get("belongs_to_preset", False)
                    # Normal
                    ob.hide_viewport = hidden
                    # ob.show_transparent = show_transparent
                    if not is_preset:
                        ob.hide_select = hide_select
                    ob.select_set(False)




    def apply_colour(self, colour_index=0, material=0):
        """Gives an item a new colour."""
        selected_objects = preset.colour_targets(bpy.context.selected_objects)
        if not selected_objects:
            ShowMessageBox(
                message="Make sure you have an item selected.", title="Apply Colour"
            )
            return {"FINISHED"}

        # A NMScribe White Border stroke is two overlapping native decals.
        # Painting just one leaves the other white over the same artwork and
        # makes the new colour appear to have done nothing. Treat this pair as
        # one stroke while keeping both real parts and their export records.
        trial_roots = {obj.parent for obj in selected_objects
                       if obj.parent and obj.parent.get("nms_decal_trial_root")
                       and obj.get("nms_text_owner") == obj.parent.get("nms_text_owner")}
        for root in trial_roots:
            for obj in root.children:
                if (obj.get("ObjectID") == "BUILDDECAL2"
                        and obj.get("nms_text_owner") == root.get("nms_text_owner")
                        and obj not in selected_objects):
                    selected_objects.append(obj)

        # Apply Colour Material.
        maeterial_index = int(material.split("_")[0])

        # A high res part is repainted in place, all of them in one pass - its
        # colour is four object properties, so it never needs a mesh of its own
        # and goes on sharing the one datablock for its ObjectID no matter how
        # many colours are on screen. Only the flat material fbx proxies still
        # need a copy per colour, which is what the ObjectID cache below is for.
        _materials_v2.recolour(
            [obj for obj in selected_objects if _materials_v2.is_high_res(obj)],
            colour_index=int(colour_index),
            material_index=int(maeterial_index),
        )

        painted_meshes = {}
        for obj in selected_objects:
            if "ObjectID" in obj and not _materials_v2.is_high_res(obj):
                # Share only copies of the same source mesh and packed colour.
                # Each placement still needs its own viewport colour/labels;
                # those properties do not live on the shared mesh.
                new_userdata = _userdata.update_colour_material(
                    int(obj.get("UserData", 0)),
                    colour_index=int(colour_index),
                    material_index=maeterial_index,
                )
                key = (obj.data.as_pointer(), new_userdata)
                if key not in painted_meshes:
                    obj.data = obj.data.copy()
                    painted_meshes[key] = obj.data
                else:
                    obj.data = painted_meshes[key]
                _material.assign_material(obj, int(colour_index), maeterial_index)

        for obj in selected_objects:
            # detect if object is nms curve
            if curve_links.has_followers(obj) and curve.is_bezier_or_nurbs_path(obj):
                for child_obj in bpy.context.scene.objects:
                    if curve_links.parent_name(child_obj) == obj.name:
                        _material.assign_material(child_obj, int(colour_index), int(maeterial_index))
                        obj["dup_UserData"] = child_obj["UserData"]
            elif "GroupID" in obj:
                _material.assign_material(obj, int(colour_index), int(maeterial_index))
        # Refresh the viewport.
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()

    def apply_default_colour(self):
        """Gives an item a new colour."""
        selected_objects = preset.colour_targets(bpy.context.selected_objects)
        if not selected_objects:
            ShowMessageBox(
                message="Make sure you have an item selected.", title="Apply Colour"
            )
            return {"FINISHED"}

        # Keep unselected prefab copies independent in the simple-model path.
        default_meshes = {}
        # Apply Colour Material.
        for obj in selected_objects:
            if "GroupID" in obj:
                if not group.Group.restore_cached_colours(obj, BUILDER):
                    raise RuntimeError("Could not restore the group's cached colours")
                continue
            if "ObjectID" not in obj:
                continue
            index = 0
            # Figure out default index.
            object_id = obj["ObjectID"]
            if object_id:
                parent_folder = BUILDER.get_obj_parent_folder(object_id)
                if parent_folder:
                    if parent_folder == "alloy_structures":
                        index = 37
                    elif parent_folder == "timber_structures":
                        index = 45
                    elif parent_folder == "stone_structures":
                        index = 23
            if not _materials_v2.is_high_res(obj) and hasattr(obj.data, 'materials'):
                key = (obj.data.as_pointer(), index)
                if key not in default_meshes:
                    default_meshes[key] = obj.data.copy()
                obj.data = default_meshes[key]
            _material.assign_default_material(obj, index=index)

        # Refresh the viewport.
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()

    # update materials of selected objects depending on material picked using picker
    def on_color_picked(self):
        target_object = self.color_picker
        if target_object is None:
            return

        # extract user_data from target according to type of object
        target_userdata = None
        if "UserData" in target_object:
            target_userdata = target_object["UserData"]
        elif curve_links.has_followers(target_object):
            target_userdata = target_object["dup_UserData"]

        unique_keys = {}
        selected_objects = preset.colour_targets(bpy.context.selected_objects)

        # High res parts take the picked UserData straight onto the object and
        # keep the mesh they already share. Everything else is a flat material
        # proxy, so one object per ObjectID gets its own copy and the rest of
        # that id point at it - they all end up on the same UserData here, so
        # ObjectID alone is enough to key the cache.
        _materials_v2.recolour_from_user_data(
            [obj for obj in selected_objects if _materials_v2.is_high_res(obj)],
            target_userdata,
        )

        for obj in selected_objects:
            if "ObjectID" not in obj or _materials_v2.is_high_res(obj):
                continue
            obj_id = obj["ObjectID"]
            if obj_id not in unique_keys:
                obj.data = obj.data.copy()
                _material.restore_material(obj, target_userdata)
                unique_keys[obj_id] = obj

        if target_userdata is not None:

            for obj in selected_objects:
                if curve_links.has_followers(obj) and curve.is_bezier_or_nurbs_path(obj):
                    curve.apply_color(obj, target_userdata)
                elif "ObjectID" in obj and not _materials_v2.is_high_res(obj):
                    obj_id = obj["ObjectID"]
                    key = unique_keys.get(obj_id, None)
                    if key is not None:
                        obj.data = key.data
                        _material.restore_material(obj, target_userdata)
                    else:
                        _material.restore_material(obj, target_userdata)

        # The extension can be disabled before this next-tick callback runs.
        # Never retain its PropertyGroup RNA wrapper across that boundary:
        # dereferencing the removed type can crash Blender, not just raise.
        owner_name = self.id_data.name
        owner_pointer = self.id_data.as_pointer()
        picker_pointer = self.as_pointer()
        def clear_picker():
            if not hasattr(bpy.types.Scene, 'nms_main'):
                return None
            owner = bpy.data.scenes.get(owner_name)
            if owner is not None and owner.as_pointer() == owner_pointer:
                current = owner.nms_main
                if current.as_pointer() == picker_pointer:
                    current.color_picker = None
            return None

        # clear color picker value after operator execution finishes so that blender doesnt fire a warning popup
        bpy.app.timers.register(clear_picker, first_interval=0.0)


# UI ---

# File Buttons Panel ---
class NMS_PT_hero_panel(Panel):
    bl_idname = "NMS_PT_hero_panel"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "BBE"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_context = "objectmode"

    @classmethod
    def poll(self, context):
        return True

    def draw_header_preset(self, context):
        row = i18n.localized_layout(self.layout).row()
        row.alignment = 'RIGHT'
        row.label(text='V' + ADDON_VERSION)

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'proxies')

    def draw(self, context):
        from . import sidebar_builder
        if sidebar_builder.draw_inline(self, context, 'proxies', draw_home_controls):
            return
        layout = i18n.localized_layout(self.layout)
        icons.draw_sidebar_brand(layout, context)
        draw_home_controls(layout, context)


def draw_home_controls(layout, context, *, compact=False):
    from .tools_menu import base_builder_menu_presentation as presentation

    draw_home_links(layout)
    layout.popover(panel='VIEW3D_PT_bbe_themes', text='Themes', icon='COLOR')
    presentation.draw_proxy_controls(layout, context)
    presentation.draw_quick_access(layout, context, compact=compact)
    draw_home_workspace(layout, context)


def draw_home_links(layout):
    pcoll = icons.get_icons_pscroll()
    pateron_icon = pcoll["patreon"]
    discord_icon = pcoll["discord"]
    steam_icon = pcoll["steam"]
    online_icon = pcoll["online"]


    community_row = layout.row(align=True)
    communuity_box = community_row.box()
    third_column = communuity_box.column(align=True)
    third_column.label(text="Community")
    third_column.operator("object.nms_visit_guides", icon_value = online_icon.icon_id)
    third_column.operator("object.nms_visit_community", icon_value = discord_icon.icon_id)

    support_box = community_row.box()
    fourth_column = support_box.column(align = True)
    fourth_column.label(text = "Support DjMonkey")
    fourth_column.operator("object.nms_visit_patreon", text = "Patreon", icon_value = pateron_icon.icon_id)
    fourth_column.operator("object.nms_visit_steam_games", text = "Steam Games", icon_value = steam_icon.icon_id)


def draw_home_workspace(layout, context):
    from . import simple_workspace
    label = 'Restore Blender Workspace' if simple_workspace.is_simple(context) else 'Simplify Blender Workspace'
    layout.operator('object.nms_cleanup_workspace', text=label, **icons.ui_icon('WORKSPACE'))
    footer = layout.row(align=True)
    footer.operator('object.nms_workspace_settings', text='Workspace Settings', **icons.ui_icon('SETTINGS'))
    help_button = footer.row(align=True)
    help_button.alignment = 'RIGHT'
    help_button.operator('bbe.find_guide', text='', icon='QUESTION')


# File Buttons Panel ---
class NMS_PT_project_recovery_panel(Panel):
    bl_idname = 'NMS_PT_project_recovery_panel'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Project Recovery'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'No Mans Sky Base Builder'
    bl_context = 'objectmode'
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'recovery')
        icons.draw_panel_icon(i18n.localized_layout(self.layout), 'recovery')

    def draw(self, context):
        from . import sidebar_builder
        if sidebar_builder.draw_inline(self, context, 'recovery'):
            return
        project_recovery.draw_controls(i18n.localized_layout(self.layout), context, boxed=False)


class NMS_PT_file_buttons_panel(Panel):
    bl_idname = "NMS_PT_file_buttons_panel"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Import/Export'
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_options = {'DEFAULT_CLOSED'}
    bl_context = "objectmode"

    @classmethod
    def poll(self, context):
        return True

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'io')
        icons.draw_panel_icon(i18n.localized_layout(self.layout), 'io')

    def draw(self, context):
        from . import sidebar_builder
        if sidebar_builder.draw_inline(self, context, 'io'):
            return
        from .tools_menu.base_builder_menu_presentation import draw_build_files
        draw_build_files(i18n.localized_layout(self.layout), context)


class NMS_PT_station_transfer_reference(Panel):
    bl_idname = "NMS_PT_station_transfer_reference"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Station Reference"
    bl_parent_id = "NMS_PT_file_buttons_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        manager = context.scene.nms_save_data
        return bool(manager.station_transfer_reference and manager.station_key
                    and any(c.get(station_reference.TAG) for c in context.scene.collection.children))

    def draw(self, context):
        station_reference.draw(i18n.localized_layout(self.layout), context)


# Colour Panel ---
class NMS_PT_colour_panel(Panel):
    bl_idname = "NMS_PT_colour_panel"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Colour & Materials'
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_context = "objectmode"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(self, context):
        return True

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'color')
        icons.draw_panel_icon(i18n.localized_layout(self.layout), 'color')

    def draw(self, context):
        from . import sidebar_builder
        if not sidebar_builder.draw_inline(self, context, 'color'):
            draw_colour_palette(i18n.localized_layout(self.layout), context)


_palette_selection = None


def selected_colour_row(context):
    obj = context.view_layer.objects.active if context.view_layer else None
    if obj is None or not obj.select_get():
        return None
    value = obj.get('UserData', obj.get('dup_UserData'))
    if value is None:
        return None
    try:
        colour, material = _userdata.get_colour(int(value)), _userdata.get_material(int(value))
    except (ValueError, TypeError):
        return None
    return _material.palette_row(colour, material)


def sync_selected_palette(context):
    # Palette selection is UI state. Never call the eyedropper's paint callback.
    global _palette_selection
    obj = context.view_layer.objects.active if context.view_layer else None
    key = (context.scene.as_pointer(), obj.as_pointer(), obj.get('UserData', obj.get('dup_UserData'))) if obj and obj.select_get() else None
    if key == _palette_selection:
        return
    _palette_selection = key
    row = selected_colour_row(context)
    if row is not None:
        context.scene.nms_main.material_switch = f'{row[4]}_{row[2]}'


def _colour_icon(key):
    global _colour_files
    previews = preview_collections.get("main")
    if previews is None:
        return None
    if key not in previews:
        if _colour_files is None:
            directory = Path(FILE_PATH) / 'images' / 'colours'
            with os.scandir(directory) as files:
                _colour_files = {Path(entry.name).stem: entry.path for entry in files if entry.is_file()}
        path = _colour_files.get(key)
        if path is None:
            return None
        previews.load(key, path, 'IMAGE')
    return previews[key]


def draw_material_finishes(layout, settings):
    category = _material.palette_category(settings)
    palettes = _material.CATEGORY_PALETTES[category]
    if len(palettes) < 2:
        return
    row = layout.row(align=True)
    row.alignment = 'LEFT'
    icons = _material.FINISH_ICONS.get(category, ())
    for palette in palettes:
        index = int(palette.partition("_")[0])
        name = palette.partition(" - ")[2]
        icon = _colour_icon(icons[index]) if index < len(icons) else None
        op = row.operator("bbe.choose_material_finish", text="" if icon else name,
                          icon_value=icon.icon_id if icon else 0,
                          depress=palette == settings.material_switch)
        op.palette = palette
    row.label(text=settings.material_switch.partition(" - ")[2])


def draw_colour_palette(layout, context, *, horizontal=False):
    """Share the same palette controls between the sidebar and tool header."""
    nms_tool = context.scene.nms_main
    selected = selected_colour_row(context)
    colours = _material.get_colours_from_palette(nms_tool.material_switch)
    pcoll = preview_collections.get("main")
    from .save_editor.function_help import corner_help
    if selected is not None:
        current_icon = _colour_icon(os.path.splitext(selected[9])[0])
        current = layout.row(align=True)
        current.label(text=f'Current: {selected[5]}', icon_value=current_icon.icon_id if current_icon else 0)
        current.label(text=selected[2])
        corner_help(current, 'COLOUR')
    if horizontal:
        colour_area = layout.row(align=True)
        palette = colour_area.row(align=True)
        palette.ui_units_x = 8
        palette.prop(nms_tool, "material_category", text="")
        draw_material_finishes(colour_area, nms_tool)
        grid = colour_area.row(align=True)
        grid.scale_x = 1.0
    else:
        colour_area = layout.box().column(align=False)
        header = colour_area.row(align=True)
        header.prop(nms_tool, "material_category", text="Palette")
        if selected is None:
            corner_help(header, 'COLOUR')
        draw_material_finishes(colour_area, nms_tool)
        colour_area.separator()
        grid = colour_area.grid_flow(columns=12, even_columns=True, align=True)
        grid.scale_x = 0.6
        grid.scale_y = 1.0

    if pcoll is None:
        return
    for row in colours:
        index, name, thumb = row[3], row[5], row[9]
        colour_icon = _colour_icon(os.path.splitext(thumb)[0])
        op = grid.operator(
            "object.nms_apply_colour", text="",
            icon_value=colour_icon.icon_id if colour_icon else 0,
            depress=selected is not None and row[3:5] == selected[3:5],
        )
        op.colour_index = int(index)
        op.colour_name = name
    picker = grid.row(align=True)
    if horizontal:
        picker.ui_units_x = 1.5
    picker.prop(nms_tool, "color_picker", icon="BLANK1", text="")


# Colour Panel ---
class NMS_PT_logic_panel(Panel):
    bl_idname = "NMS_PT_logic_panel"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Cables & Logic'
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_context = "objectmode"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(self, context):
        return True

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'cables')
        icons.draw_panel_icon(i18n.localized_layout(self.layout), 'cables')

    def draw(self, context):
        from . import sidebar_builder
        if sidebar_builder.draw_inline(self, context, 'cables'):
            return
        layout = i18n.localized_layout(self.layout)
        scene = context.scene
        nms_tool = scene.nms_main
        layout = i18n.localized_layout(self.layout)

        box = layout.box()
        col = box.column(align = True)
        enum_row = col.row(align = True)
        from .save_editor.function_help import corner_help
        enum_row.prop(nms_tool, "line_switch", text = "Cable")
        corner_help(enum_row, 'LOGIC')
        from . import corvette_cables
        corvette_cables.draw_mode(col, context)

        col.operator_context = 'INVOKE_DEFAULT'
        place = col.operator('bbe.start_cable_connection', text='Place Cables', icon='CURVE_PATH')
        place.kind = get_line_type_from_enum(context)
        place.repeat_placement = True
        from . import cable_connections
        cable = context.active_object
        if cable and cable.get('ObjectID') == cable_connections.BYTEBEAT:
            width_row = col.row()
            width_row.enabled = cable_connections.free_bytebeat(cable)
            width_row.prop(cable, 'bbe_bytebeat_width', text='ByteBeat Thickness')
        col.separator()
        col.label(text="Operations")
        row = col.row(align=True)
        point_row = row.row(align=True)
        point_row.enabled = nms_tool.line_switch != 'TELEPORT'
        point_row.operator("object.nms_point", **icons.ui_icon("EMPTY_DATA"))
        row.operator("object.nms_connect", **icons.ui_icon("PARTICLES"))
        row = col.row(align=True)
        row.operator("object.nms_divide", **icons.ui_icon("LINCURVE"))
        row.operator("object.nms_split", **icons.ui_icon("MOD_PHYSICS"))
        col.separator()
        col.operator('bbe.repair_srt_connections', icon='FILE_REFRESH')

        logic_col= box.column(align = True)
        logic_col.operator_context = 'INVOKE_DEFAULT'
        logic_col.operator('bbe.circuit_library', icon='NODETREE')
        logic_col.label(text="Logic")
        logic_row_1 = logic_col.row(align = True)
        logic_row_1.operator("object.nms_logic_button")
        logic_row_1.operator("object.nms_logic_wall_switch")
        logic_row_1.operator("object.nms_logic_prox_switch")
        logic_row_1.operator("object.nms_logic_inv_switch")
        logic_row_1.operator("object.nms_logic_auto_switch")
        logic_row_1.operator("object.nms_logic_floor_switch")
        logic_row_1.operator("object.nms_logic_beat_switch")


# Build Panel ---
class NMS_PT_build_panel(Panel):
    bl_idname = "NMS_PT_build_panel"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Prefabs'
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "No Mans Sky Base Builder"
    bl_context = "objectmode"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(self, context):
        return True

    def draw_header(self, context):
        from . import sidebar_builder
        sidebar_builder.begin_header(self, context, 'parts')
        icons.draw_panel_icon(i18n.localized_layout(self.layout), 'parts')

    def draw(self, context):
        from . import sidebar_builder
        if sidebar_builder.draw_inline(self, context, 'parts'):
            return
        layout = i18n.localized_layout(self.layout)
        scene = context.scene
        nms_tool = scene.nms_main

        build_column = layout.column(align = True)
        main_col = build_column.box().column(align = True)

        presets_box = main_col.column(align = True)
        from .save_editor.function_help import corner_help
        heading = presets_box.row(align=True)
        heading.label(text = "Prefabs")
        corner_help(heading, 'PREFABS')
        preset_row = presets_box.row(align = True)
        preset_row.operator("object.nms_save_as_preset", **icons.ui_icon("SCENE_DATA"))
        preset_row.operator("object.nms_split_preset", **icons.ui_icon("MOD_EXPLODE"))
        row = presets_box.row(align=True)
        row.operator("object.nms_get_more_presets", **icons.ui_icon("WORLD_DATA"))
        row.operator("object.nms_open_preset_folder", **icons.ui_icon("FILE_FOLDER"))

        presets_v2_col = main_col
        presets_v2_col.label(text = "Grouping")
        presets_v2_row = presets_v2_col.row(align = True)
        presets_v2_row.operator("object.nms_group_objects", text = "Group", **icons.ui_icon("OUTLINER_OB_POINTCLOUD") )
        presets_v2_row.operator("object.nms_ungroup_objects", text = "Ungroup",  **icons.ui_icon("OUTLINER_DATA_POINTCLOUD"))


        community_prefabs.draw(layout, context)
        catalogue = layout.box()
        heading = catalogue.row(align=True)
        heading.label(text="Local Prefab Library")
        heading.operator("object.nms_refresh_prefabs", text="", **icons.ui_icon("FILE_REFRESH"))
        catalogue.prop(context.preferences.addons[ADDON_ID].preferences, "bbe_prefab_previews", toggle=True)
        wm = context.window_manager
        if wm.bbe_prefabs:
            catalogue.template_list("NMS_UL_actions_list", "prefabs", wm,
                                    "bbe_prefabs", wm, "bbe_prefab_index", rows=6)
        else:
            catalogue.label(text="No prefabs found")


class NMS_UL_actions_list(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        self.use_filter_show = True
        if item.title:
            layout.label(text=item.title)
        elif item.description:
            row = layout.row(align=True)
            from . import prefab_thumbnails
            preview = prefab_thumbnails.get(item.description)
            place = row.operator("object.list_build_operator", text=item.description,
                                 icon_value=preview.icon_id if preview else 0)
            place.part_id = item.description
            place.prefab_only = True
            place.tooltip = "Place this prefab in the scene."
            row.operator("object.list_edit_operator", text="", **icons.ui_icon("GREASEPENCIL")).part_id = item.description
            row.operator("object.list_delete_operator", text="", **icons.ui_icon("TRASH")).part_id = item.description


class PartCollection(bpy.types.PropertyGroup):
    title: bpy.props.StringProperty()
    description: bpy.props.StringProperty()


def refresh_prefab_catalogue():
    """Cache folder contents outside draw callbacks and scene undo data."""
    from . import prefab_thumbnails
    entries = []
    paths = {}
    try:
        # Scan once, rather than rescanning the folder for every visible row.
        grouped = {}
        paths = preset.Preset.get_presets()
        for name, filename in paths.items():
            parent = Path(filename).parent
            category = ("Uncategorized Prefabs" if parent == Path(preset.Preset.PRESET_PATH)
                        else parent.name.replace("_", " "))
            grouped.setdefault(category, []).append(name)
        for category, names in sorted(grouped.items(), key=lambda pair: pair[0].casefold()):
            entries.append((category, ""))
            entries.extend(("", name) for name in sorted(names, key=str.casefold))
    except OSError as exc:
        print("BBE: unable to read prefab catalogue:", exc)
    prefab_thumbnails.set_library(paths)
    from .utils.asset_browser_utils import build_presets_data
    AssetBrowser.presets_data = build_presets_data(paths)
    AssetBrowser.view_revision += 1
    for wm in bpy.data.window_managers:
        wm.bbe_prefabs.clear()
        for title, description in entries:
            item = wm.bbe_prefabs.add()
            item.title, item.description = title, description
            item.name = description or title
        wm.bbe_prefab_index = min(wm.bbe_prefab_index, max(0, len(entries) - 1))
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


def _refresh_prefab_catalogue_deferred():
    if not undo_guard.history_ready():
        return 0.5
    refresh_prefab_catalogue()
    return None


@persistent
def schedule_prefab_catalogue(_=None):
    if not bpy.app.timers.is_registered(_refresh_prefab_catalogue_deferred):
        bpy.app.timers.register(_refresh_prefab_catalogue_deferred, first_interval=0.1)


class RefreshPrefabCatalogue(bpy.types.Operator):
    """Reload the prefab catalogue from the prefab folder"""
    bl_idname = "object.nms_refresh_prefabs"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Refresh Prefab Catalogue"

    def execute(self, context):
        refresh_prefab_catalogue()
        return {'FINISHED'}


# Operators ---
# File Operators ---
from . import circuit_library
from .build_update import ChooseUpdate, PreviewUpdate


class NewFile(bpy.types.Operator):
    bl_idname = "object.nms_new_file"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Clear Build Scene..."
    bl_description = "Clear objects and collections from this build scene, keeping the workspace and Asset Browser"
    bl_options = {"REGISTER", "INTERNAL", "UNDO", "UNDO_GROUPED"}

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.new_file(keep_cable_mode=True)
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class SaveData(bpy.types.Operator):
    bl_idname = "object.nms_save_data"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Save BBE Project JSON..."
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.save_nms_data(self.filepath)
        return {"FINISHED"}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}


class LoadData(bpy.types.Operator):
    bl_idname = "object.nms_load_data"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Open BBE Project JSON..."
    bl_options = {"UNDO", "REGISTER"}
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.load_nms_data(self.filepath)
        return {"FINISHED"}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}


class ImportBuildFile(bpy.types.Operator):
    bl_idname = 'bbe.import_build_file'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Import Build from File...'
    bl_description = 'Open a Corvette package, base file, prefab, or JSON/TXT build in this Blender scene'
    bl_options = {'REGISTER', 'UNDO'}
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(
        default='*.nmsship;*.nmsbase;*.nmsprefab;*.json;*.txt', options={'HIDDEN'})
    parts_base_type: bpy.props.EnumProperty(translation_context="BBEExtendedInterface", 
        name='Fallback build type',
        description='Type to use when base-type metadata is missing, blank, or unsupported',
        items=[('HomePlanetBase', 'Planet Base', ''),
               ('PlayerShipBase', 'Corvette', ''),
               ('FreighterBase', 'Freighter Base', ''),
               ('PlayerSpaceBase', 'Space Base', ''),
               ('PlayerSpaceStationBase', 'Station Base', '')],
        default='HomePlanetBase')

    def draw(self, context):
        i18n.localized_layout(self.layout).prop(self, 'parts_base_type')

    def execute(self, context):
        try:
            count, kind = context.scene.nms_main.import_build_file(self.filepath, self.parts_base_type)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report_error(self, {'ERROR'}, f'Could not import build: {exc}')
            return {'CANCELLED'}
        label = {'parts': 'build', 'base': 'base', 'ship': 'Corvette'}[kind]
        self.report({'INFO'}, f'Imported {count} {label} parts; no game save changed')
        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


class ExportBaseFile(bpy.types.Operator):
    bl_idname = 'bbe.export_base_file'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Export Base File (.nmsbase)...'
    bl_description = 'Save the current planet, freighter, space, or station base as a standalone file'
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(default='*.nmsbase', options={'HIDDEN'})

    def execute(self, context):
        path = str(Path(self.filepath).with_suffix('.nmsbase'))
        try:
            count, base_type = context.scene.nms_main.export_base_file(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report_error(self, {'ERROR'}, f'Could not export base: {exc}')
            return {'CANCELLED'}
        self.report({'INFO'}, f'Exported {count} {base_type} parts to {path}')
        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


class ExportShipFile(bpy.types.Operator):
    bl_idname = 'bbe.export_ship_file'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Export Corvette Package (.nmsship)...'
    bl_description = 'Save current parts as .nmsship; retain imported ship metadata, choose a saved ship or template, or use new Corvette defaults'
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filename_ext = '.nmsship'
    template_path: bpy.props.StringProperty(
        name='Ship package template', subtype='FILE_PATH',
        description='Optional: copy class, inventory, technology and appearance from a complete .nmsship; leave empty for new Corvette defaults')
    filter_glob: bpy.props.StringProperty(default='*.nmsship', options={'HIDDEN'})
    use_selected_save: bpy.props.BoolProperty(name='Use selected save Corvette', default=False,
        description='Use class, inventory, technology and appearance from the Corvette selected in I/O; export current Blender parts')

    def check(self, context):
        if not self.filepath:
            return False
        path = str(Path(self.filepath).with_suffix('.nmsship'))
        changed = path != self.filepath
        self.filepath = path
        return changed

    def draw(self, context):
        source = context.scene.get('bbe_build_source_suffix')
        source_text = bpy.data.texts.get(context.scene.get('bbe_build_source_text', ''))
        if context.scene.nms_base_tool.string_base_type != 'PlayerShipBase':
            i18n.localized_layout(self.layout).label(text='This export creates a Corvette package from your scene parts.', icon='INFO')
        if source != '.nmsship' or source_text is None:
            i18n.localized_layout(self.layout).prop(self, 'use_selected_save')
            if self.use_selected_save:
                selected = context.scene.nms_save_data.get_current_base_identifiers()
                if selected and selected.base_type == 'PlayerShipBase' and type(selected.user_data) is int and 0 <= selected.user_data < 12:
                    i18n.localized_layout(self.layout).label(text=f'{selected.save_context} / Ship slot {selected.user_data + 1}: {selected.base_name}')
                    i18n.localized_layout(self.layout).label(text='Exports current Blender parts with this saved ship’s stats and inventory.')
                else:
                    i18n.localized_layout(self.layout).label(text='Select the original Corvette in I/O first.', icon='ERROR')
            else:
                if source == '.nmsship':
                    i18n.localized_layout(self.layout).label(text='Imported ship metadata is missing.', icon='ERROR')
                    i18n.localized_layout(self.layout).label(text='Choose a saved Corvette or a complete template.')
                else:
                    i18n.localized_layout(self.layout).label(text='Empty template uses new Corvette defaults.')
                    i18n.localized_layout(self.layout).label(text='No cockpit or template parts are added.')
                i18n.localized_layout(self.layout).prop(self, 'template_path')
        else:
            i18n.localized_layout(self.layout).label(text='Class, inventory and appearance come from imported ship.')

    def execute(self, context):
        path = str(Path(self.filepath).with_suffix('.nmsship'))
        try:
            warnings = []
            count = context.scene.nms_main.export_ship_file(path, self.template_path, self.use_selected_save, warnings)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report_error(self, {'ERROR'}, f'Could not export Corvette: {exc}')
            return {'CANCELLED'}
        self.report({'WARNING'} if warnings else {'INFO'}, f'Exported {count} Corvette parts to {path}' + (' — ' + ' '.join(warnings) if warnings else ''))
        return {'FINISHED'}

    def invoke(self, context, event):
        self.use_selected_save = False
        if context.scene.get('bbe_build_source_suffix') != '.nmsship':
            selected = context.scene.nms_save_data.get_current_base_identifiers()
            self.use_selected_save = bool(
                selected and selected.base_type == 'PlayerShipBase'
                and type(selected.user_data) is int and 0 <= selected.user_data < 12)
        name = context.scene.nms_base_tool.string_base.strip()
        if not name:
            name = Path(bpy.data.filepath).stem if bpy.data.filepath else 'Corvette'
        filename = bpy.path.clean_name(name) + '.nmsship'
        self.filepath = str(Path(bpy.data.filepath).parent / filename) if bpy.data.filepath else filename
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


class ImportData(bpy.types.Operator):
    bl_idname = "object.nms_import_nms_data"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Import from Clipboard"
    bl_description = "Import a copied build or replace the current build parts with a copied Objects array"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.import_nms_data()
        return {"FINISHED"}


class ExportData(bpy.types.Operator):
    bl_idname = "object.nms_export_nms_data"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Copy All to Clipboard"

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.export_nms_data(objects_only=False)
        return {"FINISHED"}


class ExportObjectsData(bpy.types.Operator):
    bl_idname = "object.nms_export_nms_data_objects"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Copy Objects to Clipboard"
    bl_description = "Copy the current build's objects as a No Man's Sky Objects array for pasting into a save editor"

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.export_nms_data(objects_only=True)
        return {"FINISHED"}


class SwitchWorkspace(bpy.types.Operator):
    """Switch to a simpler workspace"""
    bl_idname = "object.nms_cleanup_workspace"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Switch workspace"

    def execute(self, context):
        from . import simple_workspace
        try: simple_workspace.toggle(context, 'BBE')
        except (ValueError, RuntimeError) as err:
            self.report({'ERROR'}, str(err));return {'CANCELLED'}
        return {"FINISHED"}

class SaveAsPreset(bpy.types.Operator):
    """Save the current scene contents as a new Prefab"""

    bl_idname = "object.nms_save_as_preset"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Save As Prefab"
    preset_name: bpy.props.StringProperty(name="Prefab Name")

    def execute(self, context):
        # Save Preset.
        BUILDER.save_preset_to_file(self.preset_name)
        # Refresh Preset List.
        scene = context.scene
        nms_tool = scene.nms_main
        refresh_prefab_catalogue()
        # Reset string variable.
        self.preset_name = ""
        return {"FINISHED"}

    def invoke(self, context, event):
        wm = context.window_manager
        return wm.invoke_props_dialog(self)


class LoadFancyUI(bpy.types.Operator):
    """Launch the standalone asset browser."""

    bl_idname = "object.nms_launch_asset_browser"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Launch Asset Browser..."

    def execute(self, context):
        from .asset_browser import check_dependencies

        valid = check_dependencies.check_dependencies()
        if not valid:
            ShowMessageBox(
                message="Could not load Asset Browser. See Window > Toggle System Console for detials.",
                title="Asset Browser",
            )
            return {"FINISHED"}
        from .asset_browser import main as asset_browser_main

        asset_browser_main.load()
        return {"FINISHED"}


class PresetsMenu(bpy.types.Menu):
    bl_idname = "OBJECT_MT_nms_get_more_presets_menu"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Get More Prefabs..."

    def draw(self, context):
        layout = i18n.localized_layout(self.layout)
        from .save_editor.function_help import corner_help
        corner_help(layout, 'PREFABS')
        layout.operator("object.nms_visit_prefab_community")
        layout.operator("object.nms_visit_github")


class GetMorePresets(bpy.types.Operator):
    """Load the No Man's Sky Prefabs web page to find more community prefabs."""

    bl_idname = "object.nms_get_more_presets"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Get More Prefabs..."

    def execute(self, context):
        # Load web page.
        bpy.ops.wm.call_menu(name=PresetsMenu.bl_idname)
        return {"FINISHED"}


class VisitDiscord(bpy.types.Operator):
    """Launch the community discord URL."""

    bl_idname = "object.nms_visit_community"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Discord"

    def execute(self, context):
        # Load web page.
        webbrowser.open_new("https://discord.gg/kpGVRKPn5W")
        return {"FINISHED"}


class VisitGuides(bpy.types.Operator):
    """Launch the dedicated online guides."""

    bl_idname = "object.nms_visit_guides"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Online Guides"

    def execute(self, context):
        # Load web page.
        webbrowser.open_new(
            "https://djmonkey.uk/no-mans-sky-base-builder-blender/guides/"
        )
        return {"FINISHED"}


class VisitPatreon(bpy.types.Operator):
    """Open the Patreon page."""

    bl_idname = "object.nms_visit_patreon"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Patreon"

    def execute(self, context):
        webbrowser.open_new("https://www.patreon.com/cw/djmonkeyuk/")
        return {"FINISHED"}


class VisitSteamGames(bpy.types.Operator):
    """Open DjMonkey's Steam developer page."""

    bl_idname = "object.nms_visit_steam_games"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Wishlist/Buy my Steam games"

    def execute(self, context):
        webbrowser.open_new("https://store.steampowered.com/developer/djmonkey")
        return {"FINISHED"}


class VisitPrefabDiscord(bpy.types.Operator):
    """Launch the community discord URL."""

    bl_idname = "object.nms_visit_prefab_community"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "from the Community Discord..."

    def execute(self, context):
        # Load web page.
        webbrowser.open_new("https://discord.gg/EqCXaFcd7Y")
        return {"FINISHED"}


class VisitGitHubRepo(bpy.types.Operator):
    """Launch the GitHub Repo URL."""

    bl_idname = "object.nms_visit_github"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "from the GitHub Repository..."

    def execute(self, context):
        # Load web page.
        webbrowser.open_new("https://djmonkeyuk.github.io/nms-base-builder-presets/")
        return {"FINISHED"}


class OpenPresetFolder(bpy.types.Operator):
    """Open the folder containing your prefabs."""

    bl_idname = "object.nms_open_preset_folder"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Open Prefab Folder"

    def execute(self, context):
        # Open the preset folder with the system's default file manager.
        if hasattr(os, "startfile"):
            # Windows
            os.startfile(PRESET_PATH)
        elif sys.platform == "darwin":
            # macOS
            subprocess.Popen(["open", PRESET_PATH])
        else:
            # Linux etc. (requires XDG tools)
            subprocess.call(["xdg-open", PRESET_PATH])
        return {"FINISHED"}


# List Operators ---
class ListBuildOperator(bpy.types.Operator):
    """Build the specified item."""

    bl_idname = "object.list_build_operator"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Simple Object Operator"
    bl_options = {"UNDO", "REGISTER"}
    part_id: StringProperty()
    tooltip: StringProperty()
    prefab_only: BoolProperty(default=False, options={'HIDDEN'})

    @classmethod
    def description(cls, context, operator):
        return operator.tooltip

    def execute(self, context):
        # Get Selection
        selection = blend_utils.get_current_selection()

        # Build item
        if self.part_id in preset.Preset.get_presets():
            new_item = BUILDER.add_preset(self.part_id)
        elif self.prefab_only:
            refresh_prefab_catalogue()
            self.report({'WARNING'}, "This prefab is no longer in the prefab folder")
            return {'CANCELLED'}
        else:
            new_item = builder_v2.add_part(self.part_id, builder_object=BUILDER)
            if hasattr(new_item, "build_rig"):
                new_item.build_rig()

        # Make this item the selected.
        new_item.select()

        # If there was a previous selection, snap the new item to it.
        if selection:
            builder_selection = BUILDER.get_builder_object_from_bpy_object(selection)
            if builder_selection:
                new_item.snap_to(builder_selection)
        return {"FINISHED"}


class ListEditOperator(bpy.types.Operator):
    """Edit the specified prefab."""

    bl_idname = "object.list_edit_operator"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Edit Prefab"
    bl_options = {"UNDO", "REGISTER"}
    part_id: StringProperty()

    def execute(self, context):
        nms_tool = context.scene.nms_main
        if self.part_id in preset.Preset.get_presets():
            nms_tool.new_file()
            preset.Preset(
                preset_id=self.part_id,
                builder_object=BUILDER,
                create_control=False,
                apply_shader=False,
                build_rigs=True,
            )
            BUILDER.build_rigs()
            BUILDER.optimise_control_points()
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class ListDeleteOperator(bpy.types.Operator):
    """Delete the specified preset."""

    bl_idname = "object.list_delete_operator"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Delete"
    part_id: StringProperty()

    def execute(self, context):
        scene = context.scene
        nms_tool = context.scene.nms_main
        if self.part_id in preset.Preset.get_presets():
            preset.Preset.delete_preset(self.part_id)
            refresh_prefab_catalogue()
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)





class ChooseMaterialFinish(bpy.types.Operator):
    bl_idname = "bbe.choose_material_finish"
    bl_label = "Choose Material Finish"
    bl_options = {'INTERNAL'}

    palette: EnumProperty(items=_material.BAKED_PALETTES_UI)

    @classmethod
    def description(cls, context, properties):
        return properties.palette.partition(" - ")[2]

    def execute(self, context):
        context.scene.nms_main.material_switch = self.palette
        from . import settings_memory
        settings_memory.flush()
        return {'FINISHED'}


class ApplyColour(bpy.types.Operator):
    """Apply this colour to the selected part."""

    bl_idname = "object.nms_apply_colour"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = ""
    bl_options = {"UNDO", "REGISTER"}

    colour_index: IntProperty(default=0)
    colour_name: bpy.props.StringProperty()

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        material = nms_tool.material_switch
        nms_tool.apply_colour(colour_index=self.colour_index, material=material)
        return {"FINISHED"}

    @classmethod
    def description(cls, context, properties):
        return f"{properties.colour_name}"


class ApplyDefaultColour(bpy.types.Operator):
    """Revert the colour back to default on selected part."""

    bl_idname = "object.nms_apply_default_colour"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Apply Default Colour"
    bl_options = {"UNDO", "REGISTER"}
    colour_index: IntProperty(default=0)

    def execute(self, context):
        scene = context.scene
        nms_tool = scene.nms_main
        nms_tool.apply_default_colour()
        return {"FINISHED"}



# Logic Operators ---
class Point(bpy.types.Operator):
    """Click a cable to insert a junction, or click empty space to start a new path"""

    bl_idname = "object.nms_point"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "New Point"

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and get_line_type_from_enum(context) != 'U_PORTALLINE'

    def execute(self, context):
        kind = get_line_type_from_enum(context)
        result = bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=kind, new_point=True)
        return {'CANCELLED'} if result == {'CANCELLED'} else {'FINISHED'}


class Connect(bpy.types.Operator):
    """Choose Chain or Fan, then click a power socket or empty space to supply the selection"""

    bl_idname = "object.nms_connect"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Connect"
    bl_options = {"UNDO", "REGISTER"}
    routing: EnumProperty(translation_context="BBEExtendedInterface", name="Routing", items=(
        ('CHAIN', 'Chain (Series)', 'Connect consecutive devices'),
        ('FAN', 'Fan (Parallel)', 'Connect each device directly to the common start'),
    ), default='FAN', options={'SKIP_SAVE'})

    def invoke(self, context, event):
        from . import cable_connections
        electrical = get_line_type_from_enum(context) == cable_connections.POWER
        selection = cable_connections.power_devices(context.selected_objects) if electrical else context.selected_objects
        if len(selection) < (2 if electrical else 3):
            return self.execute(context)

        def draw_choices(menu, _context):
            row = i18n.localized_layout(menu.layout).row(align=True)
            row.operator_context = 'EXEC_DEFAULT'
            for mode, label in (('CHAIN', 'Chain (Series)'), ('FAN', 'Fan (Parallel)')):
                row.operator("object.nms_connect", text=label).routing = mode

        context.window_manager.popup_menu(draw_choices, title="Connect selected devices")
        return {'FINISHED'}

    @classmethod
    def description(cls, context, properties):
        if get_line_type_from_enum(context) == 'U_POWERLINE':
            if properties.is_property_set('routing'):
                if properties.routing == 'CHAIN':
                    return 'Click a start. Visit the nearest remaining device at each step, carrying power through the same socket'
                return 'Click a start. Run a separate wire from that point to each selected device'
            return 'Choose Chain or Fan, then click a power socket or empty space. Logic devices receive power on IN'
        return 'Connect the selected devices with the chosen cable type'

    def execute(self, context):
        from . import cable_connections, cable_targets
        kind = get_line_type_from_enum(context)
        selected = (cable_connections.power_devices(context.selected_objects) if kind == cable_connections.POWER
                    else context.selected_objects)
        if len(selected) < 2:
            self.report({'WARNING'}, 'Select at least two devices or junctions.')
            return {'CANCELLED'}
        sockets = [cable_connections.local_sockets(obj, kind) for obj in selected]
        if not all(sockets):
            self.report({'WARNING'}, 'Each selected object needs a compatible ' + cable_connections.LABELS[kind] + ' socket.')
            return {'CANCELLED'}
        from . import corvette_cables
        if corvette_cables.prompt(context, 'object.nms_connect', routing=self.routing):
            return {'FINISHED'}
        if kind == cable_connections.POWER:
            result = bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=kind, group_power=True,
                                                       chain=self.routing == 'CHAIN')
            return {'CANCELLED'} if result == {'CANCELLED'} else {'FINISHED'}
        if context.active_object not in selected:
            context.view_layer.objects.active = selected[0]
        if any(len(points) > 1 for points in sockets):
            result = bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=kind, selected_only=True, chain=self.routing == 'CHAIN')
            return {'CANCELLED'} if result == {'CANCELLED'} else {'FINISHED'}
        try:
            cables = cable_connections.connect_selected(context, kind, BUILDER, chain=self.routing == 'CHAIN')
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        cable_targets.cancel(context)
        self.report({'INFO'}, f'Connected {len(cables)} {cable_connections.LABELS[kind]} cable(s).')
        return {'FINISHED'}


class Divide(bpy.types.Operator):
    """Insert junctions along the selected cable and click a destination for each branch"""

    bl_idname = "object.nms_divide"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Divide"
    bl_options = {"UNDO"}
    layout_mode: EnumProperty(translation_context="BBEExtendedInterface", name="Branch starts", items=(
        ('SPACED', 'Evenly spaced', 'Insert a separate junction for each branch'),
        ('MIDPOINT', 'Shared midpoint', 'Start all branches at one junction halfway along the cable'),
    ), default='SPACED', options={'SKIP_SAVE'})
    starts: IntProperty(name="Branches", min=1, max=64, default=1, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        from . import cable_connections
        obj = context.active_object
        return (context.mode == 'OBJECT' and obj is not None and obj.select_get()
                and obj.get('ObjectID') == get_line_type_from_enum(context)
                and all(cable_connections.endpoints(obj)))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=280, confirm_text="Divide")

    def draw(self, context):
        i18n.localized_layout(self.layout).prop(self, "starts")
        i18n.localized_layout(self.layout).row(align=True).prop(self, "layout_mode", expand=True)

    def execute(self, context):
        from . import cable_connections, corvette_cables
        if corvette_cables.prompt(context, 'object.nms_divide', layout_mode=self.layout_mode, starts=self.starts):
            return {'FINISHED'}
        obj = context.active_object
        kind = obj['ObjectID']
        try:
            if self.layout_mode == 'MIDPOINT':
                points = cable_connections.subdivide(obj, [.5], BUILDER) * self.starts
            else:
                fractions = [i / (self.starts + 1) for i in range(1, self.starts + 1)]
                points = cable_connections.subdivide(obj, fractions, BUILDER)
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        blend_utils.select(points[0])
        bpy.ops.bbe.start_cable_connection('INVOKE_DEFAULT', kind=kind, source_name=points[0].name,
                                           branch_queue=json.dumps([p.name for p in points[1:]]))
        return {'FINISHED'}


class Split(bpy.types.Operator):
    """Remove direct cables of the chosen type between selected devices or junctions"""

    bl_idname = "object.nms_split"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Disconnect"
    bl_options = {"UNDO"}

    def execute(self, context):
        from . import cable_connections, cable_targets
        kind = get_line_type_from_enum(context)
        count = cable_connections.disconnect_selected(context, kind)
        if not count:
            self.report({'INFO'}, 'No matching cable between the selected endpoints.')
            return {'CANCELLED'}
        cable_targets.cancel(context)
        self.report({'INFO'}, f'Removed {count} {cable_connections.LABELS[kind]} cable(s).')
        return {'FINISHED'}


class SelectConnected(bpy.types.Operator):
    """Select all objects that are connected to the selected cable."""

    bl_idname = "object.nms_select_connected"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Select Connected"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        selected_objects = [
            BUILDER.get_builder_object_from_bpy_object(o)
            for o in bpy.context.selected_objects
        ]

        newly_selected = set()
        for o in selected_objects:
            newly_selected.update(o.get_connected_snapped_objects("POWER"))
        for o in newly_selected:
            o.object.select_set(True)
        return {"FINISHED"}


class SelectFloating(bpy.types.Operator):
    """Select free-floating cable points."""

    bl_idname = "object.nms_select_floating"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Select Floating"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        for part in BUILDER.get_all_parts(include_lines=True):
            if not "SnapID" in part:
                continue
            part = BUILDER.get_builder_object_from_bpy_object(part)
            if part.snap_id != "POWER_CONTROL":
                continue
            is_connected_to_object = False
            num_line_connections = 0
            for target in part.get_connected_snapped_objects(
                "POWER", include_lines=False
            ):
                if not hasattr(target, "start_control"):
                    is_connected_to_object = True
                    break
                else:
                    num_line_connections += 1

            if not is_connected_to_object and num_line_connections < 2:
                part.object.select_set(True)

        return {"FINISHED"}


class LogicButton(bpy.types.Operator):
    """Add a Logic Button to the scene."""

    bl_idname = "object.nms_logic_button"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "BTN"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        # Build button.
        button = builder_v2.add_part("U_SWITCHBUTTON", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)

        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicWallSwitch(bpy.types.Operator):
    """Add a Logic Switch to the scene."""

    bl_idname = "object.nms_logic_wall_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "SWITCH"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("U_SWITCHWALL", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicProxSwitch(bpy.types.Operator):
    """Add a Logic Proximity Sensor to the scene."""

    bl_idname = "object.nms_logic_prox_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "PROX"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("U_SWITCHPROX", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicInvSwitch(bpy.types.Operator):
    """Add a Logic Inverter to the scene."""

    bl_idname = "object.nms_logic_inv_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "INV"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("U_TRANSISTOR1", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicAutoSwitch(bpy.types.Operator):
    """Add a Logic Auto to the scene."""

    bl_idname = "object.nms_logic_auto_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "AUTO"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("U_TRANSISTOR2", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicFloorSwitch(bpy.types.Operator):
    """Add a Logic Floor Switch to the scene."""

    bl_idname = "object.nms_logic_floor_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "FLOOR"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("U_SWITCHPRESS", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class LogicBeatSwitch(bpy.types.Operator):
    """Add a Logic ByteBeat switch to the scene."""

    bl_idname = "object.nms_logic_beat_switch"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "BEAT"
    bl_options = {"UNDO", "REGISTER"}

    def execute(self, context):
        # Get Selected item.
        selection = blend_utils.get_current_selection()
        button = builder_v2.add_part("BYTEBEATSWITCH", builder_object=BUILDER)
        # Snap to selection.
        if selection:
            selection = BUILDER.get_builder_object_from_bpy_object(selection)
            button.snap_to(selection)
        # Select new item.
        button.select()
        return {"FINISHED"}


class SplitPreset(bpy.types.Operator):
    """Split the selected prefab into individual parts"""

    bl_idname = "object.nms_split_preset"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Split Prefab to Parts"
    bl_options = {"UNDO"}

    def execute(self, context):
        from . import preset as _preset_mod

        # Find the selected preset, or any preset in the scene
        selected = [o for o in context.selected_objects if "PresetID" in o]
        shape_selected=any(o.get(shapes.ROOT) for o in context.selected_objects) or shapes.selected_root(context)
        if shape_selected:
            pieces=shapes.ungroup_shapes(context)
            if not selected:
                if pieces:blend_utils.select(pieces)
                self.report({'INFO'}, f'Split shape into {len(pieces)} parts')
                return {'FINISHED'}
        if not selected:
            selected = [o for o in bpy.data.objects if "PresetID" in o]

        if not selected:
            self.report({"WARNING"}, "No preset found to split")
            return {"CANCELLED"}

        total = 0
        names = []
        for ctrl in selected:
            pid = ctrl.get("PresetID")
            n = _preset_mod.Preset.split_to_parts(pid)
            total += n
            names.append(pid)

        # Clear builder caches
        BUILDER.clear_caches()

        self.report({"INFO"}, f"Prefabs split: {len(names)}, parts: {total}")
        return {"FINISHED"}

class GroupObjects(bpy.types.Operator):
    """Group parts together into"""

    bl_idname = "object.nms_group_objects"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Group Objects together"
    bl_options = {'REGISTER', 'UNDO'}

    origin_type: bpy.props.EnumProperty(translation_context="BBEExtendedInterface", 
        name="Select Origin",
        description="Choose how to group the objects",
        items=[
            ("median", "Median", "Use median of obejcts in viewport as origin of Group",  "PIVOT_MEDIAN", 0),
            ("active", "Active Object", "Use active object in viewport as origin of Group", "CON_PIVOT", 1),
            ("cursor", "3D Cursor", "Use 3D cursor in viewport as origin of Group",  "CURSOR", 2)

        ],
        default='active',
    )

    @staticmethod
    def selected_parts(context):
        from .duplication_tools import repeat_targets
        return [obj for obj in repeat_targets(context.selected_objects)
                if obj.get("ObjectID") or obj.get("GroupID")]

    def invoke(self, context, event):
        selected_objects = self.selected_parts(context)
        if len(selected_objects) < 2:
            message = "Select at least two Builder parts to group."
            ShowMessageBox(
                message,
                title="Group Objects",
                icon = "WARNING_LARGE"
            )
            return {"CANCELLED"}

        return context.window_manager.invoke_props_dialog(
            self,
            title="Group Objects",
            confirm_text="Group"
        )

    def execute(self, context):
        from . import duplication_tools
        selected_objects = self.selected_parts(context)

        # Grab the full matrix instead of just the location
        if self.origin_type == "active" and context.active_object:
            target_matrix = context.active_object.matrix_world.copy()
        elif self.origin_type == "cursor" and context.scene.cursor:
            target_matrix = context.scene.cursor.matrix.copy()
        else :
            target_matrix = None

        # Pass the matrix to our group function
        if len(selected_objects) < 2:
            return {"CANCELLED"}

        # Old repeats may still own followers. Allow grouping from their visible
        # positions and exclude control guides from the merge.
        repeats = any(duplication_tools.repeat_guide(obj) for obj in selected_objects)
        for obj in selected_objects:
            if obj.get('GroupID') and (not repeats or not group.Group.extract_cached_data(obj, read_only=True)[0]):
                self.report({'WARNING'}, f'{obj.name} must be ungrouped first.')
                return {'CANCELLED'}
        if repeats:
            selected_objects = duplication_tools.finish_selected_repeats(context, selected_objects, keep_targets=True)
        merged_object = group.Group.group_objects(selected_objects, target_matrix, flatten_groups=repeats)
        if merged_object is None:
            self.report({'WARNING'}, 'The selected parts could not be grouped.')
            return {'CANCELLED'}
        self.report({'INFO'}, f"{len(selected_objects)} objects merged into {merged_object.name}")
        return {"FINISHED"}

    def draw(self, context):
        layout = i18n.localized_layout(self.layout)
        layout.label(text = "Select Origin of Merged Object", **icons.ui_icon("OUTLINER_OB_POINTCLOUD"))
        type_row = layout.row(align=True)
        type_row.prop(self, "origin_type", expand = True)
        layout.label(text="This point will act as transformations pivot point")

class UngroupObjects(bpy.types.Operator):
    """Ungroup Parts"""

    bl_idname = "object.nms_ungroup_objects"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Ungroup Objects"
    bl_options = {"UNDO"}

    def execute(self, context):
        from . import curve_tools, curve_studio, duplication_tools
        restored = shapes.ungroup_shapes(context)
        selected = list(context.selected_objects)
        # A saved repeat still owns its native Follow Path constraints even when
        # its Curve Studio panel is closed or its legacy selection tags are stale.
        repeats = {guide for obj in selected if (guide := duplication_tools.repeat_guide(obj))}
        ordinary = [obj for obj in selected if duplication_tools.repeat_guide(obj) is None]
        loose = [obj for obj in ordinary if repeats and obj.get("ObjectID") and not obj.get("GroupID")]
        for guide in repeats:
            restored.extend(duplication_tools.finish_repeat(context, guide))
        guides = {guide for obj in ordinary
                  if (guide := curve_tools.selected_guide(obj, context.scene, context.view_layer))
                  and (guide.get("bbe_has_linked_objects") or guide.get("has_linked_objects"))}
        groups = [obj for obj in ordinary if "GroupID" in obj]
        detached = []
        for guide in guides:
            _, pieces = curve.apply_curve_transforms_and_detach(guide)
            detached.extend(pieces)
        restored.extend(detached)
        for item in groups:
            if item not in detached:
                restored.extend(group.Group.ungroup_objects(BUILDER, item) or [])
        if restored:
            # The ribbon can include both repeat followers and hand-placed panels.
            # Keep the whole assembly selected for the user's next operation.
            blend_utils.select(list(dict.fromkeys([*restored, *loose])))
            curve_studio.restore_if_left(context.scene)
            self.report({'INFO'}, f"Ungrouped into {len(restored)} objects")
            return {"FINISHED"}
        self.report({'WARNING'}, "Select a Builder group, a repeat guide, or one of its copies.")
        return {"CANCELLED"}

class WorkspaceSettings(bpy.types.Operator):
    """Some settings related to workspace"""

    bl_idname = "object.nms_workspace_settings"
    bl_translation_context = "BBEExtendedInterface"
    bl_label = "Workspace Settings"

    def invoke(self, context, event):
        if context.area and context.area.type == 'VIEW_3D' and not bpy.app.background:
            result = bpy.ops.bbe.custom_menu('INVOKE_DEFAULT', menu='WORKSPACE')
            return {'CANCELLED'} if 'CANCELLED' in result else {'FINISHED'}
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, context):
        prefs = context.preferences.addons[ADDON_ID].preferences
        layout = i18n.localized_layout(self.layout)
        from . import corvette_cables
        corvette_cables.draw_mode(layout, context)
        layout.prop(prefs,'bbe_workspace_tab',expand=True)
        layout.separator()
        if prefs.bbe_workspace_tab != 'DISPLAY':
            from .tools_menu.base_builder_menu import draw_toolbar_settings
            draw_toolbar_settings(layout,context,prefs.bbe_workspace_tab)
            return
        from . import viewport_cutaway
        general = layout.column()
        general.prop(prefs, 'bbe_language', text='Language')
        timer = general.row(align=True)
        timer.prop(prefs, 'build_timer_enabled', text='Build Timer', toggle=True, icon='TIME')
        idle = timer.row(align=True)
        idle.enabled = prefs.build_timer_enabled
        idle.prop(prefs, 'build_idle_minutes', text='Idle (min)')

        display = layout.box()
        display.prop(prefs, "bbe_prefab_previews", toggle=True)
        viewport_cutaway.draw_menu(display, context)
        for label, visible, position in (
            ('Part Count', 'nms_check_show_part_count', 'nms_part_count_position'),
            ('Active Object Properties', 'nms_check_show_active_object_properties', 'nms_active_object_properties_position'),
        ):
            row = display.row(align=True)
            row.prop(prefs, visible, text=label, toggle=True)
            options = row.row(align=True)
            options.enabled = getattr(prefs, visible)
            for edge in ('Top', 'Bottom'):
                options.prop_enum(prefs, position, edge, text=edge)

        wasd_navigation.draw_controls(layout.box(), context)

    def execute(self, context):
        return {"FINISHED"}



from . import curve_assembly, repeat_removal, curve_follow

# Track objects
known_curve_names = set()
last_active = None
first_update_skipped = False


def reset_curve_tracking():
    """Reseed curve tracking after Blender restores scene IDs."""
    global known_curve_names, last_active
    last_active = None
    curve_assembly.reset_tracking()
    scene = getattr(bpy.context, 'scene', None)
    known_curve_names = {
        obj.name for obj in scene.objects
        if obj.type == 'CURVE' and curve_links.guide_id(obj)
    } if scene is not None else set()
    repeat_removal.seed(scene)
    if known_curve_names and getattr(bpy.context, 'view_layer', None):
        curve_assembly.track_translation(bpy.context)

# To reset toggle button of save editor and initialize curve registry
@persistent
def reset_plugin_state(dummy):
    _material.optimise_materials()

    # collect all curves when a blend file is reopened
    global known_curve_names
    known_curves = set( obj for obj in bpy.context.scene.objects  if obj.type == 'CURVE' and curve_links.has_followers(obj) )
    known_curve_names = set( obj.name for obj in known_curves )
    # one scene pass shared by every curve, rather than one per curve
    curve.update_curves(known_curves, children_by_curve=curve.get_curve_children_map())
    repeat_removal.seed(bpy.context.scene)


    # Rebind project UI, then restore this session's local save destination.
    for scene in bpy.data.scenes:
        asset_browser = scene.nms_asset_browser
        asset_browser.initialise_asset_browser()
        from . import bubble_preview
        bubble_preview.inspect_loaded_tubes(scene)
    save_manager.restore_after_load()


# Whenever a curve is modified, automatically update whatever child objects that are associated with that curve.
@persistent
def udpates_handler(scene, depsgraph):
    if getattr(bpy.context, 'view_layer', None) and hasattr(scene, 'nms_main'):
        sync_selected_palette(bpy.context)
    if not undo_guard.curve_tracking_ready():
        return

    global known_curve_names
    global last_active


    # Blender can invoke persistent depsgraph handlers with a restricted
    # context while extensions are being enabled. The scene/depsgraph
    # arguments remain valid, but context.view_layer does not exist yet.
    view_layer = getattr(bpy.context, "view_layer", None)
    active_object = view_layer.objects.active if view_layer is not None else None

    # keep track of active object to display or hide additional options related to that object
    # only continue when active object actually changes
    active_key = active_object.as_pointer() if active_object is not None else None
    if active_object is not None and active_key != last_active:
        properties = scene.nms_properties
        properties.set_active_obect(active_object)
        last_active = active_key

    # Collect curves that have recieved updates by user
    updated_curve_names = set()
    follower_changed = False
    native_bubble_changed = False
    for update in depsgraph.updates:
        if isinstance(update.id, bpy.types.Object):
            if update.id.get('ObjectID') == 'BASE_BUBPIPE':
                native_bubble_changed = True
            # Linking one new part may tag every object in a large scene. Only
            # curve guides and followers need a writable datablock below.
            updated = update.id.original
            if updated.type != 'CURVE' and not curve_links.parent_name(updated):
                continue
            orig_obj = bpy.data.objects.get(update.id.name)
            # the object can already be gone by the time we look it up
            if orig_obj is None:
                continue
            if orig_obj.type == 'CURVE' and curve_links.guide_id(orig_obj):
                updated_curve_names.add(orig_obj.name)
            elif parent_curve_name := curve_links.parent_name(orig_obj):
                parent_curve = scene.objects.get(parent_curve_name)
                # Cached parts can have an obsolete tag with no corresponding path.
                if parent_curve is None or not curve.follows_guide(orig_obj, parent_curve):
                    continue
                follower_changed = True
                curve_follow.observe(orig_obj,parent_curve)
                repeat_removal.remember(scene, parent_curve, orig_obj, update.id.matrix_world)
                if not parent_curve.get(curve.Curve.PROP_PARENT_SELECTED,True):
                    #store base scale of object
                    orig_obj[curve.Curve.PROP_BASE_SCALE] = curve.calculate_base_scale(parent_curve, orig_obj)

    # identify new curves
    new_curve_names_detected = updated_curve_names - known_curve_names

    # Detect Shift+d duplication of curves and Handle syncing
    if new_curve_names_detected and known_curve_names:
        for new_curve_name in new_curve_names_detected:
            # if two curves have equal Curve.PROP_CURVE_ID, that means they have been duplicated using shift+d
            # we need to duplicate objects in similar way on new curve too
            try:
                new_curve = bpy.context.scene.objects.get(new_curve_name,None)
                if new_curve is None:
                    continue
                new_uuid = curve_links.guide_id(new_curve)
                # Look for curves that have same unique_id as new curve
                # if a duplciate unique_id found, new curve must be duplicate of that curve
                for curve_name in known_curve_names:
                    matching_curve = bpy.context.scene.objects.get(curve_name,None)
                    if matching_curve is not None and curve_links.guide_id(matching_curve) == new_uuid and matching_curve.name != new_curve.name:
                        curve.adopt_duplicated_row(new_curve, matching_curve)
                        break
            except ReferenceError as error:
                print("Reference error :", error)
                continue

    # Work out whether there is anything to rebuild at all.
    #
    # This used to rebuild the active curve on EVERY depsgraph update - moving
    # the camera, changing a selection, editing an unrelated part - and each
    # rebuild scans the whole scene looking for that curve's children. On a
    # 5000 part base that is 3.3 ms of work per update against a 16 ms frame,
    # which is what made big bases feel sticky. Now it only runs when the curve
    # itself changed, or when the count/radius sliders moved.
    properties = scene.nms_properties
    sliders_moved = (
        properties.active_curve_number_of_objects != properties.prev_curve_number_of_objects
        or properties.active_curve_radius_multiplier != properties.prev_curve_radius_multiplier
    )

    curves_to_update = []
    if last_active is not None:
        if sliders_moved:
            # the sliders apply to everything selected, so all of them rebuild
            selected = getattr(bpy.context, "selected_objects", None) or []
            curves_to_update = [
                obj for obj in selected if obj is not None and curve_links.guide_id(obj)
            ]
        elif updated_curve_names:
            # otherwise only the curves the depsgraph says actually moved
            scene_objects = scene.objects
            curves_to_update = [
                obj for obj in (scene_objects.get(name) for name in updated_curve_names)
                if obj is not None
            ]

        if (active_object is not None
                and curve_links.guide_id(active_object)
                and (sliders_moved or active_object.name in updated_curve_names)
                and active_object not in curves_to_update):
            curves_to_update.append(active_object)

    for name in updated_curve_names:
        repeat_removal.remember_guide(scene,scene.objects.get(name))

    if curves_to_update:
        # one pass over the scene grouping every follower by the curve it is on,
        # instead of one full scan per curve inside update_curve_children
        curve.update_curves(
            curves_to_update, children_by_curve=curve.get_curve_children_map()
        )

    if (known_curve_names and view_layer and scene == bpy.context.scene and bpy.context.mode == 'OBJECT'
            and (follower_changed or depsgraph.id_type_updated('SCENE'))):
        curve_assembly.track_translation(bpy.context)

    if native_bubble_changed:
        from . import bubble_preview
        bubble_preview.request_refresh(scene)



    dead_curve_names = set()
    # check for deleted curve in know curves
    for curve_name in known_curve_names:
        if bpy.context.scene.objects.get(curve_name,None) is None:
            dead_curve_names.add(curve_name)
    # delete dead curves
    if dead_curve_names:
        known_curve_names.difference_update(dead_curve_names)
        dead_curve_names -= repeat_removal.recover(scene, dead_curve_names)
        # one batch rather than a remove() per orphan - each of those re-syncs the
        # whole scene, which is ~4 ms a piece once a base gets big
        orphans = [
            obj for obj in curve.get_follower_objects()
            if curve_links.parent_name(obj) in dead_curve_names
            and any(c.type == 'FOLLOW_PATH' and c.target is None for c in obj.constraints)
        ]
        orphans.extend(obj for obj in scene.objects if obj.get(curve_assembly.FRAME) and obj.parent is None)
        if orphans:
            bpy.data.batch_remove(orphans)

    # Sync back down to the global tracking set
    known_curve_names |= updated_curve_names


preview_collections = {}
_colour_files = None

# Plugin Registration ---

classes = (
    NMSMain,
    NMSBaseProperties,

    Point,
    Connect,
    Divide,
    Split,
    SelectConnected,
    SelectFloating,
    LogicButton,
    LogicWallSwitch,
    LogicProxSwitch,
    LogicInvSwitch,
    LogicAutoSwitch,
    LogicFloorSwitch,
    LogicBeatSwitch,
    ChooseMaterialFinish,
    ApplyColour,
    ApplyDefaultColour,
    SaveAsPreset,
    LoadFancyUI,
    GetMorePresets,
    PresetsMenu,
    VisitDiscord,
    VisitGuides,
    VisitPatreon,
    VisitSteamGames,
    VisitPrefabDiscord,
    VisitGitHubRepo,
    OpenPresetFolder,
    NewFile, ChooseUpdate, PreviewUpdate, *circuit_library.CLASSES,
    SaveData,
    LoadData,
    ImportBuildFile,
    ExportBaseFile,
    ExportShipFile,
    UploadToCharon,
    ExportData,
    ExportObjectsData,
    ImportData,
    PartCollection,
    ListDeleteOperator,
    ListEditOperator,
    ListBuildOperator,
    SaveManager,
    BuildTool,
    Properties,
    BatchTool,
    WorkspaceSettings,
    NMSCategoryOrderItem,
    AssetBrowser,

    NMS_UL_actions_list,
    NMS_PT_hero_panel,
    NMS_PT_project_recovery_panel,
    NMS_PT_file_buttons_panel,
    NMS_PT_station_transfer_reference,
    NMS_PT_save_editor_panel,
    BBE_OT_backup_settings,
    BBE_OT_choose_backup_folder,
    BBE_OT_refresh_save_counts,
    BBE_OT_save_refresh_notice,
    NMS_PT_transformation_panel,
    NMS_PT_colour_panel,
    NMS_PT_logic_panel,
    NMS_PT_tools_panel,
    NMS_PT_batch_tools_panel,
    NMS_PT_build_panel,
    RefreshPrefabCatalogue,
    NMSAddonPreferences,

    SwitchWorkspace,
    SplitPreset,

    GroupObjects,
    UngroupObjects
)

from . import community_prefabs
from . import shapes
classes = classes + shapes.classes + community_prefabs.classes
classes = classes + build_metadata_ui.classes + asset_browser_presentation.classes + base_builder_menu.classes

from .export_scale_ui import BBE_OT_review_export_scale
classes = classes + (BBE_OT_review_export_scale,) + save_editor_operators.classes + station_reference.classes + build_tool_operators.classes + batch_tool_operators.classes + prooperties_operators.classes + asset_browser_operators.classes + base_builder_menu_operators.classes



_core_registered = False


def register():
    from . import i18n
    i18n.register()
    compatibility.register()
    if compatibility.conflicting_charon():
        compatibility.begin_preflight()
        return
    register_core()
    compatibility.watch()


def register_core():
    global _core_registered

    from . import sidebar_state, release_updates
    sidebar_state.register()
    release_updates.register('bbe', ADDON_VERSION, 'No Mans Sky Base Builder')

    # Ensure User data folder structure exists
    for data_path in [USER_PATH, PRESET_PATH]:
        if not os.path.exists(data_path):
            os.makedirs(data_path)

    # Allocate palette previews as their swatches and finishes become visible.
    global _colour_files
    _colour_files = None
    preview_collections["main"] = bpy.utils.previews.new()
    icons.register_icons()
    from . import base_boundary
    base_boundary.register()

    # Register Plugin
    base_builder_menu.bind_sidebar_visibility(classes)
    for _class in classes:
        bpy.utils.register_class(_class)
    bpy.types.Scene.bbe_shape = PointerProperty(type=shapes.BBE_PG_shape)
    bpy.types.Object.bbe_shape = PointerProperty(type=shapes.BBE_PG_shape)
    bpy.types.Scene.nms_main = PointerProperty(type=NMSMain)
    bpy.types.Scene.nms_base_tool = PointerProperty(type = NMSBaseProperties)
    build_metadata_ui.register_handlers()
    community_prefabs.register()
    bpy.types.WindowManager.bbe_prefabs = bpy.props.CollectionProperty(type=PartCollection, options={'SKIP_SAVE'})
    bpy.types.WindowManager.bbe_prefab_index = bpy.props.IntProperty(default=0, options={'SKIP_SAVE'})
    if schedule_prefab_catalogue not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(schedule_prefab_catalogue)
    schedule_prefab_catalogue()
    bpy.types.Scene.nms_save_data = bpy.props.PointerProperty(type=SaveManager)
    bpy.types.Scene.nms_build_tool = bpy.props.PointerProperty(type=BuildTool)
    from . import build_analysis
    build_analysis.register()
    part_counts.register()
    build_timer.register()
    bpy.types.Scene.nms_properties = bpy.props.PointerProperty(type=Properties)
    bpy.types.Scene.nms_batch_tool = bpy.props.PointerProperty(type=BatchTool)
    bpy.types.Scene.nms_asset_browser = bpy.props.PointerProperty(type=AssetBrowser)
    from .tools import asset_browser_grid, asset_browser_sidebar
    asset_browser_grid.register()
    asset_browser_sidebar.register()

    # Puts the "Base Builder" menu in the 3D viewport header. The menu classes
    # themselves are registered with everything else, above.
    from . import bbe_chat
    bbe_chat.register()
    base_builder_menu.register_menu()
    from . import hd_library_ui, stages, decals, hab_windows
    hd_library_ui.register()
    stages.register()
    decals.register()
    hab_windows.register()
    undo_guard.register()
    project_recovery.register()
    from . import viewport_cutaway
    viewport_cutaway.register()
    wasd_navigation.register()
    from .save_editor import corvette_optimizer
    from .save_editor import function_help
    from . import bubble_preview
    bubble_preview.register()
    from . import snap_markers
    snap_markers.register()
    from . import habitat_preview
    habitat_preview.register()
    from . import freighter_preview
    freighter_preview.register()
    from . import decal_controls
    decal_controls.register()
    from . import pilot_reference
    pilot_reference.register()
    from . import character_references
    character_references.register()
    from . import chair_reference
    chair_reference.register()
    from . import wire_selection
    wire_selection.register()
    from . import cable_delete
    cable_delete.register()
    from . import cable_targets
    from . import corvette_cables
    corvette_cables.register()
    cable_targets.register()
    from . import curve_tools
    curve_tools.register()
    from . import shape_studio
    shape_studio.register()
    from . import part_controls
    part_controls.register()
    function_help.register()
    from . import simple_workspace
    simple_workspace.register()
    corvette_optimizer.register()
    from .save_editor import ship_management
    ship_management.register()
    from .save_editor import equipment_ui, equipment_staff
    equipment_ui.register()
    for cls in equipment_staff.CLASSES:
        bpy.utils.register_class(cls)
    from .save_editor import buildable_unlocks_ui
    buildable_unlocks_ui.register()
    from .save_editor import raw_json_launcher
    raw_json_launcher.register()
    from .save_editor import corvette_io
    corvette_io.register()
    from .save_editor import corvette_actions
    corvette_actions.register()

    if curve_links.protect_legacy_arrays not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(curve_links.protect_legacy_arrays)
    if reset_plugin_state not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(reset_plugin_state)
    if save_manager.capture_before_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(save_manager.capture_before_load)

    if udpates_handler not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(udpates_handler)

    viewport_overlay.register_draw()
    from . import settings_memory
    settings_memory.register()
    _core_registered = True

def unregister():
    from . import i18n
    i18n.unregister()
    build_metadata_ui.unregister_handlers()
    global _core_registered
    compatibility.unregister()
    if not _core_registered:
        return
    from . import settings_memory
    settings_memory.unregister()
    _core_registered = False
    if bpy.app.timers.is_registered(_refresh_prefab_catalogue_deferred):
        bpy.app.timers.unregister(_refresh_prefab_catalogue_deferred)
    if schedule_prefab_catalogue in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(schedule_prefab_catalogue)
    circuit_library.clear_art()
    community_prefabs.unregister()
    del bpy.types.WindowManager.bbe_prefabs
    del bpy.types.WindowManager.bbe_prefab_index
    from . import viewport_cutaway
    viewport_cutaway.unregister()
    wasd_navigation.unregister()
    project_recovery.unregister()
    undo_guard.unregister()
    from .tools import asset_browser_grid, asset_browser_sidebar
    asset_browser_sidebar.unregister()
    asset_browser_grid.unregister()
    from .save_editor import ship_management
    from .save_editor import corvette_io
    from .save_editor import corvette_actions
    corvette_actions.unregister()
    corvette_io.unregister()
    from .save_editor import equipment_ui, equipment_staff
    equipment_ui.unregister()
    for cls in reversed(equipment_staff.CLASSES):
        bpy.utils.unregister_class(cls)
    equipment_staff.clear_previews()
    ship_management.unregister()
    from .save_editor import raw_json_launcher
    raw_json_launcher.unregister()
    from .save_editor import buildable_unlocks_ui
    buildable_unlocks_ui.unregister()
    from .save_editor import corvette_optimizer
    corvette_optimizer.unregister()
    from .save_editor import function_help
    function_help.unregister()
    from . import simple_workspace
    simple_workspace.unregister()
    from . import bubble_preview
    from . import decal_controls
    from . import pilot_reference
    pilot_reference.unregister()
    from . import chair_reference
    chair_reference.unregister()
    from . import character_references
    character_references.unregister()
    decal_controls.unregister()
    from . import wire_selection
    from . import cable_delete
    cable_delete.unregister()
    wire_selection.unregister()
    from . import cable_targets
    from . import curve_tools
    from . import part_controls
    part_controls.unregister()
    from . import shape_studio
    shape_studio.unregister()
    curve_tools.unregister()
    cable_targets.unregister()
    from . import corvette_cables
    corvette_cables.unregister()
    bubble_preview.unregister()
    from . import snap_markers
    snap_markers.unregister()
    from . import habitat_preview
    habitat_preview.unregister()
    from . import freighter_preview
    freighter_preview.unregister()
    from . import release_updates
    release_updates.unregister()
    from . import hd_library_ui, stages, decals, hab_windows
    hab_windows.unregister()
    decals.unregister()
    stages.unregister()
    hd_library_ui.unregister()
    for pcoll in preview_collections.values():
        bpy.utils.previews.remove(pcoll)
    preview_collections.clear()
    from . import prefab_thumbnails
    prefab_thumbnails.close()
    icons.unregister_icons()

    # Blender's own toolbar was patched by the workspace cleanup, so hand it
    # back before we go.
    workspace.restore_viewport_tools()

    # Taken out of the header before its classes go, so nothing is left drawing
    # a menu that no longer exists.
    base_builder_menu.unregister_menu()
    from . import bbe_chat
    bbe_chat.unregister()


    shapes._requests.clear()
    del bpy.types.Scene.bbe_shape
    del bpy.types.Object.bbe_shape
    for _class in reversed(classes):
        bpy.utils.unregister_class(_class)
    base_builder_menu.restore_sidebar_visibility()
    from . import sidebar_state
    sidebar_state.unregister()
    from . import base_boundary
    base_boundary.unregister()

    del bpy.types.Scene.nms_main
    del bpy.types.Scene.nms_base_tool
    del bpy.types.Scene.nms_save_data
    build_timer.unregister()
    from . import build_analysis
    build_analysis.unregister()
    part_counts.unregister()
    del bpy.types.Scene.nms_build_tool
    del bpy.types.Scene.nms_properties
    del bpy.types.Scene.nms_batch_tool
    del bpy.types.Scene.nms_asset_browser

    if curve_links.protect_legacy_arrays in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(curve_links.protect_legacy_arrays)
    if reset_plugin_state in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(reset_plugin_state)
    if save_manager.capture_before_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(save_manager.capture_before_load)

    if udpates_handler in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(udpates_handler)

    viewport_overlay.unregister_draw()


if __name__ == "__main__":
    register()
