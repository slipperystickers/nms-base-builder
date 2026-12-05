"""Bake the native upholstered-chair idle using the seven textured character skins.

Run with background Blender, passing --research-root (the extracted native
character sources used by build_character_references.py) and --chair-clip
(the extracted 0h_sit_sofa_breathe.anim.MXML) after --. Detailed libraries
reuse the separately installed character pack's paint, normal and mask maps.
"""
import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

ADDON = Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder'
RESOURCE = ADDON / 'resources'
CHARACTERS = RESOURCE / 'hd_additions/character_references'
sys.path.insert(0, str(ADDON / 'pilot_math'))
from skinning import blender_coordinates, skin
sys.path.insert(0, str(Path(__file__).resolve().parent))
from recolour_character_references import PALETTES


def native_reader(research, clip):
    # Use the same native skeleton, descriptor and appearance-pose calculations
    # as the standing and pilot libraries. Substitute the chair idle as input.
    source = research / 'armoured_generated.py'
    definitions = source.read_text().split("bpy.ops.object.select_all(action='SELECT')", 1)[0]
    cockpit_clip = "P/'anims/interaction/cockpit'/filename"
    if definitions.count(cockpit_clip) != 1:
        raise ValueError('Unrecognised native character research source')
    definitions = definitions.replace(cockpit_clip, 'chair_clip')
    ns = {'__file__': str(source), 'chair_clip': clip}
    exec(compile(definitions, str(source), 'exec'), ns)
    return ns


def body_vertex_mask(reader, race):
    # Follow the same selected native components in skin-asset vertex order.
    # Backpack attachments include tubes and lights with unrelated mesh names,
    # hence exclude the entire branch. Autophage puts it before the body.
    selected, _ = reader['chosen'](race)
    val, attrs = reader['val'], reader['attrs']
    chunks = []

    def visit(node, excluded=False):
        name, kind = val(node, 'Name').upper(), val(node, 'Type')
        if name in reader['all_gates'] and name not in selected:
            return
        excluded = excluded or 'BACKPACK' in name or 'CAPE' in name
        if kind == 'REFERENCE':
            path = attrs(node).get('SCENEGRAPH', '').replace('\\', '/').lower()
            if path:
                target = (reader['NATIVE'] / path).with_suffix('.MXML')
                if target.is_file():
                    visit(reader['E'].parse(target).getroot(), excluded)
            return
        if kind == 'MESH':
            data = attrs(node)
            if int(data.get('LODLEVEL', '0')) > 0:
                return
            count = int(data['VERTRENDGRAPHIC']) - int(data['VERTRSTARTGRAPH']) + 1
            chunks.append(np.full(count, not excluded, dtype=bool))
        for child in reader['children'](node):
            visit(child, excluded)

    visit(reader['scene'])
    return np.concatenate(chunks)


def chair_points(reader, race):
    native_world, _ = reader['pose'](race == 'GEK_DEFAULT', race)
    source = RESOURCE / 'hd_additions/pilot_references' / f'{race}.skin.npz'
    with np.load(source, allow_pickle=False) as asset:
        globals_ = np.stack([np.array(native_world[str(joint)]).T for joint in asset['names']])
        globals_[:, 3, :3] *= float(asset.get('appearance_scale', 1))
        points = blender_coordinates(skin(asset, globals_))
        faces = asset['triangles'].copy()
    # Match the chair's facing and native anchor, including the foot height.
    points[:, :2] *= -1
    if race == 'GEK_DEFAULT':
        # GEKBODY lowers the whole sofa idle and shortens the thighs. The clip
        # has no Gek variant. Register the hips to the measured cushion and
        # the knees to the front lip, using the calibrated Anomaly in this
        # same chair. Keep the shorter lower legs and their natural foot hang.
        seated, _ = reader['pose'](False, 'ASTRO_DEFAULT')
        def joint_delta(joint, native_axis):
            names = [f'player01_{side}_leg_{joint}SHJnt' for side in ('l', 'r')]
            return np.mean([seated[n].translation[native_axis] - native_world[n].translation[native_axis]
                            for n in names])
        points[:, 1] += joint_delta('Knee', 2)
        points[:, 2] += joint_delta('Hip', 1)
    return points, faces


