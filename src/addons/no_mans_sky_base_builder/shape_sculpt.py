"""Sculpt rigid shell parts, then resample newly uncovered surface on release."""
import hashlib
import json
from heapq import heappop, heappush
from math import cos, sin, tau

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

from . import shape_deform, shape_layout, shapes, shape_surface

KEY = 'bbe_shape_sculpt'
IDENTITY = np.eye(4)


def restore(surface, root, cells):
    # Face visibility can change without renumbering the underlying layout.
    coords = np.array([tuple(cell[0]) for cell in cells]).reshape(-1, 3)
    signature = hashlib.sha256(np.round(coords / surface.dims, 6).tobytes()).hexdigest()
    stored = json.loads(root[KEY]) if root.get(KEY) else {}
    if stored and (stored['layout'] != signature or stored['shell'] != root.bbe_shape.shell or root.bbe_shape.dimension != 'D3'):
        raise ValueError('This layout changes the sculpted tiles. Use Sculpt > Reset sculpt before changing the layout.')
    surface.signature = signature
    surface.records = {int(key): value for key, value in stored.get('tiles', {}).items()}
    surface.auto_slots = set(stored.get('fill', []))
    surface.needs_refill = bool(stored) and 'fill' not in stored
    base_index = {slot: i for i, slot in enumerate(surface.base_slots)}
    live = {slot: (slot, IDENTITY) for slot in base_index}
    for slot, (anchor, matrix) in surface.records.items():
        if matrix is None:
            live.pop(slot, None)
        elif anchor in base_index:
            live[slot] = (anchor, matrix)
    surface.slots = sorted(live)
    surface.anchors = [live[slot][0] for slot in surface.slots]
    surface.sculpt_indices = np.array([base_index[a] for a in surface.anchors], dtype=int)
    surface.sculpt_offsets = np.array([live[slot][1] for slot in surface.slots]).reshape(-1, 4, 4)


def save(root, surface, records):
    auto = sorted(slot for slot in surface.auto_slots if slot in records and records[slot][1] is not None)
    root[KEY] = json.dumps(dict(layout=surface.signature, shell=root.bbe_shape.shell, tiles=records, fill=auto),
                           separators=(',', ':'), allow_nan=False)


def unit(value, fallback):
    length = np.linalg.norm(value)
    return value / length if length > 1e-8 else fallback


