"""Build the two viewport states from native NMS switch scenes and clips."""
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation
from bake_circuit_doors import field, geometry, pack_mesh, value, vector

PARTS = {'U_SWITCHWALL': 'wall', 'U_SWITCHBUTTON': 'button', 'U_SWITCHPRESS': 'pressurepad',
         'U_SWITCHPROX': 'proximity', 'U_TRANSISTOR1': 'transistor', 'U_TRANSISTOR2': 'transistor2'}


def clip_pose(path, joints, pressed=False):
    clip = ET.parse(path).getroot()
    frames = field(clip, 'AnimFrameData')
    # The button clip returns to rest. Select its deepest depression for the pulse.
    frame = min(frames, key=lambda f: vector(field(f, 'Translations')[0])[1]) if pressed else frames[-1]
    result = {}
    for node in field(clip, 'NodeData'):
        name = value(node, 'Node').lower()
        if name not in joints:
            continue
        def sample(channel, key):
            idx = int(value(node, key))
            values = field(frame, channel)
            if idx < len(values):
                return vector(values[idx])
            return vector(field(field(clip, 'StillFrameData'), channel)[idx-len(values)])
        mat = np.eye(4)
        mat[:3,:3] = Rotation.from_quat(sample('Rotations','RotIndex')[:4]).as_matrix() @ np.diag(sample('Scales','ScaleIndex'))
        mat[:3,3] = sample('Translations','TransIndex')
        result[name] = mat
    assert result.keys() == joints
    return result


def bake(root, output):
    directory = next(root.rglob('utilityparts/switch_proximity.scene.MXML')).parent
    packed = {}
    for pid, family in PARTS.items():
        stem = 'switch_' + family
        for on in (False, True):
            pose = {}
            if family == 'wall':
                clip = 'on' if on else 'off'
                pose = clip_pose(directory/stem/'animation'/(clip+'.anim.MXML'), {'root','switchhandle'})
            elif family == 'button' and on:
                pose = clip_pose(directory/stem/'animations/switch_button_press.anim.MXML', {'root'}, True)
            omit = {'switchoff','notconon1_'} if on else {'switchon','conon1_'}
            # This transparent native trigger volume is never visible in game.
            omit.add('pressureplate')
            chunks, = geometry(root, directory/(stem+'.scene.MXML'), 0, (), True, omit, pose)
            if family == 'proximity' and on:
                scan = [chunk for chunk in chunks if chunk[3] in ('SCANPLANE_MAT', 'ENTRANCEMARKER_MAT1')]
                assert scan
                pack_mesh(packed, 'scan_', scan)
                for material in packed['scan_mats']:
                    path = directory/stem/(material.lower()+'.material.MXML')
                    sampler = next(n for n in ET.parse(path).iter() if n.get('name')=='Map' and n.get('value'))
                    with Image.open(root/sampler.get('value').lower()) as image:
                        image.thumbnail((256,128), Image.Resampling.LANCZOS)
                        packed['scan_'+material] = np.asarray(image.convert('RGBA'))[::-1]
                chunks = [chunk for chunk in chunks if chunk[3] not in ('SCANPLANE_MAT', 'ENTRANCEMARKER_MAT1')]
            assert chunks
            pack_mesh(packed, f'{pid}{int(on)}_', chunks)
    np.savez_compressed(output, **packed)


if __name__ == '__main__':
    bake(Path(sys.argv[1]),Path(sys.argv[2]))