def chair_mesh(race, points, faces, body_mask):
    with bpy.data.libraries.load(str(CHARACTERS / f'{race}_SEATED.blend')) as (source, dest):
        dest.meshes = list(source.meshes)
    original, = dest.meshes
    if len(points) != len(body_mask) or len(original.vertices) != len(points):
        raise ValueError(f'{race} native component ordering changed: '
                         f'{len(points)} posed, {len(body_mask)} described, {len(original.vertices)} textured')
    loop_indices = np.empty(len(original.loops), np.int32)
    original.loops.foreach_get('vertex_index', loop_indices)
    if not np.array_equal(loop_indices.reshape(-1, 3), faces):
        raise ValueError(f'{race} native skin and textured mesh topology differ')
    keep = body_mask[faces[:, 0]]
    if not np.all(body_mask[faces] == keep[:, None]):
        raise ValueError(f'{race} triangle crosses body/backpack boundary')
    mesh = bpy.data.meshes.new(f'{race} chair sitting')
    remap = np.cumsum(body_mask) - 1
    mesh.from_pydata(points[body_mask].tolist(), [], remap[faces[keep]].tolist())
    uv = np.empty((len(original.loops), 2), np.float32)
    original.uv_layers.active.data.foreach_get('uv', uv.ravel())
    mesh.uv_layers.new(name='Native UV').data.foreach_set('uv', uv.reshape(-1, 3, 2)[keep].ravel())
    mat_ids = np.empty(len(original.polygons), np.int32)
    original.polygons.foreach_get('material_index', mat_ids)
    used, new_ids = np.unique(mat_ids[keep], return_inverse=True)
    for old_id in used:
        mesh.materials.append(original.materials[int(old_id)])
    mesh.polygons.foreach_set('material_index', new_ids.astype(np.int32))
    mesh.polygons.foreach_set('use_smooth', np.ones(len(mesh.polygons), bool))
    mesh.update()
    bpy.data.meshes.remove(original)
    return mesh


