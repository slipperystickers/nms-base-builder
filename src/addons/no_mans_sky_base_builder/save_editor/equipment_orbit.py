"""Interactive native mesh preview shared by the equipment panel and staff builder."""
from functools import lru_cache
from pathlib import Path
import struct
from zipfile import ZipFile

import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from gpu_extras.presets import draw_texture_2d
from mathutils import Matrix, Quaternion, Vector
from . import tool_finish


ARCHIVE = Path(__file__).resolve().parents[1] / 'resources' / 'equipment_preview_meshes.zip'
_targets = {}


class Camera:
    def __init__(self, angle=0):
        self.rotation = Quaternion((0, 0, 1), angle)
        self.zoom = 1.
        self.center = Vector((0., 0.))
        self.drag = None
        self.revision = 0

    def input(self, event, x, y, box):
        bx, by, w, h = box
        inside = bx <= x <= bx+w and by <= y <= by+h
        if self.drag is not None:
            button, last_x, last_y = self.drag
            if event.type == 'MOUSEMOVE':
                dx, dy = x-last_x, y-last_y
                self.drag = button, x, y
                if button == 'LEFTMOUSE':
                    # The projection stores its center as a fraction of the preview.
                    self.center += Vector((dx/w, dy/h))
                else:
                    # Screen-relative trackball for the horizontal staff.
                    speed = 4.0/max(100,min(w,h))
                    self.rotation = Quaternion((0,1,0),dx*speed) @ Quaternion((1,0,0),-dy*speed) @ self.rotation
                    self.rotation.normalize()
                self.revision += 1
            elif event.type in ('WINDOW_DEACTIVATE','ESC') or (event.type==button and event.value=='RELEASE'):
                self.drag = None
            return True
        if not inside:
            return False
        if event.type in ('LEFTMOUSE','RIGHTMOUSE') and event.value == 'PRESS':
            self.drag = event.type, x, y
            return True
        if event.type in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE') and event.value=='PRESS':
            new_zoom = min(12.,max(.35,self.zoom * (1.2 if event.type=='WHEELUPMOUSE' else 1/1.2)))
            cursor = Vector(((x-bx)/w-.5,(y-by)/h-.5))
            self.center = cursor + (self.center-cursor)*(new_zoom/self.zoom)
            self.zoom = new_zoom
            self.revision += 1
            return True
        return False


@lru_cache(maxsize=40)
def mesh(part):
    with ZipFile(ARCHIVE) as archive:
        try:
            raw = archive.read(part)
        except KeyError:
            return None
    return decode_mesh(raw)


def decode_mesh(raw):
    n,t = struct.unpack_from('<II',raw)
    points = np.frombuffer(raw,'<f4',3*n,8).reshape(-1,3)
    faces = np.frombuffer(raw,'<u4',3*t,8+12*n).reshape(-1,3)
    channels = np.frombuffer(raw,'u1',t,8+12*n+12*t)
    return points,faces,channels


@lru_cache(maxsize=1)
def shader():
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant('MAT4','camera')
    info.push_constant('MAT4','projection')
    info.vertex_in(0,'VEC3','pos')
    info.vertex_in(1,'VEC3','tint')
    stage = gpu.types.GPUStageInterfaceInfo('bbe_equipment_face')
    stage.smooth('VEC3','point')
    stage.flat('VEC3','colour')
    info.vertex_out(stage)
    info.fragment_out(0,'VEC4','outColour')
    info.vertex_source("void main(){point=(camera*vec4(pos,1)).xyz;colour=tint;gl_Position=projection*vec4(point,1);}")
    info.fragment_source("""void main(){
        vec3 n=normalize(cross(dFdx(point),dFdy(point)));
        if(n.z<0.0) n=-n;
        float light=clamp(.55+dot(n,vec3(-.22,.48,.30)),.24,1.);
        outColour=vec4(colour*light,1.);
    }""")
    return gpu.shader.create_from_info(info)


