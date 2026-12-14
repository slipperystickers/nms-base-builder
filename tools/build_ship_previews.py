"""Build compact reference geometry for ordinary ships from installed game archives.

Requires the same NumPy, SciPy, NMSDK and fast-simplification dependencies
as build_equipment_previews.py, plus HGPAKTool and MBINCompiler. The extraction
cache is a scratch directory. Procedural hulls choose one native assembly.
"""
import argparse
from contextlib import ExitStack
from functools import lru_cache
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import numpy as np
from scipy.spatial.transform import Rotation

from build_equipment_previews import prop, value


HULLS = (
    ('fighters/fighter_proc','fighter','Fighter'),
    ('dropships/dropship_proc','hauler','Hauler'),
    ('scientific/scientific_proc','explorer','Explorer'),
    ('shuttle/shuttle_proc','shuttle','Shuttle'),
    ('s-class/s-class_proc','exotic','Exotic'),
    ('s-class/bioparts/bioship_proc','living','Living Ship'),
    ('sailship/sailship_proc','solar','Solar Ship'),
    ('sentinelship/sentinelship_proc','interceptor','Sentinel Interceptor'),
    ('fighters/spookship','herald','Boundary Herald'),
)


def path_key(name):
    return name.replace('\\','/').lower()


class Source:
    def __init__(self, stack, pak_dir, compiler, cache):
        from hgpaktool import HGPAKFile
        self.cache = cache
        self.compiler = compiler
        self.files = {}
        for path in sorted(pak_dir.glob('*.pak')):
            pak = stack.enter_context(HGPAKFile(path))
            for name in pak.filenames:
                if name.startswith('models/common/spacecraft/'):
                    self.files[path_key(name)] = pak

    def extract(self, name):
        path = self.cache/name
        if not path.exists():
            _, data = next(iter(self.files[name].extract([name])))
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(data)
        return path

    @lru_cache(maxsize=128)
    def xml(self, name):
        path = self.extract(name)
        xml = path.with_suffix('.MXML')
        if not xml.exists():
            subprocess.run([self.compiler,'convert','-y',path],capture_output=True,check=True)
        return ET.parse(xml).getroot()

    @lru_cache(maxsize=4)
    def streams(self, name):
        from nmsdk.serialization.NMS_Structures import MBINHeader, TkGeometryData
        base = name.removesuffix('.mbin')
        with self.extract(base+'.mbin.pc').open('rb') as f:
            MBINHeader.read(f)
            geometry = TkGeometryData.read(f)
        data = self.extract(base+'.data.mbin.pc').read_bytes()
        layout = geometry.PositionVertexLayout
        pos = next(e for e in layout.VertexElements if e.SemanticID == 0)
        return {s.IdString.upper():s for s in geometry.StreamMetaDataArray}, data, layout.Stride, pos


def choices(descriptor):
    allowed = set()
    gates = {value(n,'Name').upper() for n in descriptor.iter() if n.get('value')=='TkResourceDescriptorData'}
    def visit(group):
        for section in prop(group,'List'):
            candidates = list(prop(section,'Descriptors'))
            if not candidates:
                continue
            # Use an ordinary visible part for each branch so the reference
            # shows the family's silhouette, including its wings and engines.
            node = next((c for c in candidates if not any(word in value(c,'Name').upper()
                         for word in ('NONE','EMPTY','NULL','XNEVER','XRARE'))),candidates[0])
            allowed.add(value(node,'Name').upper())
            for child in prop(node,'Children'):
                nested = prop(child,'TkModelDescriptorList')
                if nested is not None:
                    visit(nested)
    visit(descriptor)
    return gates,allowed


