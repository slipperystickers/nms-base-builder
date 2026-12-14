"""Build exosuit and multi-tool catalogue entries from the native technology tables."""
import argparse
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from build_buildable_unlock_catalog import nested, value
from build_ship_class_badges import QUALITY
from build_ship_inventory_art import RESOURCES


def catalogue(native, language):
    tables = native / 'metadata/reality/tables'
    labels = {}
    for path in sorted(language.glob('*.MXML')):
        for row in ET.parse(path).getroot()[0]:
            labels[value(row, 'Id')] = re.sub(r'<[^>]+>', '', value(row, 'English')).strip()
    tech = {value(row, 'ID'): row for row in ET.parse(tables / 'nms_reality_gctechnologytable.MXML').getroot()[0]}
    entries = []

    def add(identifier, base, proc=None):
        category = nested(base, 'Category', 'TechnologyCategory')
        if category not in ('Suit', 'Weapon'):
            return
        label_row = base if proc is None else proc
        name = labels.get(value(label_row, 'NameLower')) or labels.get(value(label_row, 'Name')) or identifier
        if proc is not None:
            grade = QUALITY.get(value(proc, 'Quality'))
            name = f'{name} Upgrade' + (f' [{grade}]' if grade else '')
        family = nested(base, 'BaseStat', 'StatsType')
        def rgb(field):
            return [float(nested(base, field, channel) or 0) for channel in 'RGB']
        entries.append(dict(id=identifier, name=name, type='Technology', category=category,
                            family=family if family not in ('Unspecified', 'Suit', 'Weapon') else '',
                            colour=rgb('LinkColour'), upgrade_colour=rgb('UpgradeColour'),
                            charge=int(value(base, 'ChargeAmount') or 0), stack=1, icon=-1,
                            chargeable=value(base, 'Chargeable') == 'true', procedural=proc is not None,
                            installable=value(base, 'BrokenSlotTech') != 'true' and identifier != 'OBSOLETE'))

    for identifier, base in tech.items():
        if value(base, 'IsTemplate') != 'true':
            add(identifier, base)
    for proc in ET.parse(tables / 'nms_reality_gcproceduraltechnologytable.MXML').getroot()[0]:
        base = tech.get(value(proc, 'Template'))
        if base is not None:
            add(value(proc, 'ID'), base, proc)
    return entries


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    parser.add_argument('--language', type=Path)
    args = parser.parse_args()
    items = catalogue(args.native, args.language or args.native / 'language')
    (RESOURCES / 'equipment_technology.json').write_text(
        json.dumps(items, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
