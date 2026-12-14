"""Ship operations on isolated save drafts. No Blender or file writes here."""
import copy
import json
from pathlib import Path

RES = Path(__file__).parents[1] / 'resources'
KEYS = json.loads((RES / 'ship_management_keys.json').read_text())
CUSTOM_SLOTS = (3, 4, 5, 6, 7, 8, 17, 18, 19, 20, 21, 22)


def key(obj, name):
    return name if name in obj else KEYS.get(name, name)


def get(obj, name, default=None):
    return obj.get(key(obj, name), default) if isinstance(obj, dict) else default


def put(obj, name, value):
    obj[key(obj, name)] = value


def translate(value, english=True):
    mapping = {v: k for k, v in KEYS.items()} if english else KEYS
    def visit(node):
        if isinstance(node, dict):
            return {mapping.get(k, k): visit(v) for k, v in node.items()}
        if isinstance(node, list):
            return [visit(v) for v in node]
        return node
    return visit(value)


def contexts(root):
    return [c for c in ('Main', 'Season') if get(get(root, 'BaseContext' if c == 'Main' else 'ExpeditionContext', {}), 'PlayerStateData')]


def player(root, context):
    if context not in ('Main', 'Season'):
        raise ValueError('Choose Main or Expedition')
    p = get(get(root, 'BaseContext' if context == 'Main' else 'ExpeditionContext', {}), 'PlayerStateData')
    if not isinstance(p, dict):
        raise ValueError('This save has no data for the selected context')
    return p


def ships(root, context):
    values = get(player(root, context), 'ShipOwnership', [])
    if not isinstance(values, list) or len(values) != 12 or not all(isinstance(s, dict) for s in values):
        raise ValueError('Expected 12 ship slots; this save format is not supported')
    return values


def occupied(ship):
    filename = get(get(ship, 'Resource', {}), 'Filename', '')
    return isinstance(filename, str) and bool(filename.strip())


def corvette(ship):
    filename = get(get(ship, 'Resource', {}), 'Filename', '')
    return isinstance(filename, str) and '/BIGGS/' in filename.upper()


def kind(base):
    return get(get(base, 'BaseType', {}), 'PersistentBaseTypes', '')


def clean_equipment_name(value):
    if not isinstance(value,str) or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ValueError('Enter a single-line name.')
    value = value.strip()
    if len(value.encode('utf-8')) > 31:
        raise ValueError('The game allows up to 31 UTF-8 bytes for this name.')
    return value


def rename_ship(root, context, index, name):
    fleet = ships(root,context)
    if type(index) is not int or not 0 <= index < len(fleet) or not occupied(fleet[index]):
        raise ValueError('Select an owned ship to rename.')
    ship = fleet[index]
    name = clean_equipment_name(name)
    if name == get(ship,'Name',''):
        return False
    # Ships and bases always have a Resource / BaseType field. Use the
    # record's spelling for Name even when the save omits an empty name.
    if corvette(ship):
        bases = get(player(root,context),'PersistentPlayerBases',[])
        if not isinstance(bases,list):
            raise ValueError('The saved Corvette build list is unreadable. Review Ship Links before renaming it.')
        matches = [b for b in bases
                   if kind(b)=='PlayerShipBase' and type(get(b,'UserData')) is int and get(b,'UserData')==index]
        if len(matches) > 1:
            raise ValueError('Multiple builds refer to this ship slot. Review Ship Links before renaming it.')
        if matches:
            base = matches[0]
            base['Name' if 'BaseType' in base else key(base,'Name')] = name
    ship['Name' if 'Resource' in ship else key(ship,'Name')] = name
    return True


