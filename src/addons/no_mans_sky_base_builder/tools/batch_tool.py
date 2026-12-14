from .. import curve_links
from ..utils import mirror_utils
import bpy
import os
import uuid
from ..utils import blend_utils, curve, material, materials_v2, dictionary, userdata
from .. import builder, builder_v2, part
from ..group import Group
from ..utils.mirror_utils import ShowMessageBox


nice_name_dictionary = dictionary.get_nice_names_diictionary()
BUILDER = builder.get_builder()

def _swap_follower(obj, target, guide, private_mesh, meshes):
    """Keep the station, parent frame, Follow Path, offsets and collection order."""
    from .. import decals
    from ..utils import curve_pivot, mirror_pivot

    # Only replace asset properties. In particular, don't inherit any rig or
    # shape membership from a part picked as the batch replacement target.
    keys = (
        'ObjectID', 'SnapID', 'UserData', 'Timestamp', 'Message', mirror_pivot.OBJECT_TAG,
        Group.PROP_GROUP_ID, Group.PROP_CHILD_CACHE, Group.PROP_DISPLAY_PIVOT_CACHE,
        Group.PROP_ORIGIN_MATRIX, Group.PROP_ORIGIN_OFFSET, Group.PROP_PART_COUNT, Group.PROP_IS_MIRROR,
        *materials_v2.SLOT_PROPS, materials_v2.PROP_READONLY_COLOUR, materials_v2.PROP_READONLY_MATERIAL,
        materials_v2.PROP_FINISH_ROUGHNESS, materials_v2.PROP_FINISH_METALLIC,
        materials_v2.PROP_FINISH_POLISH, materials_v2.PROP_FINISH_TINT, materials_v2.PROP_FINISH_TINT_MIX,
    )
    old = obj.data
    artwork = decals.is_decal(target)
    mesh = decals.source_mesh(target) if artwork else target.data
    obj.data = mesh.copy() if private_mesh else mesh
    for key in keys:
        if key in target:
            obj[key] = target[key]
        else:
            obj.pop(key, None)
    obj.name = obj.get('ObjectID') or target.name
    obj.color = target.color
    for dst, src in zip(obj.material_slots, target.material_slots):
        dst.link = src.link
        if src.link == 'OBJECT':
            dst.material = src.material
    obj.pop(decals.SOURCE, None)
    if guide.get(curve_pivot.GUIDE_CENTERED) and curve_pivot.eligible(guide):
        # Derive a new display pivot from the replacement mesh. The previous
        # asset's correction must never leak into its native save transform.
        curve_pivot.center_follower(obj, meshes, private_mesh=private_mesh)
    if artwork:
        obj[decals.SOURCE] = obj.data
        decals.request_refresh()
    if old.users == 0 and curve_pivot.CURVE_OFFSET in old:
        bpy.data.meshes.remove(old)
    obj.update_tag()


def _replace_linked(target, selection, private_mesh):
    """Replace selected stations in place, even when the guide is selected too."""
    from ..curve_bind import BOUND

    rows = {}
    handled = set()
    for obj in selection:
        if not obj or obj == target:
            continue
        guide = curve.get_curve_or_linked_curve(obj)
        if guide == obj:
            followers = [p for p in curve.get_all_curve_children(guide) or ()
                         if curve.follows_guide(p, guide)]
            if followers:
                rows.setdefault(guide, {}).update(dict.fromkeys(followers))
                handled.add(guide)
        elif obj.type == 'MESH' and ('ObjectID' in obj or 'GroupID' in obj):
            if guide is None:
                guide = next((c.target for c in obj.constraints if c.type == 'FOLLOW_PATH'
                              and c.target and c.target.get(BOUND)), None)
            if guide and curve.follows_guide(obj, guide):
                rows.setdefault(guide, {})[obj] = None
                handled.add(obj)
    if not rows:
        return handled

    if target.type != 'MESH' or any(p.type != 'MESH' for row in rows.values() for p in row):
        ShowMessageBox(message="Choose a mesh part or group to replace curve children.",
                       title="Batch Replace Objects")
        return None

    meshes = {}
    children = curve.get_curve_children_map()
    for guide, selected in rows.items():
        # Name the copies in path order, including partial selections.
        row = children.get(guide.name, ())
        ordered = dict.fromkeys(p for p in row if p in selected)
        ordered.update(selected)  # Bound parts need not be in the array collection.
        for obj in ordered:
            if obj != target:
                _swap_follower(obj, target, guide, private_mesh, meshes)
        # Changing a subset must not replace the rest of the row's seed.
        if row and all(p in selected for p in row):
            curve.remember_asset(guide, row[0])
    return handled