class Patch:
    """Rest snapshot for one stroke. Graph distances cannot jump through the hull."""
    def __init__(self, root):
        self.root = root
        self.pieces = shapes.shape_parts(root)
        if not self.pieces:
            raise ValueError('Sculpt needs a populated shell.')
        s = root.bbe_shape
        footprint, correction = shapes.part_face(self.pieces[0], s.face, with_depth=True)
        self.surface = surface = shape_deform.surface(root, s, footprint, correction, sculpt=True)
        if surface.slots != [p[shapes.INDEX] for p in self.pieces]:
            raise ValueError('The generated pieces have changed. Rebuild the shape before sculpting.')
        self.tiles = surface.matrices(s, tiles=True)
        self.output = self.tiles.copy()
        frames = surface.matrices(s)
        self.before = [piece.matrix_basis.copy() for piece in self.pieces]
        # Retain individual edits from Pieces mode as well as part-origin correction.
        self.to_frame = np.linalg.inv(self.tiles) @ frames
        self.to_piece = np.linalg.inv(self.tiles) @ np.array(self.before)
        self.points = self.tiles[:, :3, 3].copy()
        self.scales = np.linalg.norm(self.tiles[:, :3, 2], axis=1)
        self.normals = self.tiles[:, :3, 2] / self.scales[:, None]
        self.axes = self.tiles[:, :3, :2] / self.scales[:, None, None]
        self.index = {slot: i for i, slot in enumerate(surface.slots)}
        self.tree = KDTree(len(self.points))
        for i, point in enumerate(self.points):
            self.tree.insert(point, i)
        self.tree.balance()
        self.edges = {}
        self.changed = set()
        self.marked = set()
        self.records = dict(surface.records)
        self.footprint = np.array(footprint[:2])
        self.base_inverse = np.linalg.inv(self.tiles @ np.linalg.inv(surface.sculpt_offsets))

    def neighbours(self, i):
        if i not in self.edges:
            result = []
            for _, j, dist in self.tree.find_n(self.points[i], min(17, len(self.points))):
                if j == i or dist < 1e-7 or self.normals[i] @ self.normals[j] < .2:
                    continue
                delta = self.points[j] - self.points[i]
                pitch = (self.scales[i] + self.scales[j]) * .5
                # Tangent-plane clearance rejects stacked sheets with similar normals.
                if abs(delta @ self.normals[i]) > .66 * dist or abs(delta @ self.normals[j]) > .66 * dist:
                    continue
                if dist <= 1.65 * max(self.footprint) * pitch:
                    result.append((j, dist))
            self.edges[i] = result
        return self.edges[i]

    def weights(self, seed, radius, hit):
        distances = {seed: 0.}
        queue = [(0., seed)]
        while queue:
            distance, i = heappop(queue)
            if distance != distances[i]:
                continue
            for j, step in self.neighbours(i):
                if self.normals[j] @ self.normals[seed] <= .05:
                    continue
                cost = np.linalg.norm(self.points[j] - hit) if i == seed else distance + step
                if cost < min(radius, distances.get(j, float('inf'))):
                    distances[j] = cost
                    heappush(queue, (cost, j))
        return {i: (1 - (d / radius)**2)**2 for i, d in distances.items()}

    def brush(self, mode, seed, hit, radius, amount, drag=None):
        weights = self.weights(seed, radius, hit)
        if mode == 'DETAIL':
            self.marked.update(i for i, w in weights.items() if w > .04)
            return
        if mode == 'GRAB':
            # Drag is absolute from the original press, including when dragging back.
            for i, weight in weights.items():
                self.output[i, :3, 3] = self.points[i] + drag * amount * weight
        else:
            positions = self.output[:, :3, 3].copy()
            for i, weight in weights.items():
                if mode == 'PINCH':
                    direction = hit - positions[i]
                    direction -= self.normals[i] * (self.normals[i] @ direction)
                elif mode == 'SMOOTH':
                    near = [j for j, _ in self.neighbours(i)]
                    if not near:
                        continue
                    direction = positions[near].mean(axis=0) - positions[i]
                else:
                    direction = self.normals[i] * radius * (.3 if mode == 'EXPAND' else -.3)
                self.output[i, :3, 3] += direction * amount * weight
        self.changed.update(weights)
        # Fit a rigid tangent frame to the deformed neighbouring centres. A panel
        # can tilt and scale uniformly but its corners cannot bend independently.
        displacement = self.output[:, :3, 3] - self.points
        for i in weights:
            adjacent = [j for j, _ in self.neighbours(i)]
            if len(adjacent) < 2:
                continue
            uv = (self.points[adjacent] - self.points[i]) @ self.axes[i]
            gradient, _, rank, _ = np.linalg.lstsq(uv, displacement[adjacent] - displacement[i], rcond=.08)
            if rank < 2:
                continue
            du, dv = self.axes[i].T + gradient
            u = unit(du, self.axes[i, :, 0])
            n = unit(np.cross(du, dv), self.normals[i])
            v = np.cross(n, u)
            # Follow the tighter span around pinched tips to limit projecting corners.
            fit = np.clip(min(np.linalg.norm(du), np.linalg.norm(dv)), .35, 1.6)
            self.output[i, :3, :3] = np.column_stack((u, v, n)) * self.scales[i] * fit
        # On a newly convex bend a flat tile protrudes at its outer corners.
        # Project its half-span onto the halfway normal of the tighter seam.
        normals = self.output[:, :3, 2].copy()
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        for i in weights:
            factor = 1.
            for j, _ in self.neighbours(i):
                offset = self.output[j,:3,3] - self.output[i,:3,3]
                if (normals[j] - normals[i]) @ offset <= 0:
                    continue
                before = 1 + self.normals[i] @ self.normals[j]
                after = 1 + np.clip(normals[i] @ normals[j], -1., 1.)
                factor = min(factor, np.sqrt(after / before))
            self.output[i,:3,:3] *= max(.75, factor)
            self.pieces[i].matrix_basis = Matrix(self.output[i] @ self.to_piece[i])

    def cancel(self):
        for i in self.changed:
            self.pieces[i].matrix_basis = self.before[i]

    def record(self, slot, i, tile):
        self.records[slot] = [self.surface.anchors[i], (self.base_inverse[i] @ tile).tolist()]

    def commit(self):
        from . import shape_sculpt_fill
        additions, removals, self.coverage = shape_sculpt_fill.refill(self, shape_layout.MAX_PARTS)
        for i in self.changed:
            self.record(self.surface.slots[i], i, self.output[i])
        next_id = max([shape_layout.MAX_PARTS, *self.records, *self.surface.slots]) + 1
        correction_inverse = np.linalg.inv(self.surface.correction)
        for i, face in additions:
            local = self.to_frame[i] @ correction_inverse
            self.record(next_id, i, face @ np.linalg.inv(local))
            self.surface.auto_slots.add(next_id)
            next_id += 1
        for i in removals:
            self.records[self.surface.slots[i]] = [self.surface.anchors[i], None]
        previous = self.root.get(KEY)
        old_frames = {i:list(self.pieces[i][shapes.FRAME]) for i in self.changed}
        try:
            save(self.root, self.surface, self.records)
            for i in self.changed:
                self.pieces[i][shapes.FRAME] = (self.output[i] @ self.to_frame[i]).ravel().tolist()
            if additions or removals:
                shapes.build(bpy.context,owner=self.root)
        except (ValueError,RuntimeError):
            if previous is None:
                self.root.pop(KEY,None)
            else:
                self.root[KEY] = previous
            for i, frame in old_frames.items():
                self.pieces[i][shapes.FRAME] = frame
            self.cancel()
            raise

    def detail(self, mode):
        """Plan in memory. No Blender objects are touched until the dialog is accepted."""
        slots = self.surface.slots
        # Explicit local-detail edits become authored pieces, not disposable fill.
        self.surface.auto_slots.difference_update(slots[i] for i in self.marked)
        if mode == 'MORE':
            next_id = max([shape_layout.MAX_PARTS, *self.records, *slots]) + 1
            count = len(slots) + 3 * len(self.marked)
            if count > shape_layout.MAX_PARTS:
                raise ValueError(f'This patch would use {count:,} pieces. Paint a smaller patch.')
            for i in sorted(self.marked):
                tile = self.tiles[i]
                near = [j for j, _ in self.neighbours(i)]
                gradient = np.zeros((2, 3))
                if len(near) >= 2:
                    uv = (self.points[near] - self.points[i]) @ self.axes[i]
                    gradient = np.linalg.lstsq(uv, self.normals[near] - self.normals[i], rcond=.08)[0]
                for index, signs in enumerate(((-1,-1),(-1,1),(1,-1),(1,1))):
                    offset = np.array(signs) * self.footprint * self.scales[i] * .25
                    tangent = self.axes[i] @ offset
                    dn = offset @ gradient
                    n = unit(self.normals[i] + dn, self.normals[i])
                    u = unit(self.axes[i,:,0] - n * (n @ self.axes[i,:,0]), self.axes[i,:,0])
                    child = tile.copy()
                    child[:3, 3] += tangent - .5 * (tangent @ dn) * self.normals[i]
                    child[:3, :3] = np.column_stack((u, np.cross(n,u), n)) * self.scales[i] * .5
                    self.record(slots[i] if index == 0 else next_id, i, child)
                    if index:
                        next_id += 1
            return count
        remaining = set(self.marked)
        count = len(slots)
        for i in sorted(self.marked):
            if i not in remaining:
                continue
            remaining.remove(i)
            near = [j for j, _ in sorted(self.neighbours(i), key=lambda pair:pair[1])
                    if j in remaining and self.normals[i] @ self.normals[j] > .82
                    and .7 < self.scales[j] / self.scales[i] < 1.4]
            if not near:
                continue
            # Prefer a compact 2x2 patch, avoid swallowing a long strip in one tile.
            cluster = [i]
            for j in near:
                span = np.ptp(self.points[cluster+[j]] @ self.axes[i], axis=0)
                if np.all(span <= self.footprint * self.scales[i] * 1.35):
                    cluster.append(j)
                if len(cluster) == 4:
                    break
            if len(cluster) < 2:
                continue
            tile = self.tiles[i].copy()
            tile[:3, 3] = self.points[cluster].mean(axis=0)
            n = unit(self.normals[cluster].mean(axis=0), self.normals[i])
            u = unit(self.axes[i,:,0] - n * (n @ self.axes[i,:,0]), self.axes[i,:,0])
            tile[:3,:3] = np.column_stack((u,np.cross(n,u),n)) * np.sqrt(np.sum(self.scales[cluster]**2))
            self.record(slots[i], i, tile)
            for j in cluster[1:]:
                remaining.remove(j)
                self.records[slots[j]] = [self.surface.anchors[j], None]
            count -= len(cluster) - 1
        return count



