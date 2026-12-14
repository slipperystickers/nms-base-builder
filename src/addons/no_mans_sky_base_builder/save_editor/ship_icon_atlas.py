"""Batch the current inventory page into one texture in the manager's draw context."""
from math import ceil, isqrt

from . import ship_inventory_art as art


def pack_pixels(images):
    """Pack native bottom-up RGBA rows and give each image its texel-center bounds."""
    import numpy as np

    if not images:
        return None, {}
    columns = isqrt(len(images) - 1) + 1
    rows = ceil(len(images) / columns)
    cell_width = max(width for width, _, _ in images.values())
    cell_height = max(height for _, height, _ in images.values())
    atlas_width, atlas_height = cell_width * columns, cell_height * rows
    atlas = np.zeros((atlas_height, atlas_width, 4), dtype=np.uint8)
    bounds = {}
    for index, (key, (width, height, data)) in enumerate(images.items()):
        x, y = index % columns * cell_width, index // columns * cell_height
        atlas[y:y+height, x:x+width] = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4)
        bounds[key] = ((x+.5)/atlas_width, (y+.5)/atlas_height,
                       (x+width-.5)/atlas_width, (y+height-.5)/atlas_height)
    return atlas, bounds


def for_grid(session, items):
    """Keep one visible atlas per manager session. Reordering slots only changes their quads."""
    import gpu
    import numpy as np

    requested = dict.fromkeys(entry[0] for entry in items)
    cached = session.get('inventory_icon_atlas')
    if cached is not None and requested.keys() <= cached['requests']:
        return cached
    images = {}
    for key in requested:
        pixels = art.pixels_for_key(key)
        if pixels is not None:
            images[key] = pixels
    atlas, bounds = pack_pixels(images)
    texture = None
    if atlas is not None:
        # GPUTexture creation expects a FLOAT buffer. The texture itself is RGBA8.
        values = atlas.astype(np.float32).ravel()
        values *= 1.0 / 255.0
        texture = gpu.types.GPUTexture((atlas.shape[1], atlas.shape[0]), format='RGBA8',
                                       data=gpu.types.Buffer('FLOAT', values.size, values))
    cached = dict(requests=frozenset(requested), bounds=bounds, texture=texture)
    session['inventory_icon_atlas'] = cached
    return cached
