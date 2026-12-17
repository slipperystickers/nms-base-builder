"""Native base/freighter snap frames; only the selected pair is evaluated.

Locator suffixes identify instances, not connection types. For example
CubeRoom_Out_Front mates with CubeRoom_In, using both authored child frames.
Coincident locators share a marker; clicking cycles all compatible placements.
"""
from collections import defaultdict, namedtuple
from functools import lru_cache
import json
from pathlib import Path
import re
from mathutils import Matrix
from .utils import curve_pivot, mirror_pivot

CACHE = {}
# These use a shape-aware assembly/cable system with different display meshes.
PIPE_PARTS = frozenset({'PIPE', 'PIPESHAPE', 'CURVEPIPESHAPE', 'BASE_BUBPIPE', 'BASE_BUBPIPE_L'})
SPECIAL = {'BASE_BUBPIPE', 'U_POWERLINE', 'U_PIPELINE', 'U_PORTALLINE', 'U_BYTEBEATLINE'}


# Several older build IDs still appear in imported freighters and the browser
# but are absent from the current buildable objects table. Keep these editor
# equivalents separate from the generated, read-only native placement data.
def _legacy_freighter_parts(data):
    parts, scenes = data['parts'], data['scenes']
    for pid in ('GARAGE_FREIGHT', *(f'S_CONTAINER{i}' for i in range(10))):
        parts.setdefault(pid, parts['CUBEROOM_SPACE'])
    parts.setdefault('FREIGHTER_CORE', parts['FRE_CORR_A'])

    def points(pid):
        return scenes[parts[pid]['scene']]

    def register(pid, locators):
        if pid not in parts:
            scene = 'bbe/freighterbase/' + pid
            scenes[scene] = locators
            parts[pid] = dict(scene=scene, base=False, freighter=True)

    # The legacy flight runs from (+4,0,0) to (-4,4,0). Reuse the matching
    # side frames and rotations, lifting the left landing, including its door.
    stairs = []
    for point in points('CORRIDORX_SPACE'):
        if point['name'] in ('SnapPoint_Right', 'SnapPoint_RightFace'):
            stairs.append(point)
        elif point['name'] in ('SnapPoint_Left', 'SnapPoint_LeftFace'):
            matrix = [r[:] for r in point['matrix']]
            matrix[1][3] += 4
            stairs.append(dict(point, matrix=matrix))
    register('CORSTAIRS_SPACE', stairs)
    # The old command room has just one opening facing +Z.
    register('NPCFRIGTERM', [point for point in points('CUBEROOM_SPACE')
                            if point['name'] in ('SnapPoint_Front', 'SnapPoint_FrontFace')])

    # The stand-alone freighter teleporter is floor equipment. Reuse the
    # four turn positions of the cuboid tech mount in empty expansion rooms,
    # scoped to this item so unrelated equipment doesn't acquire new snaps.
    if 'TELEPORTER_F' not in parts:
        mount = next(p for p in points('CUBEROOM') if 'TechBottom_Out_' in p['sockets'])
        floor = dict(mount, sockets=[s.replace('TechBottom_', 'FreighterTech_')
                                    for s in mount['sockets'] if s.startswith('TechBottom_')],
                     socket_matrices={s.replace('TechBottom_', 'FreighterTech_'): m
                                      for s, m in mount['socket_matrices'].items() if s.startswith('TechBottom_')})
        for pid in ('FRE_ROOM_B', 'FRE_ROOM_BIO', 'FRE_ROOM_IND', 'FRE_ROOM_IND1', 'FRE_ROOM_TECH'):
            points(pid).append(floor)
        bottom = next(p for p in points('TELEPORTER') if 'TechBottom_In_' in p['sockets'])
        register('TELEPORTER_F', [*points('TELEPORTER'), dict(bottom, sockets=['FreighterTech_In_'])])


def _freighter_scene(scene):
    return '/freighterbase/' in scene or '/spacebase/meshes/' in scene


FreighterFace = namedtuple('FreighterFace', 'position normal kind attachments')
_FACE_PARTS = frozenset(('FaceDoor', 'FaceWall', 'FaceWindow'))
_STAIRS = frozenset(('FRE_EXT_W_STA', 'FRE_CORR_STA', 'FRE_CORR_G_STA', 'FRE_CORR_STA_B', 'CORSTAIRS_SPACE'))


