"""Build compact supplemental thumbnails from the catalog's native MXML and DDS tree.

Usage: python tools/build_unlock_previews.py <extracted native folder>
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image
from build_buildable_unlock_catalog import OUTPUT, nested, value


def rgba_tile(path, size):
    """Return square, bottom-up RGBA8 pixels as used by Blender previews."""
    with Image.open(path) as source:
        image = source.convert('RGBA')
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        tile = Image.new('RGBA', (size, size))
        tile.paste(image, ((size-image.width)//2, (size-image.height)//2))
        return tile.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()


def build(native):
    addon = OUTPUT.parents[1]
    sys.path.insert(0, str(addon / 'save_editor'))
    from unlock_previews import asset_ids
    bundled = {f.stem for f in (addon / 'images/asset_icons').glob('*.png')}
    catalog = json.loads(OUTPUT.read_text(encoding='utf-8'))
    sources = {'Product': {}, 'Technology': {}}
    for kind, table in [('Product','nms_reality_gcproducttable'),
                        ('Product','nms_basepartproducts'),
                        ('Product','nms_modularcustomisationproducts'),
                        ('Technology','nms_reality_gctechnologytable')]:
        for row in ET.parse(native / 'metadata/reality/tables' / (table + '.MXML')).getroot()[0]:
            texture = nested(row, 'Icon', 'Filename').replace('\\','/').lower()
            if texture:
                sources[kind][value(row, 'ID')] = texture
    # Corvette research entries without product records use the native icon
    # basename as their research ID. Resolve only unambiguous filename matches.
    research = {}
    for path in sources['Product'].values():
        key = Path(path).stem.upper()
        research[key] = path if research.get(key, path) == path else None
    images, index = {}, {}
    for item in catalog['items']:
        if any(key in bundled for key in asset_ids(item)):
            continue
        kind = item['kind']
        if kind in ('Twitch Reward', 'Platform Reward'):
            texture = sources['Product'].get(item['related_id'])
        elif item['category'] == 'Corvette / Research Tree':
            texture = research.get(item['id'])
        else:
            texture = sources.get(kind, {}).get(item['id'])
        if not texture or not (native / texture).is_file():
            continue
        name = hashlib.sha256(texture.encode()).hexdigest()[:20]
        if name not in images:
            images[name] = rgba_tile(native / texture, 64)
        index[f"{kind}:{item['id']}"] = name
    with ZipFile(OUTPUT.with_name('unlock_previews.zip'), 'w') as archive:
        for key, data in sorted(images.items()):
            archive.writestr(ZipInfo(key), data, compress_type=ZIP_DEFLATED)
        archive.writestr(ZipInfo('index.json'), json.dumps(index, sort_keys=True), compress_type=ZIP_DEFLATED)
    print(f'{len(images)} unique native icons for {len(index)} supplemental catalog entries')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    build(parser.parse_args().native)
