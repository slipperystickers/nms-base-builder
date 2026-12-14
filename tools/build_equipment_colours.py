"""Bake face colors for the shipped multi-tool preview meshes.

Inputs: the model directory used by build_equipment_previews.py, the NMSDK
package, and the extracted game root with matching *.material.MXML, diffuse
DDS maps, *.texture.MXML and their diffuse layers. For each scene MATERIAL
extract its gDiffuseMap. For a map such as GUN.BASE.DDS also extract
GUN.TEXTURE.MBIN and the DDS referenced by its layers' TextureName fields.
Convert MBIN material/texture descriptors to MXML, retaining game paths.
Uses the same build dependencies as the mesh exporter. Fixed materials use their native UVs.
Procedural materials use a representative variant from the game definition.
The byte channel for a face identifies its dominant native palette and alt.
"""
import argparse
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import types
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

import build_equipment_previews as geometry
from build_equipment_previews import prop, value


def native(root, game_path):
    return root / game_path.replace('\\','/').lower()


def texture_list(diffuse):
    # e.g. GUN.BASE.DDS samples the BASE layer of GUN.TEXTURE.MBIN.
    path = diffuse
    while path.suffix:
        path = path.with_suffix('')
        descriptor = path.with_name(path.name+'.texture.MXML')
        if descriptor.is_file():
            return descriptor
    return None


@lru_cache(maxsize=256)
def material(root, name):
    doc = ET.parse(native(root,name).with_suffix('.MXML')).getroot()
    vector = next((prop(row,'Values') for row in prop(doc,'Uniforms_Float')
                   if value(row,'Name') == 'gMaterialColourVec4'), None)
    tint = [float(value(vector,i)) for i in 'XYZ'] if vector is not None else [1.,1.,1.]
    diffuse = next((value(row,'Map') for row in prop(doc,'Samplers')
                    if value(row,'Name') == 'gDiffuseMap'), '')
    if not diffuse:
        return tint, ()
    path = native(root,diffuse)
    descriptor = texture_list(path)
    if descriptor is None:
        return tint, ((path, None, False),)
    layers = []
    for layer in reversed(list(prop(ET.parse(descriptor).getroot(),'Layers'))):
        options = [t for t in prop(layer,'Textures') if value(t,'TextureName') and
                   float(value(t,'Probability','1')) > 0]
        if not options or float(value(layer,'Probability','1')) <= 0:
            continue
        chosen = next((t for t in options if native(root,value(t,'TextureName')) == path), options[0])
        palette = prop(chosen,'Palette')
        channel = (value(palette,'Palette'),value(palette,'ColourAlt'))
        layers.append((native(root,value(chosen,'TextureName')),
                       channel if channel[1] != 'None' else None,
                       value(chosen,'Multiply') == 'true'))
    return tint, tuple(layers or [(path, None, False)])


@lru_cache(maxsize=32)
def pixels(path):
    # The lightweight meshes cannot resolve fine decal lettering. Keep enough
    # texture detail for a stable diffuse estimate on each simplified face.
    with Image.open(path) as im:
        im = im.convert('RGBA')
        im.thumbnail((768,768), Image.Resampling.LANCZOS)
        return np.asarray(im)


def diffuse_samples(path, uv):
    tex = pixels(path)
    extent = np.array(tex.shape[1::-1])
    xy = (uv % 1)*extent - .5
    low = np.floor(xy).astype(int)
    fx,fy = (xy-low).T
    ix,iy = (low%extent).T
    jx,jy = ((low+1)%extent).T
    # NMS position-stream UVs already use the top-down DDS convention.
    return ((tex[iy,ix]*(1-fx)[:,None] + tex[iy,jx]*fx[:,None])*(1-fy)[:,None] +
            (tex[jy,ix]*(1-fx)[:,None] + tex[jy,jx]*fx[:,None])*fy[:,None])/255.


SAMPLES = np.array([[2/3,1/6,1/6], [1/6,2/3,1/6], [1/6,1/6,2/3], [1/3,1/3,1/3]])