class BatchTool(bpy.types.PropertyGroup):

    nms_batch_replace_type: bpy.props.EnumProperty(translation_context="BBEExtendedInterface", 
        name="Swap With",
        description="Replace all selected objects with another object of choosing",
        items = [
            ("target", "Target Object", "Replace selected objects with target object chosen"),
            ("object_id", "ObjectId", "Replace selected objects with target ObjectId"),
        ],
        options={'SKIP_SAVE'},
        default = "target"
    )

    object_id: bpy.props.StringProperty(
        name="ObjectID",
        description="Enter ObjectID of object you want selections to be replaced with",
        default="",
        maxlen=1024,
    )

    target_object: bpy.props.PointerProperty(
        name="Target Object",
        type=bpy.types.Object,
        options={'SKIP_SAVE'},
        description = "This object's origin will be take in to account for center of reflection"
    )

    color_picker: bpy.props.PointerProperty(
        name="Colour Picker",
        type=bpy.types.Object,
        options={'SKIP_SAVE'},
        description = "Pick an object to use are reference for colouring",
        update = lambda self, context: self.on_color_picked()
    )



    def on_color_picked(self):
        target_object = self.color_picker
        if target_object is None:
            return

        if "UserData" in target_object:
            target_userdata = target_object["UserData"]
            selected_objects = bpy.context.selected_objects
            for obj in selected_objects:
                material.restore_material(obj, target_userdata)
        self.color_picker = None


    def batch_replace_with_target_object(self):
        """Replace all selected objects with duplicates of the target object."""

        selected_objects = list(bpy.context.selected_objects)
        blend_utils.deselect_all()

        if not selected_objects:
            title="Batch Replace Objects"
            message="Make sure you have an item selected."
            ShowMessageBox( message= message, title=title )
            return 0

        if self.nms_batch_replace_type == "target" and not self.target_object:
            title="Batch Replace Objects"
            message="Choose valid a target object to replace the selection with."
            ShowMessageBox( message= message, title=title )
            return 0
        elif self.nms_batch_replace_type == "object_id" and self.object_id not in nice_name_dictionary:
            title="Batch Replace Objects"
            message="Enter a valid ObjectID to replace the selection with."
            ShowMessageBox( message= message, title=title )
            return 0

        replaced_ojects = []
        if self.nms_batch_replace_type == "target":
            target_object = self.target_object
            if "ObjectID" not in target_object and 'GroupID' not in target_object:
                title="Batch Replace Objects"
                message="Target Object is Invalid"
                ShowMessageBox(message=message, title=title )
                return 0
            else:
                replaced_ojects = self.batch_replace(target_object, selected_objects)
        else :
            # create a temp object if "ObjectID" is provided
            replaced_ojects = self.batch_replace_with_object_id(self.object_id, selected_objects)

        if not replaced_ojects:
            return 0

        # Select the new objects
        try:
            if len(replaced_ojects) > 0:
                blend_utils.select(replaced_ojects)
        except ReferenceError as error:
            print(error)

        return len(replaced_ojects)

    def batch_replace_with_object_id(self, target_object_id, objects_to_replace):
        # create a temp object if "ObjectID" is provided
        object_id = target_object_id
        new_obj = builder_v2.add_part(object_id, builder_object=BUILDER)
        target_object = new_obj.object

        try:
            return self.batch_replace(target_object, objects_to_replace)
        finally:
            bpy.data.objects.remove(target_object, do_unlink=True)


    def batch_replace(self, target_object, objects_to_replace):
        replaced_objects_list = []
        objects_to_delete = []

        # Get the current active collection to link the new objects to
        current_collection = bpy.context.collection

        # Worked out once: it is a property of the target, not of each source.
        # is_high_res covers a merged group of high res parts too, because the
        # merge carries the marker across from the parts' mesh.
        needs_own_mesh = not materials_v2.is_high_res(target_object)

        objects_to_replace = list(objects_to_replace)
        linked = _replace_linked(target_object, objects_to_replace, needs_own_mesh)
        if linked is None:
            return []
        for source_object in objects_to_replace:
            if source_object in linked:
                replaced_objects_list.append(source_object)
                continue
            if source_object == target_object:
                continue

            if source_object is None:
                continue

            # A group carries no ObjectID - its part list and colour live in its
            # own properties - so it used to miss every branch here and be
            # silently skipped, leaving the group sitting where it was while
            # everything else in the selection got replaced.
            if "ObjectID" in source_object or Group.PROP_GROUP_ID in source_object:
                # This create a linked duplicate
                replaced_object = target_object.copy()
                if needs_own_mesh and replaced_object.data:
                    # an fbx proxy keeps its colour on the mesh's material, so
                    # each replacement needs its own. A high res part or a group
                    # of them keeps colour on the object, and copying there would
                    # give every replacement its own copy of the library mesh.
                    replaced_object.data = replaced_object.data.copy()

                # Copy transforms
                replaced_object.matrix_world = source_object.matrix_world.copy()
                # A replacement needs the original artwork mesh for its own surface.
                from .. import decals
                if decals.is_decal(source_object) and decals.is_decal(replaced_object):
                    replaced_object.data = decals.source_mesh(target_object)
                    replaced_object[decals.SOURCE] = replaced_object.data
                    decals.request_refresh()
                # Link the new object to the scene
                current_collection.objects.link(replaced_object)

                replaced_objects_list.append(replaced_object)
                objects_to_delete.append(source_object)
            elif curve_links.has_followers(source_object):
                new_curve, old_curve = curve.replace_curve_object(source_object, target_object)
                replaced_objects_list.append(new_curve)
                objects_to_delete.append(old_curve)

        # Delete old objects - in one batch, a remove() per object re-syncs the
        # whole scene each time
        if objects_to_delete:
            bpy.data.batch_remove(objects_to_delete)

        return replaced_objects_list


    def select_same_colored_objects(self, with_same_object_id=False):
        """Match the selected game paint swatches across selectable parts."""
        context = bpy.context
        selected = set(context.selected_objects)
        if not selected:
            ShowMessageBox(message="Make sure you have an item selected.", title="Find Objects with same Color")
            return 0

        def paint_key(obj):
            if "ObjectID" not in obj or "UserData" not in obj:
                return None
            try:
                colour = userdata.get_colour(int(obj["UserData"]))
            except (ValueError, TypeError, OverflowError):
                return None
            return (obj["ObjectID"], colour) if with_same_object_id else colour

        colours = {key for obj in selected if (key := paint_key(obj)) is not None}
        if not colours:
            return 0
        matches = [obj for obj in context.selectable_objects if paint_key(obj) in colours]
        if matches:
            active = context.view_layer.objects.active
            blend_utils.select(matches)
            if active in selected and active in matches:
                blend_utils.set_active_item(active)
        return sum(obj not in selected for obj in matches)

    def select_all_same_colored_objects(self):
        return self.select_same_colored_objects()

    def select_same_objects(self):
        """Selects objects with same ObjectIDs"""

        selected_objects = bpy.context.selected_objects

        if not selected_objects:
            ShowMessageBox(
                message="Make sure you have an item selected.", title="Select same Objects"
            )
            return 0

        #Gather unique keys from selected obejcts
        keys_to_find = []
        for obj in selected_objects:
            obj_id = None
            if "ObjectID" in obj:
                obj_id = obj["ObjectID"]
            elif "GroupID" in obj:
                obj_id = obj["GroupID"]
            else:
                obj_id = None

            if obj_id is not None and obj_id not in keys_to_find:
                keys_to_find.append(obj_id)

        #Iterate through all objects to collect matches with keys_to_find
        found_matches = []
        for obj in bpy.context.view_layer.objects:
            if "ObjectID" in obj:
                obj_id = obj["ObjectID"]
            elif "GroupID" in obj:
                obj_id = obj["GroupID"]
            else:
                obj_id = None

            if obj_id is not None and obj_id in keys_to_find:
                found_matches.append(obj)

        if len(found_matches) > 0:
            blend_utils.select(found_matches)

        return len(found_matches) - len(keys_to_find)

    def select_all_groups(self):
        #Iterate through all objects to collect matches with keys_to_find
        found_matches = []
        for obj in bpy.context.view_layer.objects:
            if "GroupID" in obj:
                found_matches.append(obj)
        if len(found_matches) > 0:
            blend_utils.select(found_matches)
        return len(found_matches)

