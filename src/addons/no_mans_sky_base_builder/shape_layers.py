"""One editable, paint-preserving Shape Studio layout from parallel 2D fills."""

from collections import Counter
import json
from math import atan2, hypot
from types import SimpleNamespace

import bpy
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree
import numpy as np

from . import shape_deform, shape_layout, shapes

KEY = 'bbe_shape_layers'
UV = 'bbe_shape_paint_uv'
STRIDE = shape_layout.MAX_PARTS


def specs(root):
    return json.loads(root[KEY]) if KEY in root else None


def plans(layout, layers):
    """Each saved layer is a separate native fill in the same material plane."""
    if not layers:
        yield layout, Matrix.Identity(4)
        return
    if not layout.filled_2d or not layout.fit or not layout.planar:
        raise ValueError('Merged artwork needs a fitted 2D fill.')
    base = layers[0]
    limit = sum(layer['part_limit'] for layer in layers)
    size_x, size_y = layout.width/base['width'], layout.depth/base['depth']
    for i, layer in enumerate(layers):
        local = SimpleNamespace(**vars(layout))
        local.rim_flags = []
        local.part_limit = int(layout.part_limit*layer['part_limit']/limit)
        if local.part_limit < 1:
            raise ValueError('Raise the part limit to allow pieces for every layer.')
        transform = Matrix.Identity(4)
        if i:
            x, y, a, b = layer['placement']
            along = Vector((a*size_x, b*size_y, 0))
            across = Vector((-b*size_x, a*size_y, 0))
            scale = hypot(a,b)
            local.width = layer['width']*(along.length/scale if size_x!=1 or size_y!=1 else 1.)
            local.depth = layer['depth']*(across.length/scale if size_x!=1 or size_y!=1 else 1.)
            local.outline = layer['outline']
            local.sides = layer['sides']
            local.profile = layer['profile']
            local.profile_mode = layer.get('profile_mode','AUTO')
            local.detail *= layer['detail']/base['detail']
            local.edge_quality = min(100., max(0., local.edge_quality + layer['edge_quality']-base['edge_quality']))
            transform = Matrix.Rotation(atan2(along.y,along.x),4,'Z') @ Matrix.Scale(scale,4)
            transform.translation = Vector((x*size_x, y*size_y, 0))
        yield local, transform


def layouts(root):
    s = root.bbe_shape
    fill = root.get('bbe_shape_fill_scale', 1.)
    layout = SimpleNamespace(
        width=s.width, depth=s.depth, detail=min(s.part_limit, s.detail/fill),
        part_limit=s.part_limit, outline=s.outline, profile=tuple(s.profile), profile_mode=s.profile_mode, sides=s.sides,
        rim_layout=bool(root.get('bbe_shape_rim_layout')), planar='bbe_shape_planar_face' in root,
        filled_2d=s.filled_2d, fit=s.fit, edge_quality=s.edge_quality, edge_detail=s.edge_detail)
    return plans(layout, specs(root))


def boundaries(root):
    """Actual layout perimeters in the controller plane, before Match Curve."""
    s = root.bbe_shape
    loops = []
    for local, matrix in layouts(root):
        points = np.array([tuple(matrix @ p) for p in shape_layout.planar_ring(local)])
        # Subdivide straight stretches before applying non-linear deformations.
        if shape_deform.is_deformed(s):
            spans = np.roll(points, -1, axis=0)-points
            lengths = np.linalg.norm(spans, axis=1)
            counts = np.maximum(1, np.ceil(lengths*100/max(lengths.sum(), 1.e-8)).astype(int))
            points = np.concatenate([p+d*np.arange(n)[:, None]/n for p,d,n in zip(points,spans,counts)])
            points = shape_deform.map_points(points, s)
        loops.append(points)
    return loops