@lru_cache(maxsize=32)
def geometry(part, palette):
    vertices,faces,channels = mesh(part)
    if isinstance(palette, tool_finish.ToolFinish):
        face_colours = tool_finish.face_colours(part,palette)
    else:
        colours = .18+.82*np.clip(np.asarray(palette,np.float32),0,1)**(1/2.2)
        face_colours = colours[channels-1]
    return batch_for_shader(shader(),'TRIS',{'pos':vertices[faces.ravel()],
                            'tint':np.repeat(face_colours,3,axis=0)})


@lru_cache(maxsize=48)
def framing(parts, angle):
    meshes = [mesh(p) for p in parts]
    if any(m is None for m in meshes):
        return None
    points = np.concatenate([m[0] for m in meshes])
    bounds = (points.min(axis=0)+points.max(axis=0))*.5
    rotated = (points-bounds) @ np.asarray(Quaternion((0,0,1),angle).to_matrix()).T
    return Vector(bounds.tolist()), np.maximum(np.ptp(rotated,axis=0)[:2],.001)


def render(key, camera, w, h, kind, angle=0):
    parts, palette = key
    bounds = framing(parts, angle)
    if bounds is None:
        return None
    def draw_parts(program):
        for part in parts:
            geometry(part,palette).draw(program)
    return render_scene(camera,w,h,kind,bounds,draw_parts)


def render_scene(camera, w, h, kind, bounds, draw_geometry):
    w,h = max(1,int(w)),max(1,int(h))
    viewport, scissor = gpu.state.viewport_get(),gpu.state.scissor_get()
    scope = _targets.get(kind)
    if scope is None or (scope.texture_color.width,scope.texture_color.height)!=(w,h):
        scope = _targets[kind] = PreviewTarget(w,h)
    center, span = bounds
    factor = .92*min(w/span[0],h/span[1])*camera.zoom
    transform = camera.rotation.to_matrix().to_4x4() @ Matrix.Translation(-center)
    project = Matrix.Diagonal((2*factor/w,2*factor/h,-.22,1.))
    project[0][3], project[1][3] = 2*camera.center.x, 2*camera.center.y
    depth,mask,blend = gpu.state.depth_test_get(),gpu.state.depth_mask_get(),gpu.state.blend_get()
    try:
        with scope.framebuffer.bind():
            gpu.state.viewport_set(0,0,w,h)
            gpu.state.scissor_set(0,0,w,h)
            gpu.state.depth_test_set('LESS')
            gpu.state.depth_mask_set(True)
            gpu.state.blend_set('NONE')
            gpu.state.active_framebuffer_get().clear(color=(0,0,0,0),depth=1.)
            program=shader()
            program.bind()
            program.uniform_float('camera',transform)
            program.uniform_float('projection',project)
            draw_geometry(program)
    finally:
        gpu.state.viewport_set(*viewport)
        gpu.state.scissor_set(*scissor)
        gpu.state.depth_test_set(depth)
        gpu.state.depth_mask_set(mask)
        gpu.state.blend_set(blend)
    return scope


class PreviewTarget:
    """Keep texture allocation independent of the active viewport framebuffer."""
    def __init__(self,width,height):
        self.texture_color = gpu.types.GPUTexture((width,height),format='RGBA8')
        self.depth = gpu.types.GPUTexture((width,height),format='DEPTH_COMPONENT32F')
        self.framebuffer = gpu.types.GPUFrameBuffer(depth_slot=self.depth,color_slots=(self.texture_color,))


def draw(key, camera, rect, frame):
    x,y,w,h = rect
    scale = frame['scale']
    ox,oy = frame['origin']
    target = render(key,camera,w*scale,h*scale,'manager')
    if target:
        draw_texture_2d(target.texture_color,(ox+x*scale,oy+y*scale),w*scale,h*scale)


def clear():
    tool_finish.baked_faces.cache_clear()
    tool_finish.palette_channels.cache_clear()
    geometry.cache_clear()
    shader.cache_clear()
    mesh.cache_clear()
    framing.cache_clear()
    _targets.clear()


def release_target(kind):
    _targets.pop(kind,None)
