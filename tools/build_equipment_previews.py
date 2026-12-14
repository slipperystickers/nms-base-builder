"""Render orthographic model references from an extracted NMS multitool directory.

Takes the directory containing *.scene.MXML and *.geometry*.mbin.pc, the
NMSDK nmsdk package directory, and an output ZIP. Uses Pillow, NumPy and SciPy.
Use --meshes to export indexed triangle geometry for interactive previews.
This optional build step uses fast-simplification 0.2.
Textures and the game's procedural variant RNG are not reproduced.
"""
import argparse
from collections import defaultdict
import math
from pathlib import Path
import re
import struct
import sys
import types
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation

WIDTH, HEIGHT = 480, 192
STAFF_GATE = re.compile(r'_STAFF(HEAD|CORE|POLE)_([1-7]A?)$')


def prop(node, key):
    return node.find(f"Property[@name='{key}']")


def value(node, key, default=''):
    match = prop(node, key)
    return match.get('value', default) if match is not None else default


def default_nodes(file):
    root = ET.parse(file).getroot()
    gates = {value(n, 'Name').upper() for n in root.iter() if n.get('value') == 'TkResourceDescriptorData'}
    selected = set()
    def descend(group):
        for block in prop(group, 'List'):
            options = list(prop(block, 'Descriptors'))
            chosen = next((n for n in options if value(n, 'Name').upper() == '_MULTITOOL_NORMAL'), None)
            if chosen is None:
                chosen = next((n for n in options if not any(k in value(n, 'Name').upper()
                              for k in ('_NULL', '_EMPTY','_NONE', 'XRARE'))), options[0])
            selected.add(value(chosen,'Name').upper())
            for child in prop(chosen,'Children'):
                nested = prop(child,'TkModelDescriptorList')
                if nested is not None:
                    descend(nested)
    descend(root)
    return gates, selected


def palette_channel(material):
    name = material.upper().split('\\')[-1]
    if any(t in name for t in ('CRYSTAL','GLOW','LIGHT','LIQUID')): return 2
    if any(t in name for t in ('DARK','STRAP','DETAIL')): return 4
    if any(t in name for t in ('METAL','RUST','GREEBLE')): return 5
    if any(t in name for t in ('ROBOT','TILE','PET')): return 3
    return 1