def covered(cells, footprint, covers):
    """Remove only whole rectangles strictly inside a higher convex fill.
    Use the physical mesh bounds, including bevels, not just tile centres.
    """
    hidden = np.zeros(len(cells), dtype=bool)
    if not covers or not cells:
        return hidden
    lo, hi, bottom, top = footprint[3:7]
    center = np.array([p[:2] for p, _, _, _ in cells])
    u = np.array([(u*scale)[:2] for _, u, _, scale in cells])
    v = np.column_stack((-u[:, 1], u[:, 0]))
    for poly in covers:
        # Containment by half-planes. A margin protects the feather of small
        # tiles at the border when the assembly is wrapped around a shell.
        edges = np.roll(poly, -1, axis=0)-poly
        normals = np.column_stack((edges[:, 1], -edges[:, 0]))
        normals /= np.maximum(1e-9, np.linalg.norm(normals, axis=1, keepdims=True))
        margin = np.min(np.ptp(poly, axis=0))*.007
        limits = np.sum(poly*normals, axis=1)-margin
        a, b = u @ normals.T, v @ normals.T
        extent = np.maximum(lo*a, hi*a)+np.maximum(bottom*b, top*b)
        hidden |= np.all(center @ normals.T+extent < limits, axis=1)
    return hidden


def compose(layout, footprint, layers):
    """Keep layer-local slot IDs stable even when a different layer refills."""
    stack = list(plans(layout, layers))
    visible, covers = [], []
    layout.layer_counts = [0]*len(stack)
    for i in reversed(range(len(stack))):
        local, transform = stack[i]
        ratio = transform.col[0].xyz.length
        rotation = transform.to_3x3().normalized()
        tiles = shape_layout.placements(local, footprint)
        layout.layer_counts[i] = len(tiles)
        cells = [(transform @ p, rotation @ u, n, scale*ratio) for p,u,n,scale in tiles]
        hidden = covered(cells, footprint, covers)
        visible.append([(i*STRIDE+j, cell, bool(local.rim_flags and local.rim_flags[j]))
                        for j,cell in enumerate(cells) if not hidden[j]])
        covers.append(np.asarray([(transform @ p)[:2] for p in shape_layout.planar_ring(local)]))
    result, slots = [], []
    for row in reversed(visible):
        for slot, cell, rim in row:
            result.append(cell)
            slots.append(slot)
            layout.rim_flags.append(rim)
    return result, slots, ['Fill']*len(slots)


def rim_mask(surface):
    flags = np.asarray(surface.rim, dtype=bool)
    return flags[surface.piece_indices] if hasattr(surface, 'piece_indices') else flags


def _support_height(centers, axes, normals, low, high, gap):
    """Lift each upper tile just enough to separate the two tangent rectangles.

    Either the lower rectangle fits behind the upper plane or the upper
    rectangle clears the lower plane. Use the smaller sufficient lift.
    """
    def dot(a, b):
        return np.einsum('ij,ij->i', a, b)

    def extent(ids, direction):
        return abs(dot(axes[ids,0],direction)) + abs(dot(axes[ids,1],direction))

    delta = centers[low] - centers[high]
    up, down = normals[high], normals[low]
    behind = dot(delta, up) + extent(low, up) + gap
    above = dot(delta, down) + extent(high, down) + gap
    # The movement is along the upper normal. Only test the lower plane
    # when this motion goes away from it.
    cosine = dot(up, down)
    lift = np.divide(above, cosine, out=np.full_like(above, np.inf), where=cosine > 1e-6)
    return np.minimum(behind, lift)


