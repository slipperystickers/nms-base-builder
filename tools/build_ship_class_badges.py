"""Build the Ship Manager's inventory class overlays from extracted MXML and DDS files."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_buildable_unlock_catalog import value
from build_unlock_previews import rgba_tile


OUTPUT = Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/resources/ship_class_badges.zip'
QUALITY = {'Normal':'C', 'Rare':'B', 'Epic':'A', 'Legendary':'S', 'Illegal':'X',
           'Sentinel':'?', 'SeaTrash':'!'}
LEVEL = {'1':'C', '2':'B', '3':'A', '4':'S', '6':'?'}
# The black X shield lives in CLASSMINI.DDS. The file named CLASSMINI.X.DDS
# contains the purple A artwork in the game's current TexUI bank.
SHIELDS = {'C':'classmini.c', 'B':'classmini.b', 'A':'classmini.a', 'S':'classmini.s',
           'X':'classmini', 'unknown':'classmini.sentinel', 'salvaged':'classmini.trash'}


def build(native, output):
    tables = native / 'metadata/reality/tables'
    index = {'fixed': {}, 'procedural': {}, 'products': {}}
    for row in ET.parse(tables / 'nms_reality_gctechnologytable.MXML').getroot()[0]:
        if value(row, 'Upgrade') != 'true' or value(row, 'IsTemplate') == 'true':
            continue
        # All four chromatic drives have the same top-level technology Level.
        # The level of their first stat bonus supplies four different shields.
        stat = row.find("./Property[@name='StatBonuses']/Property")
        grade = LEVEL.get(value(stat, 'Level')) if stat is not None else None
        if grade:
            index['fixed'][value(row, 'ID')] = grade
    for row in ET.parse(tables / 'nms_reality_gcproceduraltechnologytable.MXML').getroot()[0]:
        grade = QUALITY.get(value(row, 'Quality'))
        if grade:
            index['procedural'][value(row, 'ID')] = grade
    for row in ET.parse(tables / 'nms_reality_gcproducttable.MXML').getroot()[0]:
        grade = index['procedural'].get(value(row, 'DeploysInto'))
        if grade:
            index['products'][value(row, 'ID')] = grade
    source = native / 'textures/ui/frontend/icons/class'
    with TemporaryDirectory(dir=output.parent) as temporary:
        built = Path(temporary) / output.name
        with ZipFile(built, 'w') as archive:
            for name, stem in SHIELDS.items():
                archive.writestr(ZipInfo(name), rgba_tile(source / (stem+'.dds'), 64), compress_type=ZIP_DEFLATED)
            archive.writestr(ZipInfo('index.json'), json.dumps(index,sort_keys=True,separators=(',',':')),
                             compress_type=ZIP_DEFLATED)
        built.replace(output)
    print(f"{len(index['fixed'])} fixed upgrades, {len(index['procedural'])} procedural modules, "
          f"{len(index['products'])} packaged upgrades, {output.stat().st_size:,} bytes")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    build(args.native, args.output)