def meshes(directory, model, *, record_uv=None):
    from nmsdk.serialization.NMS_Structures import MBINHeader, TkGeometryData
    descriptor = directory / (model+'.descriptor.MXML')
    gates, selected = default_nodes(descriptor) if descriptor.exists() else (set(),set())
    with (directory / (model+'.geometry.mbin.pc')).open('rb') as file:
        MBINHeader.read(file)
        geometry = TkGeometryData.read(file)
    layout = geometry.PositionVertexLayout
    position = next(e for e in layout.VertexElements if e.SemanticID == 0)
    dtype = {5131:np.float16,5126:np.float32}[position.Type]
    raw = (directory / (model+'.geometry.data.mbin.pc')).read_bytes()
    streams = {m.IdString.upper():m for m in geometry.StreamMetaDataArray}
    groups = defaultdict(list)

    def walk(node, parent, group):
        name, typ = value(node,'Name').upper(), value(node,'Type')
        match = STAFF_GATE.fullmatch(name) if model == 'staffmultitool' else None
        if match:
            group = 'STAFF_'+'_'.join(match.groups())
        elif name in gates and name not in selected:
            return
        transform = prop(node,'Transform')
        matrix = np.eye(4)
        xyz = lambda axis: [float(value(transform, axis+a)) for a in 'XYZ']
        matrix[:3,3] = xyz('Trans')
        matrix[:3,:3] = Rotation.from_euler('xyz', xyz('Rot'), degrees=True).as_matrix() @ np.diag(xyz('Scale'))
        matrix = parent @ matrix
        if typ == 'MESH' and (group or model != 'staffmultitool'):
            attrs = {value(a,'Name'):value(a,'Value') for a in prop(node,'Attributes')}
            mat = attrs.get('MATERIAL','')
            stream = streams.get(name)
            if stream and int(attrs.get('LODLEVEL',0)) == 0 and 'HOLOGRAM' not in mat:
                count = stream.VertexPositionDataSize//layout.Stride
                verts = np.ndarray((count,position.Size),dtype=dtype,buffer=raw,
                                   offset=stream.VertexPositionDataOffset+position.Offset,
                                   strides=(layout.Stride,np.dtype(dtype).itemsize))[:,:3]
                points = verts.astype(float) @ matrix[:3,:3].T + matrix[:3,3]
                count = int(attrs['BATCHCOUNT'])
                if count:
                    stride = stream.IndexDataSize//count
                    inds = np.frombuffer(raw, dtype={2:np.uint16,4:np.uint32}[stride],
                                         count=count, offset=stream.VertexDataOffset+stream.IndexDataOffset)
                    groups[group or model].append((points[inds].reshape(-1,3,3), palette_channel(mat)))
                    if record_uv:
                        element = next(e for e in layout.VertexElements if e.SemanticID == 1)
                        uv_type = {5131:np.float16, 5126:np.float32}[element.Type]
                        uv = np.ndarray((len(points),element.Size),dtype=uv_type,buffer=raw,
                                        offset=stream.VertexPositionDataOffset+element.Offset,
                                        strides=(layout.Stride,np.dtype(uv_type).itemsize))
                        record_uv(group or model, mat, uv[inds,:2].astype(float).reshape(-1,3,2))
        for child in prop(node,'Children'):
            walk(child,matrix,group)
    walk(ET.parse(directory / (model+'.scene.MXML')).getroot(), np.eye(4), '')
    return groups


def project(groups):
    """Fit all staff parts to one camera so any combination shares its sockets."""
    all_points = np.concatenate([ts.reshape(-1,3) for pieces in groups.values() for ts,_ in pieces])
    center = (all_points.max(axis=0)+all_points.min(axis=0))/2
    along = np.linalg.svd((all_points-center)[::10], full_matrices=False)[2][0]
    # Longest native dimension runs left to right for narrow inspector cards.
    perp = np.array([0.,1.,0.])
    if abs(perp @ along) > .85:
        perp = np.array([0.,0.,1.])
    depth = np.cross(along,perp)
    depth /= np.linalg.norm(depth)
    up = np.cross(depth,along)
    if any(k.startswith('STAFF_HEAD_') for k in groups):
        head = np.concatenate([ts.reshape(-1,3) for ts,_ in groups['STAFF_HEAD_1']]).mean(axis=0)
        if (head-center) @ along < 0: along *= -1
    pitch, roll = .25, .17
    normal = depth*math.cos(pitch) + up*math.sin(pitch)
    up = up*math.cos(pitch) - depth*math.sin(pitch)
    basis = np.vstack((along*math.cos(roll)-up*math.sin(roll), along*math.sin(roll)+up*math.cos(roll), normal))
    coords = (all_points-center) @ basis.T
    hi,lo = coords.max(axis=0),coords.min(axis=0)
    scale = min((WIDTH-12)/(hi[0]-lo[0]), (HEIGHT-10)/(hi[1]-lo[1]))
    return center,basis,(hi+lo)[:2]/2,scale


def render(pieces, camera):
    center,basis,offset,scale = camera
    tris = np.concatenate([ts for ts,_ in pieces])
    channels = np.concatenate([np.full(len(ts),kind) for ts,kind in pieces])
    p = (tris-center) @ basis.T
    normals = np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])
    normals /= np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1.e-12)
    normals *= np.where(normals[:,2:] < 0,-1,1)
    light = np.clip(.52 + normals @ np.array([-.22,.52,.31]), .24,1.)
    p[:,:,:2] = (p[:,:,:2]-offset)*scale*[1,-1]+[WIDTH/2,HEIGHT/2]
    coords = np.rint(p[:,:,:2]).astype(int).reshape(-1,6)
    im = Image.new('RGBA',(WIDTH,HEIGHT))
    draw = ImageDraw.Draw(im)
    # Store intensity and material channel separately for recolouring in BBE.
    for i in np.argsort(p[:,:,2].mean(axis=1)):
        draw.polygon(coords[i].tolist(), fill=(int(light[i]*255),int(channels[i]),0,255))
    return im


