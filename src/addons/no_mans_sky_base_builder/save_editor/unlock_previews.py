"""Resolve only the selected unlock's artwork, sharing Blender's preview lifecycle."""
from array import array
from functools import lru_cache
import json
from pathlib import Path
from zipfile import ZipFile


ARCHIVE = Path(__file__).resolve().parents[1] / 'resources' / 'unlock_previews.zip'


def asset_ids(item):
    if item.get('kind') == 'Product':
        return (*item.get('object_ids', ()), item['id'])
    if item.get('kind') in ('Twitch Reward', 'Platform Reward'):
        return (item.get('related_id'),)
    return ()


@lru_cache(maxsize=1)
def _index():
    if not ARCHIVE.is_file():
        return {}
    with ZipFile(ARCHIVE) as archive:
        return json.loads(archive.read('index.json'))


def preview_for_item(item):
    from .. import icons
    assets = icons.get_asset_icons_pcoll()
    if assets is None or not item:
        return None
    for candidate in asset_ids(item):
        if candidate and candidate in assets:
            return assets[candidate]
    name = _index().get(f"{item['kind']}:{item['id']}")
    if not name:
        return None
    previews = icons.preview_collections['asset_icons']
    key = 'unlock:' + name
    if key not in previews:
        with ZipFile(ARCHIVE) as archive:
            pixels = array('i', archive.read(name))
        if len(pixels) != 64 * 64:
            return None
        preview = previews.new(key)
        preview.image_size = (64, 64)
        preview.image_pixels = pixels
    return previews[key]
