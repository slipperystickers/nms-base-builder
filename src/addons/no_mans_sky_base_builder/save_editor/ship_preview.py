"""Bounded previews of a Corvette's saved build using BBE's bundled prefab meshes."""
from collections import OrderedDict, defaultdict
from functools import lru_cache
import json
from pathlib import Path
from time import perf_counter
from zipfile import BadZipFile, ZipFile

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from gpu_extras.presets import draw_texture_2d
from mathutils import Vector

from .. import prefab_thumbnail_worker as shells
from ..utils import materials_v2
from . import equipment_orbit as orbit, ship_core as core, ship_repair


ARCHIVE = Path(__file__).resolve().parents[1]/'resources'/'prefab_shells.bin'
HULLS = ARCHIVE.with_name('equipment_ship_previews.zip')
MAX_PARTS = 6000
MAX_TRIANGLES = 360_000
CABLES = {'U_POWERLINE', 'U_PORTALLINE', 'U_BYTEBEATLINE', 'U_PIPELINE'}
# Convert game coordinates (Y up) to the preview's screen-right, up and depth.
VIEW = np.column_stack((shells.RIGHT, np.cross(shells.EYE,shells.RIGHT), shells.EYE)).astype('f4')


@lru_cache(maxsize=1)
def hull_catalogue():
    try:
        with ZipFile(HULLS) as archive:
            return json.loads(archive.read('manifest.json'))
    except (BadZipFile,KeyError,ValueError,OSError):
        return {}


def hull_reference(ship, groups):
    path = core.get(core.get(ship,'Resource'),'Filename','').replace('\\','/').upper()
    descriptors = '+'.join(sorted(str(g).lstrip('^').upper() for g in groups))
    catalogue = hull_catalogue()
    return catalogue.get(path+'|'+descriptors) or catalogue.get(path)


def build_hull(reference, custom_parts):
    yield
    with ZipFile(HULLS) as archive:
        key = reference['mesh']
        xyz,faces,_ = orbit.decode_mesh(archive.read(key))
        # The stock hull archive uses Blender's Z-up coordinates.
        points = xyz[:,(0,2,1)].copy()
        points[:,2] *= -1
        points = points @ VIEW
        low,high = points.min(axis=0),points.max(axis=0)
        radius = np.linalg.norm(high-low)
        points = (points-(low+high)*.5)/radius
        span = np.maximum((high-low)[:2]/radius,.001)
        colours = np.empty_like(points)
        if key+'.rgb' in archive.NameToInfo:
            colours[:] = np.frombuffer(archive.read(key+'.rgb'),dtype='u1').reshape(-1,3)/255
        else:
            colours[:] = (.70,.76,.85)
    label = reference['label']
    if reference['kind']=='family':
        label += ' reference · custom parts vary' if custom_parts else ' reference · seed variants vary'
    elif reference['kind']=='custom':
        label += ' · saved components'
    else:
        label += ' · fixed hull'
    return (points,faces,colours,span),label


def simplify(points, faces, level):
    """Cluster neighboring vertices; keep complete surfaces on lower detail levels."""
    width = np.maximum(points.max(axis=0)-points.min(axis=0),.0001)
    grid = np.rint((points-points.min(axis=0))/width*level).astype('i4')
    cells = grid[:,0]+(level+1)*(grid[:,1]+(level+1)*grid[:,2])
    _,remap = np.unique(cells,return_inverse=True)
    count = np.bincount(remap)
    reduced = np.zeros((len(count),3),'f4')
    np.add.at(reduced,remap,points)
    reduced /= count[:,None]
    tris = remap[faces]
    keep = (tris[:,0]!=tris[:,1]) & (tris[:,1]!=tris[:,2]) & (tris[:,2]!=tris[:,0])
    tris = tris[keep]
    _,i = np.unique(np.sort(tris,axis=1),axis=0,return_index=True)
    return reduced,tris[i]