def pick(context, root, xy):
    region, view = context.region, context.region_data
    if not view:
        return None
    ray = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    origin = view3d_utils.region_2d_to_origin_3d(region, view, xy, clamp=max(view.view_distance * 3, 1000.))
    if root.get(shape_surface.DRAFT):
        return shape_surface.pick(root, origin, ray)
    hit, point, normal, _, obj, _ = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, ray)
    if hit:
        while obj and obj.parent != root:
            obj = obj.parent
        if obj and shapes.INDEX in obj:
            return int(obj[shapes.INDEX]), point, normal
    return None


def outline(context, root, hit):
    import gpu
    from gpu_extras.batch import batch_for_shader
    _, point, normal = hit
    u = normal.orthogonal().normalized()
    v = normal.cross(u)
    radius = root.bbe_shape.sculpt_radius * abs(root.matrix_world.to_scale().y)
    project = view3d_utils.location_3d_to_region_2d
    ring = [project(context.region, context.region_data, point + radius*(cos(i*tau/48)*u + sin(i*tau/48)*v))
            for i in range(49)]
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.bind()
    blend = gpu.state.blend_get()
    gpu.state.blend_set('ALPHA')
    shader.uniform_float('color', (.35,.95,1.,.28))
    if all(p is not None for p in ring):
        batch_for_shader(shader, 'LINE_STRIP', {'pos':[(p.x,p.y,0.) for p in ring]}).draw(shader)
    centre = project(context.region, context.region_data, point)
    if centre is not None:
        x,y=centre
        shader.uniform_float('color', (.75,1.,1.,1.))
        target=[(x+5*cos(i*tau/24),y+5*sin(i*tau/24),0.) for i in range(25)]
        batch_for_shader(shader,'LINE_STRIP',{'pos':target}).draw(shader)
        batch_for_shader(shader,'LINES',{'pos':[(x-10,y,0),(x-7,y,0),(x+7,y,0),(x+10,y,0),
                                               (x,y-10,0),(x,y-7,0),(x,y+7,0),(x,y+10,0)]}).draw(shader)
    gpu.state.blend_set(blend)


