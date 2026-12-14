"""Native per-item artwork for the Ship Manager's inventory grid."""
from functools import lru_cache
from io import BytesIO
import json
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from .ship_core import RES, get
from .ship_inventory import FREIGHTER_CARGO, base_id, freighter_cargo_variant

ARCHIVES = {'ship': RES / 'ship_inventory_art.zip', 'unlock': RES / 'unlock_previews.zip',
            'badge': RES / 'ship_class_badges.zip'}
_readers = {}


def _archive(source):
    # Keep the compressed directory handy for a viewport full of items. Read
    # from memory so Windows can update the installed archive while BBE runs.
    if source not in _readers:
        try:
            _readers[source] = ZipFile(BytesIO(ARCHIVES[source].read_bytes()))
        except (OSError, BadZipFile):
            _readers[source] = None
    return _readers[source]


@lru_cache(maxsize=2)
def _index(member='index.json'):
    archive = _archive('ship')
    if archive is None:
        return {}
    try:
        return json.loads(archive.read(member))
    except (KeyError, ValueError, BadZipFile, CompressionError):
        return {}


@lru_cache(maxsize=1)
def _class_index():
    archive = _archive('badge')
    if archive is None:
        return {}
    try:
        return json.loads(archive.read('index.json'))
    except (KeyError, ValueError, BadZipFile, CompressionError):
        return {}


def class_badge(item_type, identifier):
    """Look up fixed upgrade or rolled module class independently of ship class."""
    if not isinstance(identifier, str) or item_type not in ('Product', 'Technology'):
        return None
    index = _class_index()
    key = base_id(identifier)
    if item_type == 'Product':
        if '#' in identifier:
            standalone = freighter_cargo_variant(identifier)
            if standalone:
                key = standalone
            elif key in index.get('procedural', {}):
                return index['procedural'][key]
        return index.get('products', {}).get(key)
    return index.get('procedural', {}).get(key) or index.get('fixed', {}).get(key)


def corvette_overrides(objects):
    """Find modules whose granting hull pieces share one native inventory image."""
    producers = _index('corvette_parts.json')
    choices = {}
    for obj in objects:
        part = get(obj, 'ObjectID')
        source = producers.get(part.lstrip('^')) if isinstance(part, str) else None
        if source:
            module, reference = source
            choices.setdefault(module, set()).add(reference)
    return {module: next(iter(refs)) for module, refs in choices.items() if len(refs) == 1}


def icon_key(item_type, identifier, corvette=None):
    """Return the artwork shared by slots with the same resolved appearance."""
    if not isinstance(identifier, str):
        return None
    if item_type == 'Badge':
        return 'badge', {'?':'unknown', '!':'salvaged'}.get(identifier, identifier)
    key = base_id(identifier)
    if item_type == 'Product' and key in FREIGHTER_CARGO:
        variant = freighter_cargo_variant(identifier)
        if not variant:
            return 'ungraded', FREIGHTER_CARGO[key]
        key = variant
    reference = corvette.get(key) if corvette and item_type == 'Technology' else None
    reference = reference or _index().get(f'{item_type}:{key}')
    if reference:
        source, _, name = reference.partition('/')
        if source in ARCHIVES and name:
            return source, name
    return None


@lru_cache(maxsize=160)
def _pixels(source, name):
    if source == 'ungraded':
        # Keep the native family symbol, without implying a class through colour.
        original = pixels_for('Product', name + '1')
        if original is None:
            return None
        width, height, data = original
        gray = bytearray(data)
        for i in range(0, len(gray), 4):
            luminance = (54*data[i] + 183*data[i+1] + 19*data[i+2]) >> 8
            gray[i:i+3] = bytes((luminance,)) * 3
        return width, height, bytes(gray)
    archive = _archive(source)
    if archive is None:
        return None
    try:
        data = archive.read(name)
    except (KeyError, BadZipFile, CompressionError):
        return None
    size = {64 * 64 * 4: 64, 128 * 128 * 4: 128}.get(len(data))
    return (size, size, data) if size else None


def pixels_for_key(key):
    return _pixels(*key) if key else None


def pixels_for(item_type, identifier, corvette=None):
    """Return (width, height, bottom-up RGBA8 bytes), or None for unknown art."""
    return pixels_for_key(icon_key(item_type, identifier, corvette))


def clear_cache():
    _pixels.cache_clear()
    _index.cache_clear()
    _class_index.cache_clear()
    for reader in _readers.values():
        if reader is not None:
            reader.close()
    _readers.clear()
