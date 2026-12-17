"""Offline, read-only lookup of per-module technology bonuses.

The reference contains float32 rolls, indexed by decimal save seed. No save
fields are manufactured, and no network or game process is needed at runtime.
See resources/ship_technology_stats_sources.txt for provenance and limitations.
"""
from functools import lru_cache
import json
import math
import re
import struct
from zipfile import BadZipFile, ZipFile
from .ship_core import RES

ARCHIVE = RES / 'ship_technology_stats.zip'
EQUIPMENT_ARCHIVE = RES / 'equipment_technology_stats.zip'
LABELS = {
    'Ship_Boost': 'Boost speed',
    'Ship_BoostManeuverability': 'Boost manoeuvrability',
    'Ship_Maneuverability': 'Manoeuvrability',
    'Ship_PulseDrive_MiniJumpFuelSpending': 'Pulse fuel usage',
    'Ship_PulseDrive_MiniJumpSpeed': 'Pulse jump speed',
    'Ship_Hyperdrive_JumpDistance': 'Hyperdrive range',
    'Ship_Hyperdrive_JumpsPerCell': 'Warp fuel efficiency',
    'Ship_Hyperdrive_QuickWarp': 'Emergency warp',
    'Ship_Launcher_TakeOffCost': 'Launch fuel usage',
    'Ship_Launcher_AutoCharge': 'Launch auto-recharge',
    'Ship_Armour_Shield': 'Shield capacity',
    'Ship_Armour_Shield_Strength': 'Shield strength',
    'Ship_Weapons_Guns_Damage': 'Weapon damage',
    'Ship_Weapons_Guns_Rate': 'Fire rate',
    'Ship_Weapons_Guns_HeatTime': 'Heat capacity',
    'Ship_Weapons_Guns_CoolTime': 'Cooldown time',
    'Ship_Weapons_Guns_BulletsPerShot': 'Projectiles per shot',
    'Ship_Weapons_Guns_Dispersion': 'Weapon dispersion',
    'Ship_Weapons_Guns_Range': 'Weapon range',
    'Ship_Weapons_Guns_Damage_Radius': 'Blast radius',
    'Ship_Weapons_Guns_Scale': 'Projectile scale',
    'Ship_Weapons_Lasers_Damage': 'Beam damage',
    'Ship_Weapons_Lasers_HeatTime': 'Beam heat capacity',
    'Ship_Weapons_ShieldLeech': 'Shield recharge on hit',
    'Ship_CargoShield': 'Cargo scan protection',
    'Ship_Scan_ConflictFilter': 'Conflict scanner',
    'Ship_Scan_EconomyFilter': 'Economy scanner',
    'Ship_Teleport': 'Teleport range',
    'Ship_WaterLandingJet': 'Water landing',
    'Ship_TractorBeam': 'Tractor beam',
    'Ship_Drift': 'Drift',
    'Ship_Cargo_Slots': 'Cargo slots',
}
FLAGS = {'Ship_PulseDrive', 'Ship_Hyperdrive', 'Ship_Launcher',
         'Ship_LifeSupport', 'Ship_Weapons_Lasers', 'Ship_Scan_ConflictFilter',
         'Ship_Scan_EconomyFilter', 'Ship_WaterLandingJet', 'Ship_TractorBeam',
         'Ship_Hyperdrive_QuickWarp'}


@lru_cache(maxsize=2)
def reference(archive_path=ARCHIVE):
    with ZipFile(archive_path) as archive:
        return json.loads(archive.read('index.json'))['items']


@lru_cache(maxsize=4)
def seed_table(identifier, archive_path=ARCHIVE):
    # A bounded cache avoids holding all 100,000-seed tables in Blender memory.
    with ZipFile(archive_path) as archive:
        return archive.read(identifier + '.bin')


def label(stat):
    return LABELS.get(stat, re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', stat.removeprefix('Ship_').removeprefix('Suit_').removeprefix('Weapon_').replace('_', ' ')))


def format_value(stat, value, core=False):
    """Show precise module values, rather than rounding distinct rolls together."""
    name = stat['id']
    if name in FLAGS and value in (0, 1):
        return 'Enabled' if value else 'Disabled'
    if name == 'Ship_Hyperdrive_JumpDistance':
        return f'{value:+.2f} ly' if not core else f'{value:.2f} ly'
    if core:
        return f'{value:g}'
    if stat.get('function') == 'Multiply':
        return f'{(value - 1) * 100:+.2f}%'
    if stat.get('function') == 'Add' and (stat.get('base') or name == 'Ship_Hyperdrive_JumpsPerCell'):
        return f'{value / (stat.get("base") or 1) * 100:+.2f}%'
    if stat.get('function') == 'Set':
        return f'{value:g}'
    return f'{value:+.3f}'.rstrip('0').rstrip('.')


def archive_for(entry):
    """Use the same offline table for tooltips and the ranked picker."""
    return EQUIPMENT_ARCHIVE if entry.get('category') in ('Suit', 'Weapon') else ARCHIVE


def details(item):
    """Return title, rows and notes; never mutate the supplied inventory item."""
    from . import ship_inventory as catalog
    identifier = item.get('Id', '')
    entry = catalog.info(item)
    result = {'title': entry.get('name') or identifier, 'id': identifier,
              'rows': [], 'notes': []}
    if item.get('Type', {}).get('InventoryType') != 'Technology':
        result['notes'].append('This item is not installed technology.')
        return result
    try:
        base = catalog.base_id(identifier)
        archive = archive_for(entry)
        data = reference(archive).get(base)
        if data is None:
            result['notes'].append('Bonus data is unavailable for this technology.')
            return result
        if data['procedural']:
            suffix = identifier.partition('#')[2]
            if not re.fullmatch(r'[0-9]{1,5}', suffix):
                result['notes'].append('A valid procedural roll is needed to show bonuses.')
                return result
            columns = data['stats']
            values = struct.unpack_from('<' + 'f' * len(columns), seed_table(data.get('table', base), archive), int(suffix) * 4 * len(columns))
            pairs = zip(columns, values)
        else:
            by_id = {v['id']: v['value'] for v in data['values']}
            pairs = ((s, by_id[s['id']]) for s in data['stats'])
        for stat, value in pairs:
            if math.isfinite(value):
                result['rows'].append((label(stat['id']), format_value(stat, value, data['core'])))
        if not result['rows']:
            result['notes'].append('No numeric bonuses are defined for this technology.')
        result['notes'].append('Base technology values.' if data['core'] else 'Module bonuses before supercharge and adjacency.')
        if item.get('DamageFactor', 0) > 0:
            result['notes'].append('Damaged: bonuses are inactive until repaired.')
        if not item.get('FullyInstalled', True):
            result['notes'].append('Incomplete: installation is required for these bonuses.')
    except (OSError, ValueError, KeyError, BadZipFile, struct.error):
        result['notes'] = ['The local bonus reference could not be read.']
    return result