class BBE_GT_shape_brush(bpy.types.Gizmo):
    bl_idname = 'BBE_GT_shape_brush'
    __slots__ = ('hit',)

    def setup(self):
        self.hit = None
        self.use_draw_hover = True

    def test_select(self, context, location):
        from . import shape_studio
        root = shapes.selected_root(context)
        previous = self.hit
        hit = None
        if root is not None and root.bbe_shape.studio_tab == 'SCULPT':
            x,y,w,h,_ = shape_studio.rect(context, root)
            if not (x <= location[0] <= x+w and y <= location[1] <= y+h):
                hit = pick(context, root, location)
        self.hit = hit
        # Blender redraws on a highlighted-gizmo change, not every motion
        # inside that same gizmo. This brush covers the entire surface: its
        # ray hit can move while its selection ID remains zero.
        changed = (previous is None) != (hit is None)
        if previous is not None and hit is not None:
            changed = ((previous[1]-hit[1]).length_squared > 1e-12 or
                       (previous[2]-hit[2]).length_squared > 1e-12)
        if changed and context.area:
            context.area.tag_redraw()
        return 0 if self.hit else -1

    def draw(self, context):
        root = shapes.selected_root(context)
        if root and self.hit and self.is_highlight and not self.is_modal:
            from .curve_widgets import canvas
            with canvas(context):
                outline(context, root, self.hit)

    def draw_select(self, context, select_id):
        pass