@lru_cache(maxsize=128)
def freighter_faces(pid):
    """Local, outward-facing ports shared by placement and room previews.

    A doorway locator and its room locator describe the same plane. Keep
    blocked sides for adjacency but never offer them as snap destinations.
    """
    data = catalog()
    scene = data['parts'].get(pid, {}).get('scene', '')
    if not _freighter_scene(scene):
        return ()
    ports = defaultdict(set)
    for point in data['scenes'][scene]:
        matrix = point['matrix']
        position = tuple(round(r[3]) for r in matrix[:3])
        normal = tuple(round(r[2]) for r in matrix[:3])
        ports[position, normal].update(point['sockets'])
    faces = []
    for (position, normal), sockets in ports.items():
        if pid == 'BRIDGECONNECTOR' and position == (0, 0, 8):
            kind = 'Blocked'
        else:
            kind = next((name for name in ('Blocked', 'Ext', 'FaceRoom', 'FaceCorridor', *_FACE_PARTS)
                         if name + '_In_' in sockets), None)
        if kind:
            attachments = frozenset(name for name in _FACE_PARTS
                                    if kind != 'Blocked' and name + '_Out_' in sockets)
            faces.append(FreighterFace(position, normal, kind, attachments))
    return tuple(faces)


@lru_cache(maxsize=1)
def catalog():
    data = json.loads((Path(__file__).parent / 'resources/base_snapping.json').read_text())
    _legacy_freighter_parts(data)
    return data


def supports(source, target):
    ids = (source.get('ObjectID'), target.get('ObjectID'))
    return (not all(pid in PIPE_PARTS for pid in ids) and not any(pid in SPECIAL for pid in ids)
            and all(pid in catalog()['parts'] for pid in ids))


@lru_cache(maxsize=512)
def _scene_sockets(scene):
    result, positions = [], {}
    freighter = _freighter_scene(scene)
    catwalk = scene == catalog()['parts']['FRE_EXT_WALKWAY']['scene']
    for pi, point in enumerate(catalog()['scenes'][scene]):
        # A blocked lane also publishes Room_Out and Ext_Out for state
        # detection. Matching those would connect through the staircase.
        if freighter and ('Blocked_In_' in point['sockets']
                          or point['name'] in ('SnapPoint_SPIGN_Front', 'SnapPoint_IGN_FrontFace')):
            continue
        raw = Matrix(point['matrix'])
        for ci, socket in enumerate(point['sockets']):
            match = re.fullmatch(r'(.+)_(In|Out)(?:_.*)?', socket)
            if not match:
                continue
            kind, role = match.groups()
            # Deck stacking locators are not walkable branches. Only stairs
            # can take a catwalk run to a different deck.
            if catwalk and kind in ('Top', 'Bot'):
                continue
            # Native corner, room-transition and obstruction tests are not
            # entrances. Matching them produces diagonal or overlapping cells.
            if freighter and kind in ('Blocked', 'Corner', 'CornerRoom', 'CornerCorridor',
                                      'InernalCorner', 'RoomRC', 'CorridorRC', 'Legacy',
                                      'FaceRoom', 'FaceCorridor'):
                continue
            frame = raw @ Matrix(point.get('socket_matrices', {}).get(socket, Matrix.Identity(4)))
            position = tuple(round(v, 5) for v in frame.translation)
            key = positions.setdefault(position, str(len(positions)))
            result.append((key, f'{pi}:{ci}', kind, role, frame))
    if freighter:
        # Auto-snap uses the first target. Prefer a passage to stacking decks.
        result.sort(key=lambda entry: entry[2] in ('Top', 'Bot'))
    return tuple(result)


def _sockets(pid):
    row = catalog()['parts'].get(pid)
    return _scene_sockets(row['scene']) if row else ()


@lru_cache(maxsize=len(_STAIRS))
def _landings(pid):
    return {channel: round(frame.translation.y) for _, channel, _, _, frame in _sockets(pid)}


