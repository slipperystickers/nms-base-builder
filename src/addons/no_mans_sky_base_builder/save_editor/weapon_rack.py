"""Native carried and archived multi-tool slots and their equipped mirrors."""
import copy

from . import equipment_data as data, ship_core as core


MODES = ('Bolt Shotgun Burst Rail Cannon Laser Grenade MineGrenade Scope FrontShield Melee '
         'TerrainEdit SunLaser Spawner SpawnerAlt SoulLaser Flamethrower StunGrenade Stealth FishLaser Gravity').split()


def vacant(record):
    seed = core.get(record, 'Seed')
    return isinstance(seed, list) and len(seed) == 2 and seed[0] is False


def archived(player):
    return core.get(player, 'ArchivedMultitools', [])


def weapon_class(tool):
    filename = core.get(core.get(tool, 'Resource'), 'Filename', '').upper()
    for token, label in (('STAFF','Staff'), ('SENTINEL','Robot'), ('ROYAL','Royal'), ('ATLAS','Atlas'),
                         ('SWARM','Rifle'), ('SWITCH','Rifle'), ('RETRO','Pistol'), ('GRUB','Alien')):
        if token in filename:
            return label
    store = core.translate(core.get(tool, 'Store'))
    grade = store['Class']['InventoryClass']
    stats = data.inventory_stats(store)
    damage, mining, scan = (stats.get(k, 0) for k in ('Damage','Mining','Scan'))
    if damage == 0:
        if grade == 'C' and mining == 0:
            return 'Rifle'
        return 'Pristine' if grade == 'C' and scan > 20 else 'Pistol'
    if mining == 0:
        return 'Alien' if grade == 'C' and scan > 5 else 'Rifle'
    return 'Pristine' if scan >= (40 if grade in ('B','C') else 80) else 'Alien'


def equipped_updates(player, old, new, index):
    """Prepare replacements before mutating the draft. Capture live inventory on departure."""
    outgoing = copy.deepcopy(old)
    updates = {'ActiveMultioolIndex': index}
    for live, stored in (('WeaponInventory','Store'), ('WeaponLayout','Layout')):
        if core.get(player, live) is not None:
            core.put(outgoing, stored, copy.deepcopy(core.get(player, live)))
            updates[live] = copy.deepcopy(core.get(new, stored))
    current = copy.deepcopy(core.get(player,'CurrentWeapon'))
    if current is not None:
        resource = core.get(new,'Resource')
        for live, field in (('Filename','Filename'), ('GenerationSeed','Seed')):
            core.put(current, live, copy.deepcopy(core.get(resource, field)))
        updates['CurrentWeapon'] = current
    appearances = core.get(player,'CharacterCustomisationData')
    if appearances:
        appearances = list(appearances)
        appearance = appearances[2].copy()
        core.put(outgoing,'CustomisationData',copy.deepcopy(core.get(appearance,'CustomData')))
        core.put(appearance,'CustomData',copy.deepcopy(core.get(new,'CustomisationData')))
        appearances[2] = appearance
        updates['CharacterCustomisationData'] = appearances
    for live, field in (('StartingPrimaryWeapon','PrimaryMode'), ('StartingSecondaryWeapon','SecondaryMode')):
        mirror = core.get(player, live)
        if mirror is not None:
            mode = core.get(new,field)
            if type(mode) is not int or not 0 <= mode < len(MODES):
                raise ValueError('Equip another carried multi-tool in game before moving this one.')
            mirror = mirror.copy()
            core.put(mirror,'WeaponMode',MODES[mode])
            updates[live] = mirror
    return outgoing, updates


FIELDS = ('Multitools','ArchivedMultitools','ActiveMultioolIndex','CurrentWeapon','WeaponInventory',
          'WeaponLayout','CharacterCustomisationData','StartingPrimaryWeapon','StartingSecondaryWeapon')


def checkpoint(player):
    return {key: copy.deepcopy(player[key]) for field in FIELDS if (key := core.key(player,field)) in player}


def transfer(root, context, index, *, retrieve, journal=None):
    player = core.player(root, context)
    carried = core.get(player, 'Multitools', [])
    rack = archived(player)
    if not rack:
        raise ValueError('This save context has no weapon rack slots.')
    updates = {}
    before = checkpoint(player) if journal is not None else None
    if retrieve:
        record = rack[index]
        item = core.get(record,'MultitoolData')
        if not data.owned(item):
            raise ValueError('Select an archived multi-tool.')
        slot = next((i for i, tool in enumerate(carried) if vacant(tool)), None)
        if slot is None:
            raise ValueError('Carried slots are full. Move a carried multi-tool to the weapon rack first.')
        carried_index, archive_index = slot, index
        replacement = carried[slot]
        name, grade, category = '', 'C', 'Pistol'
    else:
        item = data.tool(root, context, index)
        others = [i for i, tool in enumerate(carried) if i != index and data.owned(tool)]
        if not others:
            raise ValueError('Keep at least one carried multi-tool.')
        slot = next((i for i, row in enumerate(rack) if vacant(core.get(row,'MultitoolData'))), None)
        if slot is None:
            raise ValueError('The weapon rack is full. Retrieve an archived tool first.')
        carried_index, archive_index = index, slot
        record = rack[slot]
        replacement = core.get(record,'MultitoolData')
        if index == data.active_tool_index(root, context):
            item, updates = equipped_updates(player, item, carried[others[0]], others[0])
        name = core.get(item,'Name','')
        grade = core.get(core.get(core.get(item,'Store'),'Class'),'InventoryClass','C')
        category = weapon_class(item)
    wrapper = copy.deepcopy(record)
    core.put(wrapper,'ArchivedName',name)
    core.put(core.get(wrapper,'ArchivedInventoryClass'),'InventoryClass',grade)
    core.put(core.get(wrapper,'WeaponClass'),'WeaponStatClass',category)
    core.put(wrapper,'MultitoolData',replacement if retrieve else item)
    rack[archive_index] = wrapper
    carried[carried_index] = item if retrieve else replacement
    for key, value in updates.items():
        core.put(player,key,value)
    if journal is not None:
        journal.append((context,index,retrieve,slot,before,checkpoint(player)))
    return slot