def render_icon(obj, destination):
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.world = bpy.data.worlds.new('Character icon ambient')
    scene.world.color = (.30, .30, .30)
    low = Vector(obj.bound_box[0])
    high = Vector(obj.bound_box[6])
    centre = (low + high) / 2
    data = bpy.data.cameras.new('Icon camera')
    camera = bpy.data.objects.new('Icon camera', data)
    scene.collection.objects.link(camera)
    camera.location = centre + Vector((2.7, -4, 1.6))
    camera.rotation_euler = (centre - camera.location).to_track_quat('-Z', 'Y').to_euler()
    data.type = 'ORTHO'
    # Measure the final silhouette in the camera plane to avoid clipping outstretched feet.
    orientation = camera.rotation_euler.to_matrix().transposed()
    vertices = [orientation @ (v.co - centre) for v in obj.data.vertices]
    x = [v.x for v in vertices]
    y = [v.y for v in vertices]
    camera.location += orientation.transposed() @ Vector(((min(x)+max(x))/2, (min(y)+max(y))/2, 0))
    data.ortho_scale = 1.12 * max(max(x)-min(x), max(y)-min(y))
    scene.camera = camera
    for name, offset, power in (('Key', (2, -3, 4), 480), ('Fill', (-3, -2, 2), 220), ('Rim', (1, 3, 4), 380)):
        light = bpy.data.lights.new(name, 'AREA')
        light.energy, light.size = power, 3
        lamp = bpy.data.objects.new(name, light)
        scene.collection.objects.link(lamp)
        lamp.location = centre + Vector(offset)
        lamp.rotation_euler = (centre - lamp.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(destination)
    bpy.ops.render.render(write_still=True)


def build(reader, race, label, colour):
    for previous in list(bpy.data.objects):
        bpy.data.objects.remove(previous, do_unlink=True)
    bpy.data.orphans_purge(do_recursive=True)
    points, faces = chair_points(reader, race)
    mask = body_vertex_mask(reader, race)
    mesh = chair_mesh(race, points, faces, mask)
    obj = bpy.data.objects.new(label + ' — Chair Sitting', mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    obj['bbe_character_reference'] = obj['reference_only'] = obj['excluded_from_nms_export'] = True
    obj['bbe_character_race'], obj['bbe_character_pose'] = race, 'CHAIR'
    obj['native_pose'], obj['native_frame'] = '0h_sit_sofa_breathe', 0
    filename = f'{race}_CHAIR.blend'
    detailed = RESOURCE / 'chair_references/detailed'
    detailed.mkdir(parents=True, exist_ok=True)
    image_paths = {}
    for material in mesh.materials:
        for node in material.node_tree.nodes:
            image = getattr(node, 'image', None)
            if image and image not in image_paths:
                name = image['bbe_character_texture']
                texture = CHARACTERS / 'textures' / name
                if not texture.is_file():
                    raise FileNotFoundError(texture)
                image_paths[image] = texture
                image.filepath = '//textures/' + name
    if not image_paths:
        raise ValueError(f'{race} missing detailed textures')
    bpy.data.libraries.write(str(detailed / filename), {obj}, fake_user=True, compress=True)
    for image, path in image_paths.items():
        image.filepath = str(path)
        image.reload()
    bpy.context.view_layer.update()
    render_icon(obj, ADDON / 'images/asset_icons' / f'BBE_CHARACTER_CHAIR_{race}.png')

    tri_count = len(mesh.polygons)
    mesh.materials.clear()
    material = bpy.data.materials.new(label + ' — Simple Reference')
    material.diffuse_color = (*colour, 1)
    material.use_nodes = True
    material.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value = material.diffuse_color
    mesh.materials.append(material)
    mesh.polygons.foreach_set('material_index', np.zeros(tri_count, np.int32))
    modifier = obj.modifiers.new('Simple chair proxy', 'DECIMATE')
    modifier.ratio = min(1, 12000 / tri_count)
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    bpy.data.libraries.write(str(RESOURCE / 'character_references' / filename), {obj}, fake_user=True, compress=True)
    print('CHAIR_ASSET', race, tri_count, len(obj.data.polygons), len(image_paths), flush=True)
    return {'race': race, 'simple': 'character_references/' + filename,
            'detailed': 'chair_references/detailed/' + filename,
            'simple_triangles': len(obj.data.polygons), 'detailed_triangles': tri_count}


def write_manifest(models):
    manifest = {
        'version': 2, 'chair': 'S_CHAIR0',
        'native_displacement': '(0, scale-1, 1.032332*(scale-1))',
        'calibrated_scale_range': [0.001, 1],
        'pose': '0h_sit_sofa_breathe frame 0; backpack/cape excluded',
        'origin': 'Native upholstered-chair anchor, shared by both qualities and standalone assets.',
        'gek_fit': 'Registered to the calibrated Anomaly hip height and knee depth. '
                   'Native Gek size is retained. Chair fit is verified in Blender.',
        'model_paths_relative_to': 'resources',
        'detailed_textures': 'Resolve each image by its bbe_character_texture filename in '
                             'the installed HD Character References pack (character_references/textures).',
        'models': models,
    }
    (RESOURCE / 'chair_references/manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    if not bpy.app.background:
        raise RuntimeError('Run the asset generator in a fresh background Blender process')
    parser = argparse.ArgumentParser()
    parser.add_argument('--research-root', type=Path, required=True)
    parser.add_argument('--chair-clip', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if args.chair_clip.name.lower() != '0h_sit_sofa_breathe.anim.mxml':
        parser.error('Expected the native 0h_sit_sofa_breathe clip')
    reader = native_reader(args.research_root.resolve(), args.chair_clip.resolve())
    labels = {'ASTRO_DEFAULT': 'Anomaly', 'ASTRO_ARMOURED': 'Armoured Anomaly', 'GEK_DEFAULT': 'Gek',
              'KORVAX_DEFAULT': 'Korvax', 'VYKEEN_DEFAULT': "Vy'keen", 'FOURTH_DEFAULT': 'Traveller',
              'BUI_DEFAULT': 'Autophage'}
    write_manifest([build(reader, race, label, PALETTES[race][0]) for race, label in labels.items()])