def link_issues(root, context):
    """Describe uncertain ownership without changing or guessing any links."""
    owned = ships(root, context)
    seen = {}
    issues = []
    label = 'Expedition' if context == 'Season' else 'Main'
    bases = get(player(root, context), 'PersistentPlayerBases', [])
    if not isinstance(bases, list):
        return [f'{label}: the saved build list has an unsupported format.']
    for base_number, base in enumerate(bases, 1):
        if not isinstance(base, dict):
            issues.append(f'{label}: build record {base_number} has an unsupported format.')
            continue
        if kind(base) != 'PlayerShipBase':
            continue
        index = get(base, 'UserData')
        if type(index) is not int or not 0 <= index < 12:
            issues.append(f'{label}: Corvette build {base_number} has no valid ship slot (1–12).')
            continue
        if index in seen:
            issues.append(f'{label}: Corvette builds {seen[index]} and {base_number} both reference ship slot {index + 1}.')
        if not corvette(owned[index]):
            issues.append(f'{label}: Corvette build {base_number} references slot {index + 1}, which is not recognized as a Corvette.')
        seen.setdefault(index, base_number)
    for index, ship in enumerate(owned):
        if corvette(ship) and index not in seen:
            issues.append(f'{label}: Corvette in slot {index + 1} has no linked build.')
    return issues


def inspect_links(root):
    available = contexts(root)
    if not available:
        raise ValueError('No supported ship context')
    return {context: link_issues(root, context) for context in available}


def validate_links(root, context):
    issues = link_issues(root, context)
    if issues:
        raise ValueError(issues[0] + ' Reordering, creation and removing builds require valid links. Inventory edits remain available in Ship Management.')


def inventory_edit_context(original, draft, context):
    """Comparison-only view allowing validated edits to existing inventories.

    Copy the dictionaries/lists we replace, without copying unrelated save
    data. Neither input is mutated; this view must never become an editable draft.
    """
    context_key = key(original, 'BaseContext' if context == 'Main' else 'ExpeditionContext')
    expected_context = dict(original[context_key])
    expected_player = dict(player(original, context))
    put(expected_context, 'PlayerStateData', expected_player)
    before, after = ships(original, context), ships(draft, context)
    allowed = list(before)
    put(expected_player, 'ShipOwnership', allowed)
    # Replay only the name edit and its uniquely linked Corvette build on detached records.
    if any(get(old,'Name') != get(new,'Name') for old,new in zip(before,after)):
        bases = get(expected_player,'PersistentPlayerBases')
        if isinstance(bases,list):
            put(expected_player,'PersistentPlayerBases',[dict(b) if isinstance(b,dict) else b for b in bases])
        for index,(old_ship,new_ship) in enumerate(zip(before,after)):
            if occupied(old_ship) and get(old_ship,'Name') != get(new_ship,'Name'):
                allowed[index] = dict(old_ship)
                rename_ship({context_key:expected_context},context,index,get(new_ship,'Name'))
    for index, (old_ship, new_ship) in enumerate(zip(before, after)):
        if not occupied(old_ship):
            continue
        for field in ('Inventory', 'Inventory_TechOnly', 'Inventory_Cargo'):
            field_key = key(old_ship, field)
            if field_key not in old_ship or field_key not in new_ship:
                continue
            if old_ship[field_key] != new_ship[field_key]:
                validate_inventory(translate(new_ship[field_key]))
                if allowed[index] is old_ship:
                    allowed[index] = dict(old_ship)
                allowed[index][field_key] = new_ship[field_key]
    return expected_context


def validate_draft(original, draft):
    """Permit local inventory edits while preserving uncertain save topology.

    A pre-existing link problem must neither prevent independent ship edits nor
    become permission to rewrite ownership. Compare the complete save against
    its read snapshot, allowing only existing inventories on occupied slots in
    affected contexts. Healthy contexts retain strict ownership validation.
    """
    if contexts(original) != contexts(draft):
        raise ValueError('Save contexts changed; reopen Ship Management.')
    expected = dict(original)
    for context, issues in inspect_links(original).items():
        context_key = key(original, 'BaseContext' if context == 'Main' else 'ExpeditionContext')
        if not issues:
            validate_links(draft, context)
            expected[context_key] = draft[context_key]
            continue
        expected[context_key] = inventory_edit_context(original, draft, context)
        if expected[context_key] != draft[context_key]:
            label = 'Expedition' if context == 'Season' else 'Main'
            raise ValueError(f'{label}: uncertain ownership records changed. Review Ship Links before changing fleet ownership.')
    if expected != draft:
        raise ValueError('Unexpected data outside the ship draft changed; reopen Ship Management.')