def surface_uv(original, uv, reduced):
    if original is reduced or np.array_equal(original,reduced):
        return np.einsum('ki,fij->fkj',SAMPLES,uv).reshape(-1,2)
    samples = np.einsum('ki,fij->fkj',SAMPLES,reduced).reshape(-1,3)
    tree = cKDTree(original.mean(axis=1))
    result = []
    # Only project to faces in this native mesh; neighbouring pieces often
    # share world coordinates but carry different UV islands and materials.
    k = min(12,len(original))
    for start in range(0,len(samples),4096):
        batch = samples[start:start+4096]
        indices = tree.query(batch,k=k)[1].reshape(len(batch),k)
        tris = original[indices]
        a,b,c = tris[:,:,0],tris[:,:,1],tris[:,:,2]
        u,v,t = b-a,c-a,batch[:,None]-a
        dot = lambda m,n: np.einsum('...i,...i->...',m,n)
        uu,uvv,vv = dot(u,u),dot(u,v),dot(v,v)
        ut,vt = dot(u,t),dot(v,t)
        denom = uu*vv-uvv**2
        denom[np.abs(denom)<1.e-28] = 1.
        w1,w2 = (vv*ut-uvv*vt)/denom,(uu*vt-uvv*ut)/denom
        weights = np.maximum(np.stack([1-w1-w2,w1,w2],axis=-1),0)
        weights /= weights.sum(axis=-1,keepdims=True)
        delta = np.einsum('bkv,bkvi->bki',weights,tris)-batch[:,None]
        nearest = dot(delta,delta).argmin(axis=1)
        rows = np.arange(len(batch))
        result.append(np.einsum('bv,bvi->bi',weights[rows,nearest],uv[indices[rows,nearest]]))
    return np.concatenate(result)


def bake_faces(source, reduced, record, root, channels):
    mat, uv = record
    tint,layers = material(root,mat)
    samples = surface_uv(source,uv,reduced)
    rgb = np.ones((len(samples),3))
    coverage = {None:np.ones(len(samples))}
    for index,(path,channel,multiply) in enumerate(layers):
        rgba = diffuse_samples(path,samples)
        alpha = rgba[:,3] if index else np.ones(len(samples))
        layer = rgb*rgba[:,:3] if multiply else rgba[:,:3]
        rgb += (layer-rgb)*alpha[:,None]
        for weight in coverage.values():
            weight *= 1-alpha
        coverage.setdefault(channel,np.zeros(len(samples)))[:] += alpha
    keys = list(coverage)
    weights = np.stack([coverage[k].reshape(len(reduced),-1).mean(axis=1) for k in keys])
    for key in keys:
        if key not in channels:
            channels.append(key)
    mask = np.asarray([channels.index(k) for k in keys],np.uint8)[weights.argmax(axis=0)]
    colors = rgb.reshape(len(reduced),-1,3).mean(axis=1)*np.power(np.maximum(tint,0),1/2.2)
    return np.rint(255*np.clip(colors,0,1)).astype(np.uint8), mask


def build(models, nmsdk, appearance, meshes, output):
    ns = types.ModuleType('nmsdk')
    ns.__path__ = [str(nmsdk)]
    sys.modules['nmsdk'] = ns
    channels = [None]
    with TemporaryDirectory(dir=output.parent) as temp:
        candidate = Path(temp)/'colours.zip'
        write_assets(models, appearance, meshes, candidate, channels)
        candidate.replace(output)


def write_assets(models, appearance, meshes, candidate, channels):
    with ZipFile(meshes) as shipped, ZipFile(candidate,'w',ZIP_DEFLATED) as archive:
        def write(name, data):
            # Explicit metadata yields identical bytes across runs and host OSes.
            info = ZipInfo(name, date_time=(1980,1,1,0,0,0))
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info,data,compress_type=ZIP_DEFLATED)
        for key in shipped.namelist():
            if key.startswith('STAFF_'):
                continue
            source,model = (models/'atlasmtparts','atlasmtartemis') if key=='atlasmultitool' else (models,key)
            materials = defaultdict(list)
            def collect(group, name, uv):
                materials[group].append((name,uv))
            groups = geometry.meshes(source,model,record_uv=collect)
            pieces = groups[model]
            lod = geometry.preview_lod(pieces,8000)
            camera = geometry.mesh_camera(groups,geometry.project(groups))
            if geometry.encode_mesh(lod,camera) != shipped.read(key):
                raise ValueError(f'{key}: rebuilt geometry differs from the distributed mesh')
            baked = [bake_faces(full,reduced,record,appearance,channels)
                     for (full,_),(reduced,_),record in zip(pieces,lod,materials[model],strict=True)]
            colors,masks = map(np.concatenate,zip(*baked))
            write(key,colors.tobytes())
            write(key+'.channels',masks.tobytes())
            print(key,len(colors),'faces',len(np.unique(colors,axis=0)),'colors',flush=True)
        write('manifest.json',json.dumps({'channels':channels},separators=(',',':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('models','nmsdk','appearance','meshes','output'):
        parser.add_argument(name,type=Path)
    build(**vars(parser.parse_args()))
