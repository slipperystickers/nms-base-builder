"""Bake BUILDDOOR's nested rigid parts and native open clip from extracted NMS data."""
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation
from bake_circuit_doors import field, geometry, pack_mesh, value, vector


JOINTS = ('rightdoorjnt', 'leftdoorjnt', 'lockjnt', 'dooropen', 'doorclose')


def bind_matrix(node):
    tr = vector(field(node, 'Transform'))
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_euler('XYZ', tr[3:6], degrees=True).as_matrix() @ np.diag(tr[6:])
    matrix[:3, 3] = tr[:3]
    return matrix


def bake(root, output):
    scene = next(root.rglob('buildableparts/door.scene.MXML'))
    directory = scene.parent
    clip = ET.parse(directory/'anims/door/door_open.anim.MXML').getroot()
    rig = ET.parse(directory/'animateddoor.scene.MXML').getroot()
    instance = next(n for n in field(ET.parse(scene).getroot(), 'Children') if value(n, 'Name') == 'Door')
    tracks = {value(n, 'Node').lower(): n for n in field(clip, 'NodeData')}
    still = field(clip, 'StillFrameData')
    poses = []
    for frame in field(clip, 'AnimFrameData'):
        transforms = {}
        def visit(node, parent_bind, parent_pose):
            name = value(node, 'Name').lower()
            local = bind_matrix(node)
            bind = parent_bind @ local
            if name in tracks:
                def sample(channel, index):
                    idx = int(value(tracks[name], index))
                    animated = field(frame, channel)
                    item = animated[idx] if idx < len(animated) else field(still, channel)[idx-len(animated)]
                    return vector(item)
                local = np.eye(4)
                local[:3, :3] = Rotation.from_quat(sample('Rotations', 'RotIndex')[:4]).as_matrix()
                assert np.allclose(sample('Scales', 'ScaleIndex'), 1, atol=1e-5)
                local[:3, 3] = sample('Translations', 'TransIndex')
            pose = parent_pose @ local
            if name in JOINTS:
                delta = pose @ np.linalg.inv(bind)
                transforms[name] = [*delta[:3, 3], *Rotation.from_matrix(delta[:3,:3]).as_euler('xyz')]
            for child in field(node, 'Children'):
                visit(child, bind, pose)
        visit(rig, bind_matrix(instance), bind_matrix(instance))
        poses.append([transforms[name] for name in JOINTS])
    poses = np.array(poses, 'f4')
    poses[:,:,3:] = np.unwrap(poses[:,:,3:], axis=0)
    packed = {'poses': poses}
    for lod in (0,2):
        for group, chunks in enumerate(geometry(root, scene, lod, JOINTS, personnel=True)):
            assert chunks, (lod, group)
            pack_mesh(packed, f'BUILDDOOR{lod}{group}_', chunks)
    np.savez_compressed(output, **packed)


if __name__ == '__main__':
    bake(Path(sys.argv[1]), Path(sys.argv[2]))