def separate(surface, matrices, s):
    """Set the spacing of visible paint faces, independent of the panel pivots."""
    if not len(matrices):
        return
    layer = np.asarray(surface.slots)//STRIDE
    # Keep a contrasting painted rim above its fill. Equal-colour rims
    # already have a small relief from the native planar tiler.
    contrast = np.array([l['paint'][0] != l['paint'][1] for l in surface.layers])
    levels = 2*layer + (rim_mask(surface) & contrast[layer])
    _, rank = np.unique(levels, return_inverse=True)
    gap = s.layer_gap * .001 / max(abs(s.parent_size), .001)
    f = surface.footprint
    size = s.size/(surface.fill_scale or 1.)
    # The fitted plane runs through the broad face. Small bevels and seams
    # can sit either side of it, especially on larger rigid panels.
    scale = np.linalg.norm(matrices[:,:3,0], axis=1)*size
    trim = np.minimum(3*gap, scale * min(.02*f[2], .002*max(f[:2])))
    if surface.match is None:
        thickness = np.zeros(int(rank.max())+1)
        np.maximum.at(thickness, rank, trim)
        levels = np.cumsum(np.r_[0., thickness[1:]+thickness[:-1]+gap])
        matrices[:,2,3] += levels[rank]
        return

    # Work in the actual tangent planes after wrapping. The back-facing
    # match seats the opposite surface one panel thickness below the frame.
    from .shape_match import curvature_at_scale
    side = np.sign(curvature_at_scale(surface.match,s)[8])
    lo, hi, bottom, top = f[3:7]
    frames = matrices[:,:3,:3] * size
    normal = frames[:,:,2] * side
    normal /= np.linalg.norm(normal, axis=1)[:,None]
    mid = ((lo+hi)/2, (bottom+top)/2, -f[2] if side < 0 else 0.)
    centers = matrices[:,:3,3] + frames @ mid
    axes = frames[:,:,:2].transpose(0,2,1) * np.array([hi-lo, top-bottom])[None,:,None]/2
    # Broad phase uses the unmoved tangent centres. Once lifted, a lower
    # panel can stand completely above the next one and still occlude it.
    original = centers.copy()
    radius = np.linalg.norm(axes,axis=(1,2)) + trim
    for level in range(1, int(rank.max())+1):
        lower = np.flatnonzero(rank < level)
        upper = np.flatnonzero(rank == level)
        # Bound the temporary arrays even at the 4096-part maximum.
        for start in range(0, len(upper), 128):
            ids = upper[start:start+128]
            nearby = np.ones((len(ids), len(lower)), dtype=bool)
            distance = radius[ids,None] + radius[lower] + gap
            for axis in range(3):
                nearby &= abs(original[ids,None,axis] - original[lower,axis]) <= distance
            i, j = np.nonzero(nearby)
            lift = np.full(len(ids), level*gap)
            if len(i):
                low, high = lower[j], ids[i]
                required = _support_height(centers, axes, normal, low, high,
                                           gap + trim[low] + trim[high])
                np.maximum.at(lift, i, required)
            step = lift[:,None]*normal[ids]
            matrices[ids,:3,3] += step
            centers[ids] += step


def paint_coordinates(surface):
    pos = surface.points
    if hasattr(surface, 'piece_indices'):
        pos = pos[surface.piece_indices]
    return np.column_stack((pos[:, :2]/surface.dims[:2], rim_mask(surface)))


def old_coordinates(root, obj):
    if UV in obj:
        return tuple(obj[UV])
    # Existing files predate saved paint coordinates. The rest face, not
    # the export pivot, records which course and rim the paint belongs to.
    from .shape_copies import correction_for
    correction = correction_for(root, shapes.decode(root['bbe_shape_planar_face']))
    p = (shapes.decode(obj[shapes.FRAME]) @ correction.inverted()).translation
    w, d, _ = root['bbe_shape_rest_dims']
    return (p.x/w, p.y/d, float(p.z > -min(w,d)*.00009))