def build(parts, compensate):
    """Yield often so loading a new ship never builds the whole fleet on a UI event."""
    grouped = defaultdict(list)
    for i,part in enumerate(parts):
        identifier = core.get(part,'ObjectID')
        if isinstance(identifier,str):
            grouped[identifier.lstrip('^')].append(part)
        if i % 128 == 0:
            yield
    points,faces,tints = [],[],[]
    vertex_count = tri_count = shown = 0
    with ZipFile(ARCHIVE) as archive:
        meshes = {}
        for name in grouped:
            shells.mesh(archive,name,meshes)
            yield
        original_count = sum(len(rows)*len(meshes[name][1]) for name,rows in grouped.items() if meshes[name])
        budget_ratio = min(1., MAX_TRIANGLES/max(1,original_count))
        for name,rows in grouped.items():
            shell = meshes[name]
            if shell is None:
                continue
            vertices,indices = shell
            if budget_ratio < 1:
                for level in (4,2,1):
                    coarse,tri = simplify(*shell, level)
                    if len(tri):
                        vertices,indices = coarse,tri
                    if len(indices) <= len(shell[1])*budget_ratio:
                        break
            for start in range(0,len(rows),64):
                yield
                positions,ups,ats,colours = [],[],[],[]
                for row in rows[start:start+64]:
                    vectors = [core.get(row,k) for k in ('Position','Up','At')]
                    if any(not isinstance(v,(list,tuple)) or len(v)!=3 for v in vectors):
                        continue
                    if any(type(a) not in (int,float) for v in vectors for a in v):
                        continue
                    positions.append(vectors[0])
                    ups.append(vectors[1])
                    ats.append(vectors[2])
                    colours.append(core.get(row,'UserData',0))
                if not positions:
                    continue
                pos,up,at = np.asarray([positions,ups,ats],dtype='f4')
                right = np.cross(up,at)
                width,height,length = (np.linalg.norm(v,axis=1) for v in (right,up,at))
                valid = np.isfinite(pos).all(axis=1) & np.isfinite(width+height+length) & (width>0) & (length>0)
                if not valid.any():
                    continue
                pos,up,at,right = pos[valid],up[valid],at[valid],right[valid]
                width,height,length = (v[valid,None] for v in (width,height,length))
                if name in CABLES:
                    amount = length-int(compensate)
                    right *= np.sign(amount)/width
                    at *= amount/length
                else:
                    right *= height/width
                    at *= height/length
                basis = np.stack((right,up,at),axis=1)
                placed = vertices @ basis + pos[:,None,:]
                points.append((placed.reshape(-1,3) @ VIEW).astype('f4',copy=False))
                offsets = vertex_count + np.arange(len(pos),dtype='i4')*len(vertices)
                faces.append((indices.astype('i4')+offsets[:,None,None]).reshape(-1,3))
                paints = []
                for use,user_data in zip(valid,colours):
                    if use:
                        palette = materials_v2.get_palette(user_data)
                        paints.append((palette or {}).get('p',(.65,.70,.76))[:3])
                tints.append(np.repeat(np.clip(np.asarray(paints,'f4'),0,1)**(1/2.2)*.82+.18,len(vertices),axis=0))
                vertex_count += len(pos)*len(vertices)
                tri_count += len(pos)*len(indices)
                shown += len(pos)
                if tri_count > MAX_TRIANGLES:
                    return None,'Build exceeds preview budget'
    if not points:
        return None,'No matching part geometry'
    verts = np.concatenate(points)
    low,high = verts.min(axis=0),verts.max(axis=0)
    radius = float(np.linalg.norm(high-low))
    if not np.isfinite(radius) or radius<=1e-8:
        return None,'Invalid build bounds'
    verts -= (low+high)*.5
    verts /= radius
    span = np.maximum((high-low)[:2]/radius,.001)
    geometry = (verts,np.concatenate(faces),np.concatenate(tints),span)
    message = 'Build proxy' if shown==len(parts) else f'{shown:,} of {len(parts):,} parts'
    return geometry,message