def reorder(root, context, order):
    if sorted(order) != list(range(12)):
        raise ValueError('Ship order must contain each of the 12 slots exactly once')
    validate_links(root, context)
    p = player(root, context)
    old = copy.deepcopy(ships(root, context))
    inverse = {old_index: new_index for new_index, old_index in enumerate(order)}
    put(p, 'ShipOwnership', [old[i] for i in order])
    for base in get(p, 'PersistentPlayerBases', []):
        if kind(base) == 'PlayerShipBase':
            put(base, 'UserData', inverse[get(base, 'UserData')])
    # These arrays use slot numbers; cosmetic indices have a gap for vehicles.
    custom = get(p, 'CharacterCustomisationData', [])
    if custom:
        if len(custom) <= max(CUSTOM_SLOTS):
            raise ValueError('Unknown ship customisation layout')
        before = copy.deepcopy(custom)
        for new, old_index in enumerate(order):
            custom[CUSTOM_SLOTS[new]] = before[CUSTOM_SLOTS[old_index]]
    legacy = get(p, 'ShipUsesLegacyColours', [])
    if legacy:
        if len(legacy) != 12:
            raise ValueError('Unknown legacy colour layout')
        put(p, 'ShipUsesLegacyColours', [legacy[i] for i in order])
    for field in ('PrimaryShip', 'CorvetteEditAssociatedShipIndex'):
        old_index = get(p, field)
        if old_index in inverse:
            put(p, field, inverse[old_index])
    validate_links(root, context)


def add_minimal(root, context, index, name):
    validate_links(root, context)
    owned = ships(root, context)
    if not 0 <= index < 12 or occupied(owned[index]):
        raise ValueError('Select an EMPTY ship slot')
    if not name.strip():
        raise ValueError('Give the new Corvette a name')
    template = json.loads((RES / 'minimal_corvette.json').read_text())
    p = player(root, context)
    raw = 'ShipOwnership' not in p
    ship = translate(template['ship'], False) if raw else template['ship']
    base = translate(template['base'], False) if raw else template['base']
    put(ship, 'Name', name.strip())
    put(base, 'Name', name.strip())
    put(base, 'UserData', index)
    owned[index] = ship
    get(p, 'PersistentPlayerBases').append(base)
    custom = get(p, 'CharacterCustomisationData', [])
    if len(custom) > CUSTOM_SLOTS[index]:
        blank = template['custom']
        custom[CUSTOM_SLOTS[index]] = translate(blank, False) if raw else blank
    legacy = get(p, 'ShipUsesLegacyColours', [])
    if len(legacy) == 12:
        legacy[index] = False
    validate_links(root, context)


def default_keep(root, context):
    owned = ships(root, context)
    # A normal starship needs zero base parts, making it ideal for a clean copy.
    choices = [i for i, ship in enumerate(owned) if occupied(ship) and not corvette(ship)]
    active = get(player(root, context), 'PrimaryShip', 0)
    return active if active in choices else (choices[0] if choices else active)