def paint_templates(root, parts, surface, coords):
    """Transfer actual native paint on refill, keeping rim and fill separate."""
    if not parts or 'bbe_shape_planar_face' not in root or 'bbe_shape_rest_dims' not in root:
        return None
    if any(shapes.FRAME not in p for p in parts):
        return None
    if KEY not in root and len({p.get('UserData') for p in parts}) <= 1:
        return None
    sizes = Counter(p[shapes.INDEX]//STRIDE for p in parts)
    trees = {group: KDTree(count) for group, count in sizes.items()}
    for i, part in enumerate(parts):
        trees[part[shapes.INDEX]//STRIDE].insert(old_coordinates(root, part), i)
    for tree in trees.values():
        tree.balance()
    result = {}
    indices = getattr(surface, 'piece_indices', range(len(coords)))
    for slot, uv, k in zip(surface.slots, coords, indices):
        group = slot//STRIDE
        tree = trees.get(group)
        if tree is None:
            # An entirely occluded layer might reappear after editing its arc.
            result[slot] = surface.layers[group]['paint'][int(uv[2])]
            continue
        _, nearest, distance = tree.find(uv)
        source = parts[nearest]
        if not uv[2] and distance > 1.e-5:
            # A tiny, previously buried sliver must not determine the colour
            # of a much larger replacement panel. Sample across its footprint.
            u = surface.u[k]*surface.footprint[0]
            v = surface.v[k]*surface.footprint[1]
            span = surface.scales[k]*.35/surface.dims
            votes = Counter([source.get('UserData')])
            swatches = {source.get('UserData'): source}
            for d in (u, -u, v, -v, u+v, u-v, -u+v, -u-v):
                sample = parts[tree.find(uv+d*span)[1]]
                color = sample.get('UserData')
                votes[color] += 1
                swatches[color] = sample
            source = swatches[votes.most_common(1)[0][0]]
        result[slot] = source
    return result


def selected(context):
    from .shape_match import controller
    roots = set()
    for obj in context.selected_objects:
        owner = controller(obj)
        if owner is None or owner.bbe_shape.dimension != 'D2':
            raise ValueError('Select just the 2D layers. Shift-click one panel on each.')
        if owner.get('bbe_shape_count') and owner.children:
            roots.add(owner)
    return list(roots)


def validate(root, pieces):
    from .shape_match import KEY as matched
    s = root.bbe_shape
    if matched in root:
        raise ValueError('Use Flatten before merging. Match the combined shape afterward.')
    if KEY in root:
        raise ValueError('Select the original flat shapes together before merging.')
    if (s.dimension != 'D2' or not s.filled_2d or not s.fit or not root.get('bbe_shape_rim_layout')
            or s.tile_source or not pieces or not s.fill_gaps):
        raise ValueError('Choose filled 2D shapes with Fill gaps on and a single panel type.')
    if (shape_deform.is_deformed(s) or any(s.offset) or any(s.turn)
            or root.get('bbe_shape_removed_pieces') or root.get('bbe_shape_excluded')):
        raise ValueError('Merge flat, complete fills before adding deformations or removing pieces.')
    if (root.parent or root.animation_data or root.constraints
            or len(root.children)!=len(pieces) or any(p.children or p.constraints or p.animation_data for p in pieces)
            or any(p.get('ObjectID')!=s.part_id or shapes.FRAME not in p for p in pieces)):
        raise ValueError('This shape includes attachments or modified tiles. Merge plain panel fills.')
    if any(max(abs(a-b) for row,ref in zip(p.matrix_basis,shapes.decode(p[shapes.FRAME]))
               for a,b in zip(row,ref)) > .0001 for p in pieces):
        raise ValueError('One or more panels were moved individually. Merge before hand placement.')
    if (len(pieces) != root.get('bbe_shape_count')
            or any(p[shapes.INDEX] != idx for idx,p in enumerate(pieces))):
        raise ValueError('A layer has missing or duplicated pieces. Refit it before merging.')
    if any(o.library or len(o.users_collection)!=1 for o in [root,*pieces]):
        raise ValueError('Merged layers must be local to one collection each.')


def merge(context, roots):
    """Collapse the physical gaps, keep native pieces and prune hidden tiles.
    Stage and validate the entire layout before removing any original objects.
    """
    roots = list(dict.fromkeys(roots))
    if len(roots)<2:
        raise ValueError('Shift-click one panel of each flat 2D shape, then choose Merge Shapes.')
    context.view_layer.update()
    parts = {root:shapes.shape_parts(root) for root in roots}
    for root in roots:
        validate(root, parts[root])
    direction = roots[0].matrix_world.col[2].xyz.normalized()
    roots.sort(key=lambda r:r.matrix_world.translation.dot(direction))
    base = roots[0]
    basis = np.asarray(base.matrix_world)[:3,:3]
    gram = basis.T @ basis
    if gram[0,0] < 1e-12 or not np.allclose(gram/gram[0,0], np.eye(3), atol=1e-4):
        raise ValueError('Use uniform scale on 2D shapes. Adjust width and height in Dimensions.')
    back = base.matrix_world.inverted()
    footprint = base['bbe_shape_planar_size']
    correction = shapes.decode(base['bbe_shape_planar_face'])
    layers = []
    sources = {}
    for i, owner in enumerate(roots):
        s = owner.bbe_shape
        if (s.part_id != base.bbe_shape.part_id
                or not np.allclose(footprint,owner['bbe_shape_planar_size'],atol=1e-4)
                or not np.allclose(base['bbe_shape_planar_face'],owner['bbe_shape_planar_face'],atol=1e-4)):
            raise ValueError('All layers need the same panel type and outside face.')
        m = back @ owner.matrix_world
        a,b,_ = m.col[0].xyz
        ratio = hypot(a,b)
        if ratio < 1e-6 or not np.allclose(np.array(m)[:3,:3], [[a,-b,0],[b,a,0],[0,0,ratio]],atol=1e-5):
            raise ValueError('Place the flat shapes parallel with the same side facing out.')
        if i and abs((owner.matrix_world.translation-roots[i-1].matrix_world.translation).dot(direction))<1.e-5:
            raise ValueError('Separate the layers slightly so their front-to-back order is clear.')
        colors = [Counter(), Counter()]
        for part in parts[owner]:
            colors[int(old_coordinates(owner,part)[2])][str(part.get('UserData',0))] += 1
        paint = [(bucket or colors[1-index]).most_common(1)[0][0]
                 for index, bucket in enumerate(colors)]
        layers.append(dict(outline=s.outline, width=s.width, depth=s.depth, paint=paint,
                           part_limit=s.part_limit, sides=s.sides, profile=list(s.profile), profile_mode=s.profile_mode,
                           mirror=[s.profile_mirror_x,s.profile_mirror_y],
                           detail=s.detail/owner.get('bbe_shape_fill_scale',1.),
                           edge_quality=s.edge_quality, placement=[m.translation.x,m.translation.y,a,b]))
        sources.update((i*STRIDE+p[shapes.INDEX],p) for p in parts[owner])
    # A single controller is all that survives. No hidden game parts, meshes or
    # references to the old controllers are needed for future edits.
    merged = base.copy()
    old_selection, active = list(context.selected_objects), context.view_layer.objects.active
    created = [merged]
    try:
        merged.name = 'Shapes | Merged'
        base.users_collection[0].objects.link(merged)
        merged[KEY] = json.dumps(layers, separators=(',',':'), allow_nan=False)
        settings = merged.bbe_shape
        settings.studio_tab = 'HOME'
        settings.part_limit = min(STRIDE,sum(layer['part_limit'] for layer in layers))
        surface = shape_deform.surface(merged,settings,footprint,correction,planar=True)
        if surface.layer_counts != [len(parts[r]) for r in roots]:
            raise ValueError('This merge would change the panel layout. Refit the layers or lower their detail.')
        frames = surface.matrices(settings)
        coords = paint_coordinates(surface)
        for slot, frame, uv in zip(surface.slots, frames, coords):
            old = sources.get(slot)
            if not old:
                raise ValueError('A source fill changed. Refit its panels before merging.')
            src = back @ old.matrix_world @ correction.inverted()
            dst = Matrix(frame.tolist()) @ correction.inverted()
            if not np.allclose(np.array(src)[:2,:],np.array(dst)[:2,:],atol=.0002):
                raise ValueError('The merged layout would move a panel. Refit the original shapes first.')
            obj = old.copy()
            created.append(obj)
            old.users_collection[0].objects.link(obj)
            obj.parent = merged
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_basis = Matrix(frame.tolist())
            obj[shapes.INDEX] = slot
            obj[shapes.FRAME] = frame.ravel().tolist()
            obj[UV] = uv.tolist()
        merged['bbe_shape_count'] = len(frames)
        context.view_layer.update()
        shapes.choose(context,[merged])
    except Exception:
        bpy.data.batch_remove(created)
        shapes.choose(context,old_selection)
        context.view_layer.objects.active=active
        raise
    bpy.data.batch_remove([*sources.values(),*roots])
    context.view_layer.update()
    return merged


class BBE_OT_merge_shapes(bpy.types.Operator):
    bl_idname = 'bbe.merge_shapes'
    bl_label = 'Merge Shapes'
    bl_description = 'Shift-click one piece per filled 2D layer. Keep visible colours and remove covered panels'
    bl_options = {'UNDO'}

    def execute(self, context):
        if context.mode!='OBJECT':
            return {'CANCELLED'}
        try:
            roots = selected(context)
            before = sum(len(shapes.shape_parts(root)) for root in roots)
            root = merge(context,roots)
        except (ValueError, RuntimeError, KeyError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        count = root['bbe_shape_count']
        self.report({'INFO'},f'Merged {len(roots)} layers · {count} panels · {before-count} covered panels removed')
        return {'FINISHED'}
