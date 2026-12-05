"""Local switch poses, indicator surfaces and the proximity scanner in Test Circuit."""
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from . import circuit_test as sim
from .circuit_doors import BANK
from .utils import mirror_pivot

MODELS = {sim.BUTTON, sim.SWITCH, sim.PROX, sim.PRESSURE, sim.AUTO, sim.INV}
LIGHTS = {'LIGHTS_TEST2': (1., .055, .025, 1.), 'GREEN1': (.12, 1., .22, 1.)}


class SwitchPreview:
    def __init__(self):
        self.devices = {}
        self.surfaces = {}
        self.batches = {}
        self.scan_layers = []
        self.scan_gpu = []

    def build(self, study, geometry):
        devices = [o for o in study.switches if study.ids[o] in MODELS and o.type == 'MESH']
        if not devices:
            return
        groups = {}
        with np.load(BANK.with_name('circuit_switches.npz'), allow_pickle=False) as bank:
            for obj in devices:
                pid = study.ids[obj]
                pair = []
                pivot = mirror_pivot.pivot(pid) if mirror_pivot.is_normalized(obj) else Vector()
                for state in (False, True):
                    key = f'{pid}{int(state)}_'
                    source = geometry.source(bank, key, obj)
                    cache = source, tuple(pivot)
                    if cache not in groups:
                        group = geometry.new_group('BBE circuit switch pose')
                        group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
                        node = group.nodes.new('GeometryNodeObjectInfo')
                        node.inputs['Object'].default_value = source
                        result = node.outputs['Geometry']
                        if pivot.length_squared:
                            offset = group.nodes.new('GeometryNodeTransform')
                            offset.inputs['Translation'].default_value = pivot
                            group.links.new(result, offset.inputs['Geometry'])
                            result = offset.outputs['Geometry']
                        group.links.new(result, group.nodes.new('NodeGroupOutput').inputs['Geometry'])
                        groups[cache] = group
                    pair.append(groups[cache])
                    if (pid, state) not in self.surfaces:
                        surfaces = []
                        tris, slots = bank[key+'tri'], bank[key+'slot']
                        xyz = bank[key+'xyz']
                        for i, name in enumerate(bank[key+'mats']):
                            if name in LIGHTS:
                                surfaces.append((LIGHTS[name], xyz[tris[slots == i]].reshape(-1,3)))
                        if pid == sim.PROX and state:
                            for index, material in enumerate(bank['scan_mats']):
                                faces = bank['scan_tri'][bank['scan_slot'] == index]
                                self.scan_layers.append((bank['scan_'+material], bank['scan_xyz'],
                                                         bank['scan_uv'], faces))
                        self.surfaces[pid, state] = surfaces
                modifier = obj.modifiers.new('Circuit test switch', 'NODES')
                modifier.show_render = modifier.show_in_editmode = False
                obj.modifiers.move(len(obj.modifiers)-1, 0)
                self.devices[obj] = (modifier, pair, pivot)
        self.sync(study)

    def sync(self, study):
        for obj, (modifier, pair, _) in self.devices.items():
            group = pair[study.visual_state(obj)]
            if modifier.node_group != group:
                modifier.node_group = group

    def draw(self, ctx, study, shader):
        if self.scan_layers and not self.scan_gpu:
            image_shader = gpu.shader.from_builtin('IMAGE')
            for rgba, xyz, uv, faces in self.scan_layers:
                pixels = rgba.astype('f4') / 255
                pixels[:,:,3] *= .55
                h, w = pixels.shape[:2]
                buffer = gpu.types.Buffer('FLOAT', pixels.size, pixels.ravel())
                texture = gpu.types.GPUTexture((w,h), format='RGBA16F', data=buffer)
                batch = batch_for_shader(image_shader, 'TRIS', {'pos':xyz, 'texCoord':uv}, indices=faces.astype('i4'))
                self.scan_gpu.append((image_shader, texture, batch))
            self.scan_layers.clear()
        blend = gpu.state.blend_get()
        eye = ctx.region_data.view_rotation @ Vector((0,0,1))
        lift = Matrix.Translation(eye * .001)
        try:
            gpu.state.blend_set('ALPHA')
            for obj, (_, _, pivot) in self.devices.items():
                if not obj.visible_get(view_layer=ctx.view_layer, viewport=ctx.space_data):
                    continue
                key = study.ids[obj], study.visual_state(obj)
                if key not in self.batches:
                    self.batches[key] = [(color, batch_for_shader(shader, 'TRIS', {'pos': vertices}))
                                         for color, vertices in self.surfaces[key]]
                with gpu.matrix.push_pop():
                    gpu.matrix.multiply_matrix(lift @ obj.matrix_world @ Matrix.Translation(pivot))
                    shader.bind()
                    for color, batch in self.batches[key]:
                        shader.uniform_float('color', color)
                        batch.draw(shader)
                    if key == (sim.PROX, True):
                        for image_shader, texture, batch in self.scan_gpu:
                            image_shader.bind()
                            image_shader.uniform_sampler('image', texture)
                            batch.draw(image_shader)
        finally:
            gpu.state.blend_set(blend)

