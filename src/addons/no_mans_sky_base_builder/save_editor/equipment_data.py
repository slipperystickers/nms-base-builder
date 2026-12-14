"""Exosuit and carried multi-tool operations on an isolated save draft."""
import copy
import math

from . import ship_core as core


STAT_NAMES = {'Damage': '^WEAPON_DAMAGE', 'Mining': '^WEAPON_MINING', 'Scan': '^WEAPON_SCAN'}
SUIT_TABS = ('Inventory', 'Inventory_TechOnly')
TOOL_CLASSES = ('C', 'B', 'A', 'S')


def owned(record):
    seed = core.get(record, 'Seed')
    return isinstance(seed, list) and len(seed) >= 2 and seed[0] is True


def tools(root, context):
    player = core.player(root, context)
    records = core.get(player, 'Multitools')
    if not records and isinstance(core.get(player, 'WeaponInventory'), dict):
        return [(0, 'Multi-Tool')]
    if not isinstance(records, list):
        return []
    return [(i, core.get(record, 'Name') or f'Multi-Tool {i+1}')
            for i, record in enumerate(records) if owned(record)]


def active_tool_index(root, context):
    player = core.player(root, context)
    index = core.get(player, 'ActiveMultioolIndex')  # Native save field spelling.
    if type(index) is int:
        return index
    if not core.get(player, 'Multitools') and isinstance(core.get(player, 'WeaponInventory'), dict):
        return 0
    return None


def tool(root, context, index):
    player = core.player(root, context)
    records = core.get(player, 'Multitools')
    if not records and index == 0 and isinstance(core.get(player, 'WeaponInventory'), dict):
        return None
    if (type(index) is not int or not isinstance(records, list) or not 0 <= index < len(records)
            or not owned(records[index])):
        raise ValueError('Select an owned multi-tool.')
    return records[index]


def _container(root, context, kind, index, tab):
    player = core.player(root, context)
    if kind == 'EXOSUIT' and tab in SUIT_TABS:
        return player, tab
    if kind == 'MULTITOOL' and tab == 'Inventory_TechOnly':
        record = tool(root, context, index)
        return (player, 'WeaponInventory') if record is None else (record, 'Store')
    raise ValueError('Choose a supported equipment inventory.')


def _tool_records(root, context, index, archived):
    if not archived:
        return tool(root, context, index), None
    rack = core.get(core.player(root, context), 'ArchivedMultitools', [])
    if type(index) is not int or not 0 <= index < len(rack):
        raise ValueError('Select a tool in the weapon rack.')
    wrapper = rack[index]
    record = core.get(wrapper, 'MultitoolData')
    if not owned(record):
        raise ValueError('Select an occupied weapon rack slot.')
    return record, wrapper


def tool_name(root, context, index, *, archived=False):
    record, wrapper = _tool_records(root, context, index, archived)
    if record is None:
        return None  # Older saves with only WeaponInventory have no owned-tool name field.
    return core.get(wrapper, 'ArchivedName') or core.get(record, 'Name', '')


def set_tool_name(root, context, index, value, *, archived=False):
    value = core.clean_equipment_name(value)
    record, wrapper = _tool_records(root, context, index, archived)
    if record is None:
        raise ValueError('Select a named multi-tool slot to rename.')
    fields = [(record, 'Name')]
    if wrapper is not None:
        fields.append((wrapper, 'ArchivedName'))
    changed = any(core.get(obj, key) != value for obj, key in fields)
    for obj, key in fields:
        # When adding a missing field, follow the native encoding of its own record.
        obj[key if 'Seed' in obj or 'MultitoolData' in obj else core.key(obj, key)] = value
    return changed


def tool_class(root, context, index, *, archived=False):
    record, wrapper = _tool_records(root, context, index, archived)
    store = (core.get(core.player(root, context), 'WeaponInventory') if record is None
             else core.get(record, 'Store'))
    grade = core.get(core.get(store, 'Class'), 'InventoryClass')
    return grade if grade in TOOL_CLASSES else core.get(core.get(wrapper, 'ArchivedInventoryClass'), 'InventoryClass')