class Preview:
    def __init__(self,area):
        self.area = area
        self.root = None
        self.key = None
        self.cache = OrderedDict()
        self.job = None
        self.timer = self.step
        self.model = self.batch = None
        self.stamp = None
        self.camera = orbit.Camera()
        self.expanded = False
        self.box = None
        self.message = ''

    def stop(self):
        if self.job is not None:
            self.job.close()
            self.job = None
        if bpy.app.timers.is_registered(self.timer):
            bpy.app.timers.unregister(self.timer)

    def close(self):
        self.stop()
        self.cache.clear()
        self.root = self.model = self.batch = self.texture = None
        orbit.release_target('ship')

    def select(self,s,ship):
        if self.root is not s['root']:
            self.key = None
            self.cache.clear()
            self.root = s['root']
        key = (s['context'],s['index'])
        if key == self.key:
            return
        self.stop()
        self.key = key
        self.camera = orbit.Camera()
        self.model = self.batch = self.stamp = None
        self.expanded = False
        if not core.occupied(ship):
            self.message = ''
            return
        if key in self.cache:
            self.model,self.batch,self.message = self.cache[key]
            self.cache.move_to_end(key)
            return
        if not core.corvette(ship):
            player = core.player(s['root'],s['context'])
            custom = core.get(player,'CharacterCustomisationData',[])
            slot = core.CUSTOM_SLOTS[s['index']]
            data = core.get(custom[slot],'CustomData') if isinstance(custom,list) and slot<len(custom) else None
            groups = core.get(data,'DescriptorGroups') or []
            reference = hull_reference(ship,groups)
            if reference:
                self.message = 'Loading hull geometry…'
                self.job = build_hull(reference,bool(groups))
                bpy.app.timers.register(self.timer,first_interval=.03)
            else:
                self.message = 'Custom hull models unavailable' if groups else 'No model for this ship seed'
            return
        bases = core.get(core.player(s['root'],s['context']),'PersistentPlayerBases',[])
        links = ship_repair.linked_builds(s['root'],s['context'],s['index']) if isinstance(bases,list) else []
        if len(links)!=1:
            self.message = 'No unique linked build'
            return
        base = bases[links[0]]
        parts = core.get(base,'Objects')
        if not isinstance(parts,list) or not parts:
            self.message = 'No saved build parts'
            return
        if len(parts)>MAX_PARTS:
            self.message = f'Preview limit · {MAX_PARTS:,} parts'
            return
        self.message = 'Loading part geometry…'
        version = core.get(base,'BaseVersion',4)
        self.job = build(parts,isinstance(version,(int,float)) and version>=5)
        bpy.app.timers.register(self.timer,first_interval=.03)

    def step(self):
        deadline = perf_counter()+.003
        try:
            while perf_counter()<deadline:
                next(self.job)
        except StopIteration as done:
            self.model,self.message = done.value
        except (BadZipFile,OSError,KeyError,TypeError,ValueError,IndexError,OverflowError):
            self.message = 'Preview data unavailable'
        else:
            return .01
        self.job = None
        try:
            self.area.tag_redraw()
        except ReferenceError:
            pass  # The host viewport closed while the last mesh was loading.
        return None

    def draw(self,rect,frame):
        self.box = None
        if self.model is None:
            return
        verts,indices,colours,span = self.model
        if self.batch is None:
            self.batch = batch_for_shader(orbit.shader(),'TRIS',{'pos':verts,'tint':colours},indices=indices)
            # Retain only bounds and GPU geometry for the three most recent ships.
            self.model = (None,None,None,span)
            self.cache[self.key] = (self.model,self.batch,self.message)
            if len(self.cache)>3:
                self.cache.popitem(last=False)
        x,y,w,h = rect
        scale = frame['scale']
        ox,oy = frame['origin']
        self.box = (ox+x*scale,oy+y*scale,w*scale,h*scale)
        texture_scale = min(scale,1024/w,720/h)
        size = (max(1,int(w*texture_scale)),max(1,int(h*texture_scale)))
        stamp = (self.key,size,self.camera.revision)
        if stamp != self.stamp:
            bounds = Vector((0.,0.,0.)),span
            self.texture = orbit.render_scene(self.camera,*size,'ship',bounds,self.batch.draw).texture_color
            self.stamp = stamp
        blend = gpu.state.blend_get()
        try:
            gpu.state.blend_set('ALPHA')
            draw_texture_2d(self.texture,self.box[:2],self.box[2],self.box[3])
        finally:
            gpu.state.blend_set(blend)