def mesh_camera(groups, camera):
    # Fit every interchangeable component with one transform. Centering the
    # head, core and pole separately would destroy the game's assembly offsets.
    center, basis = camera[:2]
    points = np.concatenate([ts.reshape(-1,3) for pieces in groups.values() for ts,_ in pieces])
    projected = (points-center) @ basis.T
    low, high = projected.min(axis=0), projected.max(axis=0)
    return center, basis, (low+high)/2, 2/(high-low).max()


def preview_lod(pieces, triangle_budget):
    import fast_simplification
    ratio = triangle_budget / sum(len(ts) for ts,_ in pieces)
    if ratio >= 1:
        return pieces
    result = []
    for triangles, channel in pieces:
        # Reduce each native mesh separately so small parts retain their
        # silhouette and no collapse can cross a material or attachment seam.
        target = max(32, round(len(triangles)*ratio))
        if target < len(triangles):
            points, faces = np.unique(triangles.reshape(-1,3),axis=0,return_inverse=True)
            points, faces = fast_simplification.simplify(points,faces.reshape(-1,3),target_count=target,agg=2)
            if len(faces):
                triangles = points[faces]
        result.append((triangles,channel))
    return result


def encode_mesh(pieces, camera):
    """Counts, float32 XYZ, uint32 triangle indices, and one palette byte per face."""
    center,basis,offset,scale = camera
    triangles = np.concatenate([ts for ts,_ in pieces])
    points = (((triangles.reshape(-1,3)-center) @ basis.T-offset)*scale).astype('<f4')
    points, indices = np.unique(points, axis=0, return_inverse=True)
    indices = indices.reshape(-1,3).astype('<u4')
    if np.linalg.det(basis) < 0:
        indices = indices[:,[0,2,1]]
    channels = np.concatenate([np.full(len(ts),kind,np.uint8) for ts,kind in pieces])
    return (struct.pack('<II',len(points),len(indices)) + points.tobytes()
            + indices.tobytes() + channels.tobytes())


def build(directory, nmsdk, output, mesh_output=False):
    pkg = types.ModuleType('nmsdk')
    pkg.__path__ = [str(nmsdk)]
    sys.modules['nmsdk'] = pkg
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for file in sorted(directory.glob('*.descriptor.MXML')):
            model = file.name.split('.')[0]
            if 'multitool' not in model and model != 'gravitygun': continue
            # The Atlantid resource delegates its three variants to referenced scenes.
            if model == 'atlasmultitool':
                groups = meshes(directory/'atlasmtparts', 'atlasmtartemis')
                groups = {model: [piece for pieces in groups.values() for piece in pieces]}
            else:
                groups = meshes(directory, model)
            camera = project(groups)
            if mesh_output:
                camera = mesh_camera(groups,camera)
            for key,pieces in groups.items():
                if mesh_output:
                    lod = preview_lod(pieces, 2800 if key.startswith('STAFF_') else 8000)
                    archive.writestr(key, encode_mesh(lod,camera))
                    continue
                im = render(pieces,camera)
                if not im.getbbox(): raise ValueError(key)
                # Raw bottom-up RGBA is directly readable by Blender's Python without Pillow.
                archive.writestr(key, im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('directory','nmsdk','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--meshes',action='store_true',help='Write the interactive mesh archive')
    args = parser.parse_args()
    build(args.directory,args.nmsdk,args.output,args.meshes)

