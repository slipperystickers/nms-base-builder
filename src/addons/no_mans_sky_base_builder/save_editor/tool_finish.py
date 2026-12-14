"""Apply the native diffuse finish and explicit saved tints to multi-tool preview faces."""
from functools import lru_cache
import json
from pathlib import Path
from typing import NamedTuple
from zipfile import ZipFile

import numpy as np

from . import ship_core as core


ARCHIVE = Path(__file__).resolve().parents[1] / 'resources' / 'equipment_preview_colours.zip'


class ToolFinish(NamedTuple):
    tints: tuple


@lru_cache(maxsize=1)
def palette_channels():
    with ZipFile(ARCHIVE) as archive:
        channels = json.loads(archive.read('manifest.json'))['channels']
    return {tuple(pair): index for index, pair in enumerate(channels) if pair}


def saved_finish(custom):
    rows = core.get(custom, 'Colours') or ()
    tints = {}
    channels = palette_channels() if rows else {}
    for row in rows:
        palette = core.get(row, 'Palette')
        index = channels.get((core.get(palette, 'Palette'), core.get(palette, 'ColourAlt')))
        rgb = core.get(row, 'Colour')
        if index is None or core.get(palette, 'Index', -1) != -1 or not isinstance(rgb, (tuple,list)):
            continue
        if len(rgb) >= 3 and all(isinstance(v,(int,float)) and np.isfinite(v) for v in rgb[:3]):
            tints[index] = tuple(rgb[:3])
    return ToolFinish(tuple(sorted(tints.items())))


@lru_cache(maxsize=16)
def baked_faces(part):
    with ZipFile(ARCHIVE) as archive:
        colours = np.frombuffer(archive.read(part), dtype=np.uint8).reshape(-1,3)
        channels = np.frombuffer(archive.read(part+'.channels'), dtype=np.uint8)
    return colours, channels


def face_colours(part, finish):
    diffuse, channels = baked_faces(part)
    colours = diffuse.astype(np.float32) / 255
    for index, rgb in finish.tints:
        mask = channels == index
        if np.any(mask):
            shade = colours[mask].max(axis=1, keepdims=True)
            tint = np.power(np.clip(np.asarray(rgb,np.float32),0,1),1/2.2)
            colours[mask] = shade * tint
    return colours