def set_tool_class(root, context, index, grade, *, archived=False, allocate_slots=True):
    if grade not in TOOL_CLASSES:
        raise ValueError('Choose C, B, A or S class.')
    record, wrapper = _tool_records(root, context, index, archived)
    fields = []
    equipped_inventory = None
    if record is not None:
        fields.append((core.get(record, 'Store'), 'Class'))
        tech = core.get(record, 'Store_TechOnly')
        if tech:
            fields.append((tech, 'Class'))
    if wrapper is not None:
        fields.append((wrapper, 'ArchivedInventoryClass'))
    elif index == active_tool_index(root, context):
        equipped_inventory = core.get(core.player(root, context), 'WeaponInventory')
        if equipped_inventory is not None:
            fields.append((equipped_inventory, 'Class'))
    # Prepare every class before applying any, so an invalid mirror cannot leave a partial edit.
    replacements = []
    for container, field in fields:
        if not isinstance(container, dict):
            raise ValueError('The selected multi-tool has no saved inventory.')
        named = 'Slots' in container or 'MultitoolData' in container
        key = field if named else core.key(container, field)
        previous = container.get(key, {})
        if not isinstance(previous, dict):
            raise ValueError('This save has an unrecognised multi-tool class.')
        if core.get(previous, 'InventoryClass') != grade:
            updated = previous.copy()
            updated['InventoryClass' if named else core.key(updated, 'InventoryClass')] = grade
            replacements.append((container, key, updated))
    if allocate_slots:
        store = core.get(record, 'Store') if record is not None else equipped_inventory
        decoded = core.translate(store)
        before = core.translate(core.get(store, 'SpecialSlots', []))
        core.ensure_class_supercharges(decoded, grade)
        after = decoded.get('SpecialSlots', [])
        if before != after:
            inventories = [store]
            if equipped_inventory is not None and equipped_inventory is not store:
                inventories.append(equipped_inventory)
            for inventory in inventories:
                current = core.translate(core.get(inventory, 'SpecialSlots', []))
                slots = merge_edits(before, after, current, 'SpecialSlots')
                named = 'Slots' in inventory
                key = 'SpecialSlots' if named else core.key(inventory, 'SpecialSlots')
                replacements.append((inventory, key, slots if named else core.translate(slots, False)))
    for container, key, updated in replacements:
        container[key] = updated
    return bool(replacements)


def current_inventory(root, context, kind, index, tab):
    parent, key = _container(root, context, kind, index, tab)
    inv = core.get(parent, key)
    if not isinstance(inv, dict) or not isinstance(core.get(inv, 'Slots'), list):
        raise ValueError('This save has no inventory for the selected equipment.')
    return core.translate(inv)


def _put_existing(parent, key, decoded):
    if core.key(parent, key) not in parent:
        raise ValueError(f'This save is missing its {key} record.')
    core.put(parent, key, copy.deepcopy(decoded) if key in parent else core.translate(decoded, False))


def _tool_inventory_container(root, context, index, archived):
    if archived:
        record, _ = _tool_records(root, context, index, True)
        return record, 'Store'
    return _container(root, context, 'MULTITOOL', index, 'Inventory_TechOnly')


def tool_inventory(root, context, index, archived):
    owner, field = _tool_inventory_container(root, context, index, archived)
    inventory = core.get(owner, field)
    if not isinstance(inventory, dict) or not isinstance(core.get(inventory, 'Slots'), list):
        raise ValueError('The selected multi-tool has no saved technology inventory.')
    return core.translate(inventory)


def replace_tool_layout(root, context, index, archived, layout):
    owner, field = _tool_inventory_container(root, context, index, archived)
    stores = [(owner, field)]
    player = core.player(root, context)
    if (not archived and field == 'Store' and index == active_tool_index(root, context)
            and core.get(player, 'WeaponInventory') is not None):
        stores.append((player, 'WeaponInventory'))
    # Prepare both copies before touching either. Each has its own class and base stats.
    changes = []
    for owner, field in stores:
        before = core.translate(core.get(owner, field))
        if not isinstance(before, dict):
            raise ValueError('The selected multi-tool has no saved technology inventory.')
        replacement = core.paste_technology_layout(before, layout)
        if before != replacement:
            changes.append((owner, field, replacement))
    for owner, field, replacement in changes:
        _put_existing(owner, field, replacement)
    return bool(changes)


def _row_key(field, row):
    if field == 'BaseStatValues':
        return row['BaseStatID']
    pos = row if field == 'ValidSlotIndices' else row['Index']
    return pos['X'], pos['Y']


def _indexed(field, rows):
    result = {_row_key(field, row): row for row in rows}
    if len(rows) != len(result):
        raise ValueError(f'A save point contains duplicate {field} entries.')
    return result


def merge_edits(before, after, current, field):
    """Apply only reviewed edits. Unrelated changes in an older restore point survive."""
    if before == after or current == after:
        return current
    if before == current:
        return copy.deepcopy(after)
    if isinstance(current, dict) and isinstance(before, dict) and isinstance(after, dict):
        merged = current.copy()
        missing = object()
        for key in before.keys() | after.keys():
            left, right = before.get(key, missing), after.get(key, missing)
            if left == right:
                continue
            value = merge_edits(left, right, current.get(key, missing), str(key))
            if right is missing:
                merged.pop(key, None)
            else:
                merged[key] = value
        return merged
    if field in ('Slots', 'SpecialSlots', 'ValidSlotIndices', 'BaseStatValues') and all(
            isinstance(value, list) for value in (before, after, current)):
        left, right, dest = (_indexed(field, rows) for rows in (before, after, current))
        # A slot record belongs to a single particular stack or module. Never
        # graft a modified quantity or roll onto a different destination item.
        if field == 'Slots':
            for pos in left.keys() | right.keys():
                if left.get(pos) != right.get(pos) and dest.get(pos) not in (left.get(pos), right.get(pos)):
                    raise ValueError(f'The save points contain different items or quantities in slot {pos}.')
        return list(merge_edits(left, right, dest, field).values())
    raise ValueError(f'The save points have conflicting values for {field}.')