def read_triangles(source, filename):
    triangles = []
    def scene(file, base, inherited, ancestors):
        if file in ancestors:
            raise ValueError(f'Cyclic scene reference: {file}')
        doc = source.xml(file)
        desc = file.replace('.scene.mbin','.descriptor.mbin')
        gates,allowed = choices(source.xml(desc)) if desc in source.files else (set(),set())
        # Decisions from the parent scene's descriptor also apply to referenced parts.
        blocked = inherited | (gates - allowed)
        def attrs(node):
            return {value(a,'Name'):value(a,'Value') for a in prop(node,'Attributes')}
        geometry = path_key(attrs(doc).get('GEOMETRY',''))

        def walk(node, parent):
            name,kind = value(node,'Name').upper(),value(node,'Type')
            if name in blocked:
                return
            at = attrs(node)
            if int(at.get('LODLEVEL','0')) > 0:
                return
            transform = prop(node,'Transform')
            def axes(key):
                return [float(value(transform,key+axis)) for axis in 'XYZ']
            local = np.eye(4)
            local[:3,:3] = Rotation.from_euler('xyz',axes('Rot'),degrees=True).as_matrix() @ np.diag(axes('Scale'))
            local[:3,3] = axes('Trans')
            matrix = parent @ local
            if kind == 'MESH' and int(at.get('BATCHCOUNT','0')):
                material = at.get('MATERIAL','').upper()
                if not any(t in material for t in ('HOLOGRAM','ENGINEFLAME','TRAIL','MUZZLEFLASH',
                         'BLUME','BLOOM','FLARE','SHADOWMAT','GLOW','DECAL')):
                    streams,data,stride,pos = source.streams(geometry)
                    stream = streams[name]
                    count = int(at['BATCHCOUNT'])
                    index_width = stream.IndexDataSize//count
                    faces = np.frombuffer(data,dtype={2:'<u2',4:'<u4'}[index_width],count=count,
                                          offset=stream.VertexDataOffset+stream.IndexDataOffset).reshape(-1,3)
                    dtype = np.dtype({5131:'<f2',5126:'<f4'}[pos.Type])
                    positions = np.ndarray((stream.VertexPositionDataSize//stride,pos.Size),buffer=data,
                        dtype=dtype,offset=stream.VertexPositionDataOffset+pos.Offset,strides=(stride,dtype.itemsize))
                    points = positions[:,:3].astype(float) @ matrix[:3,:3].T + matrix[:3,3]
                    triangles.append(points[faces])
            elif kind == 'REFERENCE':
                ref = path_key(at.get('SCENEGRAPH',''))
                if (ref in source.files and ref.endswith('.scene.mbin') and
                        not any(t in ref for t in ('/cockpitinterior','/interiors/','/effects/','flame','/trails/'))):
                    scene(ref,matrix,blocked,ancestors | {file})
            for child in prop(node,'Children'):
                walk(child,matrix)
        walk(doc,base)
    scene(filename,np.eye(4),set(),set())
    return np.concatenate(triangles)


def reduce_surface(vertices, resolution):
    import fast_simplification
    # Several native submeshes overlap, and invisible detail edges can keep
    # the simplifier above its target. Weld sub-pixel seams before decimation.
    cell_size = np.ptp(vertices,axis=0).max()/resolution
    _, representatives, indices = np.unique(np.rint(vertices/cell_size).astype(np.int32),
                                  axis=0,return_index=True,return_inverse=True)
    points = vertices[representatives]
    faces = indices.reshape(-1,3)
    faces = faces[(faces[:,0]!=faces[:,1]) & (faces[:,1]!=faces[:,2]) & (faces[:,0]!=faces[:,2])]
    _, unique = np.unique(np.sort(faces,axis=1),axis=0,return_index=True)
    faces = faces[np.sort(unique)]
    if len(faces)>3600:
        points,faces = fast_simplification.simplify(points,faces,target_count=3600,agg=4)
    _, keep = np.unique(np.sort(faces,axis=1),axis=0,return_index=True)
    faces = faces[np.sort(keep)]
    used, indices = np.unique(faces,return_inverse=True)
    return points[used],indices.reshape(-1,3)


def encode(triangles):
    low,high = triangles.min(axis=(0,1)),triangles.max(axis=(0,1))
    points,faces = reduce_surface(triangles.reshape(-1,3),95)
    for resolution in (70,52,40,30):
        if len(faces) <= 6500:
            break
        # Some models contain enough intersecting ornament to prevent further
        # edge collapses. Merge nearby edges in the existing proxy.
        points,faces = reduce_surface(points[faces].reshape(-1,3),resolution)
    # Convert the native Y-up model to centered Blender coordinates.
    points = (points-(high+low)/2)*(2/max(high-low))
    points = (points[:,[0,2,1]] * [1,-1,1]).astype('<f4')
    indices = faces.astype('<u4')
    return (struct.pack('<II',len(points),len(faces))+points.tobytes()+indices.tobytes()+
            bytes([1])*len(faces))


def build(paks, compiler, nmsdk, hgpaktool, cache, output):
    ns = types.ModuleType('nmsdk')
    ns.__path__ = [str(nmsdk)]
    sys.modules['nmsdk'] = ns
    sys.path.insert(0,str(hgpaktool))
    manifest = {}
    with ExitStack() as stack, TemporaryDirectory(dir=output.parent) as scratch:
        source = Source(stack,paks,compiler,cache)
        dest = Path(scratch)/'ships.zip'
        with ZipFile(dest,'w') as bundle:
            def write(key, data):
                info = ZipInfo(key)
                info.create_system = 3
                info.external_attr = 0o644 << 16
                bundle.writestr(info,data,compress_type=ZIP_DEFLATED)
            for scene,mesh,label in HULLS:
                path = 'models/common/spacecraft/'+scene+'.scene.mbin'
                triangles = read_triangles(source,path)
                data = encode(triangles)
                write(mesh,data)
                kind = 'family' if scene.endswith('_proc') else 'fixed'
                manifest[path.upper()] = dict(mesh=mesh,label=label,kind=kind)
                print(label,len(triangles),struct.unpack_from('<II',data),flush=True)
            write('manifest.json',json.dumps(manifest,separators=(',',':')))
        dest.replace(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('paks','compiler','nmsdk','hgpaktool','cache','output'):
        parser.add_argument(key,type=Path)
    build(**vars(parser.parse_args()))