@lru_cache(maxsize=512)
def _scene_options(source_scene, target_scene):
    sources = defaultdict(list)
    for sk, sc, kind, role, frame in _scene_sockets(source_scene):
        sources[kind, role].append((sc, frame.inverted()))
    result, seen = [], set()
    for tk, tc, kind, role, frame in _scene_sockets(target_scene):
        for sc, inverse in sources[kind, 'Out' if role == 'In' else 'In']:
            relative = frame @ inverse
            signature = (tk, tuple(round(v, 5) for row in relative for v in row))
            if signature not in seen:
                seen.add(signature)
                result.append((tk, sc+'>'+tc, frame.translation.copy(), relative))
    return tuple(result)


def _local_options(sid, tid):
    parts = catalog()['parts']
    if sid not in parts or tid not in parts:
        return ()
    return _scene_options(parts[sid]['scene'], parts[tid]['scene'])


def _native_target(target):
    display = curve_pivot.canonical_matrix(target, target.matrix_world)
    return mirror_pivot.native_matrix(display, target.get('ObjectID'),
                                     normalized=mirror_pivot.is_normalized(target))


def options(source, target):
    if source == target or not supports(source, target):
        return []
    sid, tid = source.get('ObjectID'), target.get('ObjectID')
    native_target = _native_target(target)
    normalized = mirror_pivot.is_normalized(source)
    result = []
    for tk, sk, position, relative in _local_options(sid, tid):
        matrix = native_target @ relative
        if normalized:
            matrix = mirror_pivot.display_matrix(matrix, sid)
        result.append((tk, sk, native_target @ position, curve_pivot.centered_matrix(source, matrix)))
    return result


@lru_cache(maxsize=512)
def _scene_points(source_scene, target_scene):
    return tuple({p[0]: p[2] for p in _scene_options(source_scene, target_scene)}.items())


def target_points(source, target):
    if source == target or not supports(source, target):
        return []
    parts = catalog()['parts']
    points = _scene_points(*(parts[o['ObjectID']]['scene'] for o in (source, target)))
    native_target = _native_target(target)
    return [(key, native_target @ position) for key, position in points]


def _previous(source, target):
    # Blender can reuse both names after deletion. Don't inherit a removed
    # stair's landing or a stale target key on a newly placed object.
    if source.get('snapped_to') == target.name:
        return CACHE.get((source.name, target.name))


def choose(source, target, target_key=None, cycle_source=False):
    pairs = options(source, target)
    if target_key is not None:
        pairs = [p for p in pairs if p[0] == target_key]
    if not pairs:
        return None
    previous = _previous(source, target)
    if cycle_source and previous and any(p[:2] == previous for p in pairs):
        current = next(i for i, p in enumerate(pairs) if p[:2] == previous)
        return pairs[(current + int(cycle_source)) % len(pairs)]
    if source.get('ObjectID') in _STAIRS:
        # Start at the lower landing. Keep the chosen end when switching to
        # a different edge instead of flipping an ascending stair downhill.
        ends = _landings(source['ObjectID'])
        level = ends.get(previous[1].split('>')[0], 0) if previous else 0
        pairs = [p for p in pairs if ends[p[1].split('>')[0]] == level] or pairs
    reference = source.matrix_world.to_quaternion()
    return min(pairs, key=lambda p: (round(1-abs(p[3].to_quaternion().dot(reference)), 5),
                                    (p[3].translation-source.matrix_world.translation).length))


def apply(source, target, choice):
    if choice is None:
        return False
    source.matrix_world = choice[3]
    source['snapped_to'] = target.name
    CACHE[source.name, target.name] = choice[:2]
    return True


def snap(source, target, next_target=False, prev_target=False, next_source=False, prev_source=False):
    if not supports(source, target):
        return None
    pairs = options(source, target)
    if not pairs:
        return False
    previous = _previous(source, target)
    keys = list(dict.fromkeys(p[0] for p in pairs))
    key = previous[0] if previous and previous[0] in keys else None
    if next_target or prev_target:
        key = key or choose(source, target)[0]
        key = keys[(keys.index(key) + (1 if next_target else -1)) % len(keys)]
    choice = choose(source, target, key, cycle_source=1 if next_source else -1 if prev_source else 0)
    return apply(source, target, choice)