class BBE_OT_shape_stroke(bpy.types.Operator):
    bl_idname = 'bbe.shape_stroke'
    bl_label = 'Sculpt Shape'
    bl_description = 'Drag from this exact surface point; Ctrl-drag moves along the surface normal'
    bl_options = {'UNDO','BLOCKING'}

    def invoke(self, context, event):
        from . import curve_tools
        root = shapes.selected_root(context)
        if not root or root.bbe_shape.studio_tab != 'SCULPT':
            return {'CANCELLED'}
        press = curve_tools.press_position(context,event)
        self.xy = (press.mouse_region_x, press.mouse_region_y)
        self.hit = pick(context, root, self.xy)
        if not self.hit:
            return {'CANCELLED'}
        try:
            self.patch = shape_surface.Patch(root) if root.get(shape_surface.DRAFT) else Patch(root)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'},str(error))
            return {'CANCELLED'}
        self.area = context.area
        self.region = context.region
        self.root = root
        self.inverse = root.matrix_world.inverted_safe()
        self.first_hit = self.hit
        self.press_xy = self.xy
        self.mode = root.bbe_shape.sculpt_brush
        self.preview = False
        self.preview_lines = []
        self.radius = root.bbe_shape.sculpt_radius
        self.strength = root.bbe_shape.sculpt_strength
        self.apply(context, self.xy, first=True)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            result = self.release(context)
            if result != {'RUNNING_MODAL'}:
                return result
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def apply(self, context, xy, first=False, normal_drag=False):
        patch = self.patch
        if self.mode == 'GRAB':
            slot, world, _ = self.first_hit
            point = view3d_utils.region_2d_to_location_3d(context.region,context.region_data,xy,world)
            drag = np.asarray(self.inverse.to_3x3() @ (point-world))
            if normal_drag:
                up = (self.press_xy[0], self.press_xy[1]+1)
                pixel = view3d_utils.region_2d_to_location_3d(context.region,context.region_data,up,world)
                pixel_size = (self.inverse.to_3x3() @ (pixel-world)).length
                drag = patch.normals[patch.index[slot]] * (xy[1]-self.press_xy[1]) * pixel_size
                point = world + self.root.matrix_world.to_3x3() @ Vector(drag)
            patch.brush('GRAB',patch.index[slot],np.asarray(self.inverse @ world),self.radius,self.strength,drag)
            self.hit = (slot,point,self.first_hit[2])
        else:
            hit = self.first_hit if first else pick(context,self.root,xy)
            if hit is None:
                self.hit = None
                self.xy = xy
                return
            local = np.asarray(self.inverse @ hit[1])
            # Integrate by distance travelled, independent of mouse polling rate.
            distance = np.linalg.norm(self.inverse.to_3x3() @ (hit[1]-self.hit[1])) if self.hit else 0.
            amount = .25 if first or self.hit is None else min(1.,distance/self.radius)
            self.hit = hit
            patch.brush(self.mode,patch.index[hit[0]],local,self.radius,amount*self.strength)
        self.xy = xy
        self.area.tag_redraw()

    def draw_overlay(self):
        import blf
        import gpu
        from gpu_extras.batch import batch_for_shader
        context = bpy.context
        if context.region != self.region:
            return
        if self.hit and not self.preview:
            outline(context,self.root,self.hit)
        if self.mode != 'DETAIL':
            return
        project = lambda p:view3d_utils.location_3d_to_region_2d(context.region,context.region_data,
                                                                   self.root.matrix_world @ Vector(p))
        pairs = []
        if self.preview:
            for a,b in self.preview_lines:
                start,end = project(a),project(b)
                if start is not None and end is not None:
                    pairs.extend(((*start,0),(*end,0)))
        else:
            for i in self.patch.marked:
                p = project(self.patch.points[i])
                if p is not None:
                    pairs.extend(((p.x-3,p.y,0),(p.x+3,p.y,0),(p.x,p.y-3,0),(p.x,p.y+3,0)))
        if pairs:
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            shader.bind()
            shader.uniform_float('color',(.25,1.,.75,1.))
            batch_for_shader(shader,'LINES',{'pos':pairs}).draw(shader)
        if self.preview:
            blf.size(0,17)
            blf.position(0,24,38,0)
            blf.color(0,1,1,1,1)
            blf.draw(0,self.message)

    def finish(self):
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle,'WINDOW')
            self.handle = None
        self.area.tag_redraw()

    def cancel(self, context):
        self.patch.cancel()
        self.finish()

    def release(self, context):
        patch = self.patch
        if self.mode != 'DETAIL':
            if not any(np.max(np.abs(patch.output[i]-patch.tiles[i])) > 1e-7 for i in patch.changed):
                if getattr(patch,'limited',False):
                    self.report({'INFO'},'Stroke limited to prevent a fold. Try a smaller move or Smooth.')
                self.cancel(context)
                return {'CANCELLED'}
            try:
                patch.commit()
            except (ValueError,RuntimeError) as error:
                self.cancel(context)
                self.report({'WARNING'},str(error))
                return {'CANCELLED'}
            if getattr(patch,'limited',False):
                self.report({'INFO'},'Stroke limited to keep the surface intact. Continue with a smaller move.')
            self.finish()
            return {'FINISHED'}
        old_count = len(patch.pieces)
        try:
            count = patch.detail(self.root.bbe_shape.sculpt_detail)
            if count == old_count:
                raise ValueError('Paint adjacent pieces to combine them.')
        except ValueError as error:
            self.report({'INFO'},str(error))
            self.finish()
            return {'CANCELLED'}
        # Draw the proposed tile footprints while the real build is still intact.
        anchor_matrix = {anchor:np.linalg.inv(patch.base_inverse[i]) for i,anchor in enumerate(patch.surface.anchors)}
        for slot,(anchor,offset) in patch.records.items():
            if offset is None or patch.surface.records.get(slot) == [anchor,offset]:
                continue
            tile = anchor_matrix[anchor] @ offset
            corners = [tile[:3,3] + tile[:3,:2] @ (np.array(s)*patch.footprint*.5)
                       for s in ((-1,-1),(-1,1),(1,1),(1,-1))]
            self.preview_lines.extend(zip(corners,corners[1:]+corners[:1]))
        self.message = f'{old_count} → {count} pieces ({count-old_count:+d})   ·   Enter or click to apply   ·   Esc to cancel'
        self.preview = True
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'ESC','RIGHTMOUSE','WINDOW_DEACTIVATE'}:
            self.cancel(context)
            return {'CANCELLED'}
        if self.preview:
            if event.type in {'RET','NUMPAD_ENTER','LEFTMOUSE'} and event.value == 'PRESS':
                previous = self.root.get(KEY)
                save(self.root,self.patch.surface,self.patch.records)
                try:
                    shapes.build(context,owner=self.root)
                except (ValueError,RuntimeError) as error:
                    if previous is None:
                        del self.root[KEY]
                    else:
                        self.root[KEY] = previous
                    self.report({'WARNING'},str(error))
                    self.finish()
                    return {'CANCELLED'}
                self.finish()
                return {'FINISHED'}
        elif event.type in {'MOUSEMOVE','LEFTMOUSE'}:
            xy = (event.mouse_region_x,event.mouse_region_y)
            if xy != self.xy:
                if self.mode == 'GRAB':
                    self.apply(context,xy,normal_drag=event.ctrl)
                else:
                    # Sample between sparse mouse events so a fast stroke still paints a strip.
                    start = Vector(self.xy)
                    offset = Vector(xy) - start
                    steps = min(48, max(1, int(np.ceil(offset.length / 10))))
                    for k in range(1, steps+1):
                        self.apply(context, tuple(start + offset*(k/steps)))
            if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                return self.release(context)
        return {'RUNNING_MODAL'}