def set_inventory(root, context, kind, index, tab, inv):
    parent, key = _container(root, context, kind, index, tab)
    core.validate_inventory(inv)
    if tab == 'Inventory_TechOnly' and any(
            item.get('Type', {}).get('InventoryType') != 'Technology' for item in inv['Slots']):
        raise ValueError('Only technology can be placed in these slots.')
    player = core.player(root, context)
    if (kind == 'MULTITOOL' and key == 'Store' and index == active_tool_index(root, context)
            and core.get(player, 'WeaponInventory') is not None):
        cached = core.translate(core.get(player, 'WeaponInventory'))
        updated = merge_edits(core.translate(core.get(parent, key)), inv, cached, 'WeaponInventory')
        core.validate_inventory(updated)
        _put_existing(player, 'WeaponInventory', updated)
    _put_existing(parent, key, inv)


def tool_stats(root, context, index):
    return inventory_stats(current_inventory(root, context, 'MULTITOOL', index, 'Inventory_TechOnly'))


def inventory_stats(inv):
    by_id = {row['BaseStatID']: row.get('Value') for row in inv.get('BaseStatValues', [])
             if isinstance(row, dict) and 'BaseStatID' in row}
    return {label: by_id[key] for label, key in STAT_NAMES.items()
            if type(by_id.get(key)) in (int, float) and math.isfinite(by_id[key])}


def set_stat(root, context, index, label, value):
    if (label not in STAT_NAMES or type(value) not in (float, int) or not math.isfinite(value)
            or abs(value) > 3.4028234663852886e38):
        raise ValueError('Enter a finite numeric base stat.')
    inv = current_inventory(root, context, 'MULTITOOL', index, 'Inventory_TechOnly')
    rows = [row for row in inv.get('BaseStatValues', []) if row.get('BaseStatID') == STAT_NAMES[label]]
    if len(rows) != 1:
        raise ValueError('This multi-tool has no unique saved value for that stat.')
    rows[0]['Value'] = value
    set_inventory(root, context, 'MULTITOOL', index, 'Inventory_TechOnly', inv)


def _merge_staff_appearance(before, after, current):
    from . import staff_parts
    if not isinstance(current, dict):
        raise ValueError('The saved staff appearance is missing.')
    # Apply the same picker edits to the stored tool and its equipped appearance.
    # Each copy can have its own row order, opacity and unrelated palettes.
    without_colours = {k: v for k, v in after.items() if k != 'Colours'}
    if 'Colours' in before:
        without_colours['Colours'] = before['Colours']
    merged = merge_edits(before, without_colours, current, 'appearance')
    if before.get('Colours') == after.get('Colours'):
        return merged
    previous = {staff_parts.palette_key(row): row.get('Colour', [])[:3]
                for row in before.get('Colours', [])}
    merged = copy.deepcopy(merged)
    for row in after.get('Colours', []):
        key = staff_parts.palette_key(row)
        rgb = row.get('Colour', [])[:3]
        if key in staff_parts.PALETTES and len(rgb) == 3 and previous.get(key) != rgb:
            staff_parts.set_colour(merged, key, rgb)
    return merged


def set_tool_customisation(root, context, index, customisation, *, before=None):
    record = tool(root, context, index)
    if record is None or not isinstance(core.get(record, 'CustomisationData'), dict):
        raise ValueError('This tool has no editable staff appearance.')
    current = core.translate(core.get(record, 'CustomisationData'))
    if before is None:
        before = current
    updated_record = _merge_staff_appearance(before, customisation, current)
    if index == active_tool_index(root, context):
        appearance = core.get(core.player(root, context), 'CharacterCustomisationData')
        if not isinstance(appearance, list) or len(appearance) <= 2 or not isinstance(appearance[2], dict):
            raise ValueError('The active multi-tool appearance is missing from this save.')
        cached = core.translate(core.get(appearance[2], 'CustomData'))
        updated = _merge_staff_appearance(before, customisation, cached)
        _put_existing(appearance[2], 'CustomData', updated)
    _put_existing(record, 'CustomisationData', updated_record)


def create_staff(root, context, template, *, index=None):
    """Use an existing empty carried slot, retaining native index and key encoding."""
    player = core.player(root, context)
    records = core.get(player, 'Multitools')
    if not isinstance(records, list):
        raise ValueError('This save has no multi-tool rack.')
    filename = core.get(core.get(template, 'Resource'), 'Filename', '')
    if not owned(template) or not filename.upper().endswith('/STAFFMULTITOOL.SCENE.MBIN'):
        raise ValueError('A modular staff template is required.')
    core.validate_inventory(template['Store'])
    empty = [i for i, record in enumerate(records)
             if isinstance(core.get(record, 'Seed'), list) and core.get(record, 'Seed')[:1] == [False]]
    if index is None and empty:
        index = empty[0]
    if index not in empty:
        raise ValueError('A free carried multi-tool slot is required to create a staff.')
    records[index] = copy.deepcopy(template) if 'Multitools' in player else core.translate(template, False)
    return index
