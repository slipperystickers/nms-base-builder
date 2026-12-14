"""Build native Ship Manager icons from an extracted game tree (MXML and DDS).

Usage: python tools/build_ship_inventory_art.py <extracted-native-folder>
The source includes metadata/reality/tables and textures/ui. Generate
unlock_previews.zip first so matching cargo artwork can be reused.
"""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_buildable_unlock_catalog import nested, value
from build_unlock_previews import rgba_tile

RESOURCES = Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/resources'

# When several hull pieces grant a module, these are corroborated by the
# in-game inventory capture. A linked build can supply a more specific variant.
CORVETTE_REFERENCE_PARTS = {'CV_PULSE2': 'B_TRU_E', 'CV_FIT3': 'B_GEN_1', 'CV_SCI3': 'B_GEN_2'}


def corvette_grants(native):
    rows = ET.parse(native / 'metadata/reality/tables/nms_basepartproducts.MXML').getroot()[0]
    return {value(row, 'ID'): value(row, 'BuildableShipTechID') for row in rows
            if value(row, 'BuildableShipTechID').startswith('CV_')}


def texture_paths(native):
    tables = native / 'metadata/reality/tables'
    images = {}
    for kind, table in (
        ('Product', 'nms_reality_gcproducttable'),
        ('Product', 'nms_basepartproducts'),
        ('Product', 'nms_modularcustomisationproducts'),
        ('Substance', 'nms_reality_gcsubstancetable'),
        ('Technology', 'nms_reality_gctechnologytable'),
    ):
        for row in ET.parse(tables / (table + '.MXML')).getroot()[0]:
            identifier = value(row, 'ID')
            texture = nested(row, 'Icon', 'Filename').replace('\\', '/').lower()
            if identifier and texture:
                images[kind, identifier] = texture
    for row in ET.parse(tables / 'nms_reality_gcproceduraltechnologytable.MXML').getroot()[0]:
        template = ('Technology', value(row, 'Template'))
        if template in images:
            images['Technology', value(row, 'ID')] = images[template]
    return images


def build(native, output):
    catalogue = json.loads((RESOURCES / 'ship_inventory_catalogue.json').read_bytes())['items']
    catalogue.extend(json.loads((RESOURCES / 'equipment_technology.json').read_bytes()))
    with ZipFile(RESOURCES / 'unlock_previews.zip') as previews:
        shared = {hashlib.sha256(previews.read(name)).digest(): name for name in previews.namelist()
                  if name != 'index.json'}
    sources = texture_paths(native)
    tiles, processed, index = {}, {}, {}

    def tile_reference(texture, size):
        cache_key = (texture, size)
        if cache_key not in processed:
            pixels = rgba_tile(native / texture, size)
            digest = hashlib.sha256(pixels).digest()
            if digest in shared:
                reference = 'unlock/' + shared[digest]
            else:
                name = digest.hex()[:24]
                if tiles.setdefault(name, pixels) != pixels:
                    raise ValueError(f'Icon digest collision for {texture}')
                reference = 'ship/' + name
            processed[cache_key] = reference
        return processed[cache_key]

    donors = {}
    possible_art = {}
    for part, module in corvette_grants(native).items():
        reference = tile_reference(sources['Product', part], 128)
        donors[part] = (module, reference)
        possible_art.setdefault(module, set()).add(reference)
    defaults = {module: next(iter(choices)) for module, choices in possible_art.items() if len(choices) == 1}
    for module, part in CORVETTE_REFERENCE_PARTS.items():
        granted, reference = donors[part]
        if granted != module:
            raise ValueError(f'{part} now grants {granted}, expected {module}')
        defaults[module] = reference
    for item in catalogue:
        kind, identifier = item['type'], item['id']
        reference = defaults.get(identifier) if kind == 'Technology' else None
        index[f'{kind}:{identifier}'] = reference or tile_reference(sources[kind, identifier], 128 if kind == 'Technology' else 64)
    if len(index) != len(catalogue):
        raise ValueError('Ship inventory catalogue contains duplicate typed IDs')

    with TemporaryDirectory(dir=output.parent) as temporary:
        path = Path(temporary) / output.name
        with ZipFile(path, 'w') as archive:
            for name, data in sorted(tiles.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
            archive.writestr(ZipInfo('index.json'), json.dumps(index, sort_keys=True, separators=(',', ':')),
                             compress_type=ZIP_DEFLATED)
            archive.writestr(ZipInfo('corvette_parts.json'), json.dumps(donors, sort_keys=True, separators=(',', ':')),
                             compress_type=ZIP_DEFLATED)
        path.replace(output)
    reused = {ref for ref in index.values() if ref.startswith('unlock/')}
    print(f'{len(index):,} catalogue entries, {len(tiles):,} additional icons, '
          f'{len(reused):,} reused icons, {output.stat().st_size:,} bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    parser.add_argument('--output', type=Path, default=RESOURCES / 'ship_inventory_art.zip')
    args = parser.parse_args()
    build(args.native, args.output)