class BBE_OT_shape_sculpt_reset(bpy.types.Operator):
    bl_idname = 'bbe.shape_sculpt_reset'
    bl_label = 'Reset all sculpt strokes and local detail?'
    bl_options = {'UNDO'}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self,event)

    def execute(self, context):
        root = shapes.selected_root(context)
        if root and (root.get(shape_surface.KEY) or root.get(shape_surface.DRAFT)):
            if root.get(shape_surface.DRAFT):shape_surface.cancel(root)
            previous=root.pop(shape_surface.KEY,None)
            legacy=root.pop(KEY,None)
            try:shapes.build(context,owner=root)
            except (ValueError,RuntimeError) as error:
                if previous is not None:root[shape_surface.KEY]=previous
                if legacy is not None:root[KEY]=legacy
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            obj=shape_surface.control(root)
            if obj:shape_surface.erase([obj])
            return {'FINISHED'}
        if not root or KEY not in root:
            return {'CANCELLED'}
        previous = root[KEY]
        del root[KEY]
        try:
            shapes.build(context,owner=root)
        except (ValueError,RuntimeError) as error:
            root[KEY] = previous
            self.report({'WARNING'},str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


CLASSES = (shape_surface.BBE_OT_sculpt_surface, BBE_OT_shape_stroke, BBE_OT_shape_sculpt_reset, BBE_GT_shape_brush)