def clean_copy(root, name, keep_ships, keep_bases):
    if not name.strip() or len(name.encode('utf8')) > 127:
        raise ValueError('Save name must contain 1–127 UTF-8 bytes')
    out = copy.deepcopy(root)
    for context in contexts(out):
        p = player(out, context)
        owned = ships(out, context)
        keep = set(keep_ships.get(context, []))
        available = {i for i, s in enumerate(owned) if occupied(s)}
        if available and (not keep or not keep <= available):
            raise ValueError('Keep at least one owned ship in each populated context')
        validate_links(out, context)
        bases = get(p, 'PersistentPlayerBases', [])
        retained = []
        for i, base in enumerate(bases):
            retain = get(base, 'UserData') in keep if kind(base) == 'PlayerShipBase' else i in keep_bases.get(context, [])
            if retain:
                retained.append(base)
        put(p, 'PersistentPlayerBases', retained)
        put(p, 'BaseBuildingObjects', [])
        template = json.loads((RES / 'minimal_corvette.json').read_text())
        for index in available - keep:
            blank = copy.deepcopy(template['empty'])
            owned[index] = translate(blank, False) if 'ShipOwnership' not in p else blank
        if keep:
            old_active = get(p, 'PrimaryShip', 0)
            active = old_active if old_active in keep else min(keep)
            put(p, 'PrimaryShip', active)
            ship = owned[active]
            put(p, 'CurrentShip', copy.deepcopy(get(ship, 'Resource')))
            put(p, 'ShipInventory', copy.deepcopy(get(ship, 'Inventory')))
            put(p, 'ShipLayout', copy.deepcopy(get(ship, 'InventoryLayout')))
            # The source may have been saved inside a now-removed Corvette/base.
            ctx = get(out, 'BaseContext' if context == 'Main' else 'ExpeditionContext')
            spawn = get(ctx, 'SpawnStateData', {})
            if spawn and (old_active != active or not corvette(ship)):
                put(spawn, 'LastKnownPlayerState', 'InShipLanded' if 'Landed' in str(get(spawn, 'LastKnownPlayerState', '')) or get(spawn, 'LastKnownPlayerState') == 'OnFoot' else 'InShip')
                for target, source in (('PlayerPositionInSystem','ShipPositionInSystem'),('PlayerTransformAt','ShipTransformAt')):
                    if get(spawn, source) is not None:
                        put(spawn, target, copy.deepcopy(get(spawn, source)))
            edit = get(p, 'CorvetteEditAssociatedShipIndex')
            if edit is not None and edit not in keep:
                put(p, 'CorvetteEditAssociatedShipIndex', -1)
        # SaveName is stored in common metadata, not necessarily PlayerStateData.
        validate_links(out, context)
    def rename(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ('SaveName', KEYS['SaveName']):
                    node[k] = name.strip()
                else:
                    rename(v)
        elif isinstance(node, list):
            for v in node:
                rename(v)
    rename(out)
    return out


def inventory(root, context, index, container):
    if container not in ('Inventory', 'Inventory_TechOnly', 'Inventory_Cargo'):
        raise ValueError('Invalid inventory')
    return translate(get(ships(root, context)[index], container, {}))


def validate_inventory(inv):
    width, height = inv.get('Width', 0), inv.get('Height', 0)
    if not 1 <= width <= 10 or not 1 <= height <= 12:
        raise ValueError('Unknown inventory dimensions')
    def cell(v):
        x, y = v.get('X'), v.get('Y')
        if type(x) is not int or type(y) is not int or not (0 <= x < 10 and 0 <= y < 12):
            raise ValueError('Inventory cell is out of bounds')
        return x, y
    unlocked = [cell(v) for v in inv.get('ValidSlotIndices', [])]
    if len(unlocked) != len(set(unlocked)):
        raise ValueError('Repeated unlocked cell')
    used = set()
    for item in inv.get('Slots', []):
        pos = cell(item['Index'])
        if pos not in unlocked or pos in used:
            raise ValueError('An item is in a locked or occupied cell')
        used.add(pos)
        if not -1 <= item['Amount'] <= item['MaxAmount']:
            raise ValueError('Amount exceeds the stack/charge capacity')
    for special in inv.get('SpecialSlots', []):
        cell(special['Index'])  # The game stores dormant special cells before they are unlocked.


def set_inventory(root, context, index, container, inv):
    validate_inventory(inv)
    ship = ships(root, context)[index]
    put(ship, container, copy.deepcopy(inv) if container in ship else translate(inv, False))


def unlock(inv, tech=False):
    inv['Width'], inv['Height'] = 10, (6 if tech else 12)
    inv['ValidSlotIndices'] = [{'X': x, 'Y': y} for y in range(inv['Height']) for x in range(10)]


TECHNOLOGY_LAYOUT_FIELDS = ('Slots', 'ValidSlotIndices', 'SpecialSlots',
                            'Width', 'Height', 'NumSlotsFromTech')


def copy_technology_layout(inv):
    """Detached layout snapshot, including complete module records and rolls."""
    if not all(field in inv for field in ('Slots', 'ValidSlotIndices', 'Width', 'Height')):
        raise ValueError('Incomplete technology layout')
    validate_inventory(inv)
    if any(item.get('Type', {}).get('InventoryType') != 'Technology'
           for item in inv.get('Slots', [])):
        raise ValueError('The technology inventory contains a non-technology item')
    layout = {field: copy.deepcopy(inv[field]) for field in TECHNOLOGY_LAYOUT_FIELDS
              if field in inv}
    layout.setdefault('SpecialSlots', [])
    layout.setdefault('NumSlotsFromTech', 0)
    return layout


def paste_technology_layout(destination, layout):
    """Replace technology contents/layout while retaining ship class/base stats."""
    validate_inventory(destination)
    replacement = copy.deepcopy(destination)
    replacement.update(copy_technology_layout(layout))
    validate_inventory(replacement)
    return replacement


def move_item(inv, start, end):
    if start == end:
        return
    valid = {(v['X'], v['Y']) for v in inv['ValidSlotIndices']}
    if end not in valid:
        raise ValueError('Unlock the destination cell first')
    for item in inv['Slots']:
        pos = (item['Index']['X'], item['Index']['Y'])
        if pos == start or pos == end:
            target = end if pos == start else start
            item['Index'] = dict(X=target[0], Y=target[1])


SUPERCHARGES_BY_CLASS = {'C': 1, 'B': 2, 'A': 3, 'S': 4}


def _supercharge(x, y):
    return {'Index': {'X': x, 'Y': y}, 'Type': {'InventorySpecialSlotType': 'TechBonus'}}


def add_supercharge(inv, pos):
    cell = dict(X=pos[0], Y=pos[1])
    if cell not in inv.get('ValidSlotIndices', []):
        raise ValueError('Choose an unlocked technology slot.')
    if any(entry['Index'] == cell for entry in inv.get('SpecialSlots', [])):
        raise ValueError('That slot already has a special effect.')
    inv.setdefault('SpecialSlots', []).append(_supercharge(*pos))


def remove_supercharge(inv, pos):
    cell = dict(X=pos[0], Y=pos[1])
    for entry in inv.get('SpecialSlots', []):
        if entry['Index'] == cell and entry['Type']['InventorySpecialSlotType'] == 'TechBonus':
            inv['SpecialSlots'].remove(entry)
            return
    raise ValueError('Choose an existing hyperslot.')


def ensure_class_supercharges(inv, grade):
    """Fill the class allowance, retaining custom and still-locked special cells."""
    if grade not in SUPERCHARGES_BY_CLASS:
        raise ValueError('Choose C, B, A or S class.')
    entries = inv.get('SpecialSlots', [])
    remaining = SUPERCHARGES_BY_CLASS[grade] - sum(
        entry['Type']['InventorySpecialSlotType'] == 'TechBonus' for entry in entries)
    if remaining <= 0:
        return
    occupied = {(entry['Index']['X'], entry['Index']['Y']) for entry in entries}
    # Prefer immediately usable cells. Like native tools, a small inventory can
    # have dormant supercharges revealed by later slot unlocks.
    unlocked = [(p['X'], p['Y']) for p in inv.get('ValidSlotIndices', [])]
    cells = unlocked + [(x,y) for y in range(inv['Height']) for x in range(inv['Width'])]
    for x,y in cells:
        if (x,y) in occupied:
            continue
        inv.setdefault('SpecialSlots', []).append(_supercharge(x, y))
        occupied.add((x,y))
        remaining -= 1
        if remaining == 0:
            break


def move_supercharge(inv, pos, target):
    """Move one existing bonus cell; never add or delete one."""
    valid = {(v['X'], v['Y']) for v in inv['ValidSlotIndices']}
    if target not in valid:
        raise ValueError('Unlock the destination cell first')
    entries = inv.get('SpecialSlots', [])
    start = dict(X=pos[0],Y=pos[1]); end = dict(X=target[0],Y=target[1])
    found = next((v for v in entries if v['Index']==start and v['Type']['InventorySpecialSlotType']=='TechBonus'),None)
    if found is None:
        raise ValueError('Choose an existing hyperslot to move')
    if pos == target:
        return
    if any(v['Index']==end for v in entries):
        raise ValueError('Destination already has a special slot')
    found['Index'] = end


def set_class(root, context, index, value):
    if value not in ('C','B','A','S'):
        raise ValueError('Choose C, B, A or S class')
    ship=ships(root,context)[index]
    if not occupied(ship):
        raise ValueError('Select an owned ship')
    for container in ('Inventory','Inventory_TechOnly','Inventory_Cargo'):
        inv=get(ship,container)
        if not inv:continue
        current=get(inv,'Class')
        if not isinstance(current,dict):raise ValueError('Unknown inventory class layout')
        put(current,'InventoryClass',value)
