"""Bake test-only power-door meshes from extracted native scene/geometry MXML and PC streams.

Usage: python bake_circuit_doors.py EXTRACT_ROOT OUTPUT.npz
The extracted root contains models/. The output uses native coordinates and UVs.
"""
import math
import re
import sys
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET
import numpy as np
from scipy.spatial.transform import Rotation


def field(node, name):
    return node.find(f"Property[@name='{name}']")


def value(node, name):
    return field(node, name).get('value')


def vector(node):
    return [float(item.get('value')) for item in node]


@lru_cache(None)
def streams(scene):
    header = ET.parse(scene.with_name(scene.name.replace('.scene.', '.geometry.'))).getroot()
    data = scene.with_name(scene.name.replace('.scene.MXML', '.geometry.data.mbin.pc')).read_bytes()
    layout = field(header, 'PositionVertexLayout')
    elements = {int(value(e,'SemanticID')): e for e in field(layout, 'VertexElements')}
    return data, int(value(layout, 'Stride')), elements, {
        value(row, 'IdString').lower(): row for row in field(header, 'StreamMetaDataArray')}


def geometry(root, scene, lod, joints=('doorjnt',), personnel=False, omit=(), local_poses=None):
    blocks = [[] for _ in range(len(joints)+1)]
    group_ids = {name: i+1 for i,name in enumerate(joints)}
    def visit_scene(path, parent):
        data, stride, elements, records = streams(path)
        def visit(node, parent, moving, hidden):
            name = value(node, 'Name').lower()
            kind = value(node, 'Type')
            hidden = hidden or 'shadow' in name or kind == 'COLLISION'
            if hidden or name == 'lightblockingvolume' or name in omit:
                return
            attributes = {value(a,'Name'):value(a,'Value') for a in field(node,'Attributes')}
            tr = vector(field(node,'Transform'))
            local = np.eye(4)
            local[:3,3] = tr[:3]
            local[:3,:3] = Rotation.from_euler('XYZ' if personnel else 'xyz',tr[3:6],degrees=True).as_matrix() @ np.diag(tr[6:])
            if local_poses and path == scene and name in local_poses:
                local = local_poses[name]
            world = parent @ local
            moving = group_ids.get(name, moving)
            ref = attributes.get('SCENEGRAPH','').lower()
            if kind == 'REFERENCE' and ('powerline_' in ref or (personnel and 'animateddoor.scene' in ref)):
                target = attributes['SCENEGRAPH'].replace('\\','/').lower()
                visit_scene((root/target).with_suffix('.MXML'),world)
            if kind == 'MESH' and name in records:
                level = re.search(r'lod([0-3])',name)
                selected = int(level[1]) if level else int(attributes.get('LODLEVEL', 0))
                if selected == lod or (path.name.startswith(('powerline_', 'animateddoor.')) and selected == 0):
                    rec = records[name]
                    def stream(semantic, dim):
                        el = elements[semantic]
                        assert value(el,'Type') in ('5131','5126')
                        dtype = '<f2' if value(el,'Type')=='5131' else '<f4'
                        size = int(value(rec,'VertexPositionDataSize'))//stride
                        off = int(value(rec,'VertexPositionDataOffset'))+int(value(el,'Offset'))
                        return np.ndarray((size,dim),dtype,buffer=data,offset=off,
                                          strides=(stride,np.dtype(dtype).itemsize)).astype('f4')
                    xyz = stream(0,3) @ world[:3,:3].T + world[:3,3]
                    uv = stream(1,2)
                    uv[:,1] = 1-uv[:,1]
                    count = int(attributes['BATCHCOUNT'])
                    size = int(value(rec,'IndexDataSize'))
                    dtype = {2:'<u2',4:'<u4'}[size//count]
                    face = np.frombuffer(data,dtype,count=count,offset=int(value(rec,'VertexDataOffset'))+int(value(rec,'IndexDataOffset'))).reshape(-1,3)
                    assert face.max()<len(xyz),(path,name,face.max(),len(xyz))
                    material = attributes['MATERIAL'].replace('\\','/').split('/')[-1].split('.')[0]
                    blocks[moving].append((xyz,face,uv,material))
            for child in field(node,'Children'):
                visit(child,world,moving,hidden)
        visit(ET.parse(path).getroot(),parent,False,False)
    visit_scene(scene,np.eye(4))
    return blocks


def pack_mesh(packed, key, chunks):
    xyz,faces,uv,slot = [],[],[],[]
    names = []
    offset = 0
    for coords,tri,tex,mat in chunks:
        if mat not in names:
            names.append(mat)
        faces.append(tri.astype('i4')+offset)
        offset += len(coords)
        xyz.append(coords)
        uv.append(tex)
        slot.extend([names.index(mat)]*len(tri))
    packed.update({key+'xyz':np.concatenate(xyz).astype('f4'),
                   key+'tri':np.concatenate(faces).astype('u2'),
                   key+'uv':np.concatenate(uv).astype('f4'),
                   key+'slot':np.asarray(slot,'u1'),key+'mats':np.array(names)})


def bake(root, output):
    directory = next(root.rglob('meshes/timber/basic_wallb_doorgarage0.scene.MXML')).parents[1]
    packed = {}
    for letter,family in dict(B='builders',T='timber',S='stone',F='fibreglass',C='concrete',M='metal',W='wood').items():
        modern = letter in 'BTSF'
        for variant in ('bmt' if modern else 'b'):
            file = f'basic_wall{variant}_doorgarage0' if modern else 'basic_garagedoor'
            scene = directory/family/(file+'.scene.MXML')
            for lod in (0,2):
                for moving, chunks in enumerate(geometry(root,scene,lod)):
                    assert chunks,(scene,lod,moving)
                    key = f'{letter}{variant}{lod}{moving}_'
                    pack_mesh(packed, key, chunks)
    clip = ET.parse(directory/'common/anims/garagedoor_open.anim.MXML').getroot()
    joint = next(n for n in field(clip,'NodeData') if value(n,'Node')=='DoorJNT')
    poses = []
    for frame in field(clip,'AnimFrameData'):
        q = vector(field(frame,'Rotations')[int(value(joint,'RotIndex'))])
        pos = vector(field(frame,'Translations')[int(value(joint,'TransIndex'))])
        assert abs(q[1])+abs(q[2])+abs(pos[0])<1e-5
        poses.append([2*math.atan2(q[0],q[3]),pos[1],pos[2]])
    packed['poses'] = np.array(poses,'f4')
    np.savez_compressed(output, **packed)


if __name__ == '__main__':
    bake(Path(sys.argv[1]),Path(sys.argv[2]))

