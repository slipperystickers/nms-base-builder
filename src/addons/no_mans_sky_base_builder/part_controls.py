"""Reversible proxy display controls and contextual two-part snapping."""
from . import i18n
import bpy
import gpu
from bpy.app.handlers import persistent
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Matrix, Vector
from . import circuit_test, cable_connections, door_circuit, repeat_along, snap_markers, hab_stairs

ROOF='BBE Interior Cutaway'
BEAM='BBE Magnetic Beam'
BEAM_IDS={'B_MAG_1X1','B_MAG_1X2'}
ROOMS={'MAINROOM','MAINROOMCUBE','MAINROOM_WATER','MAINROOMCUBE_W','BIOROOM',
       'CUBEROOM','CUBEGLASS','CUBEROOM_SPACE','CUBEROOMB_SPACE','CUBEROOMC_SPACE',
       'NPCFRIGTERM','CORRIDOR','CORRIDORC','CORRIDORL','CORRIDORT','CORRIDORX','GLASSCORRIDOR',
       'CORRIDOR_SPACE','CORRIDORL_SPACE','CORRIDORT_SPACE','CORRIDORX_SPACE','CORSTAIRS_SPACE'}
_busy=False


def enclosed(obj):
    if obj is None or obj.type!='MESH':return False
    pid=obj.get('ObjectID','')
    return pid in ROOMS or pid.startswith(('B_COK_','B_HAB','FRE_ROOM_','FRE_CORR_'))


def node_group(name):
    group=bpy.data.node_groups.new(name,'GeometryNodeTree')
    group.interface.new_socket(name='Geometry',in_out='INPUT',socket_type='NodeSocketGeometry')
    group.interface.new_socket(name='Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
    source=group.nodes.new('NodeGroupInput');dest=group.nodes.new('NodeGroupOutput')
    delete=group.nodes.new('GeometryNodeDeleteGeometry');delete.domain='FACE';delete.mode='ALL'
    group.links.new(source.outputs['Geometry'],delete.inputs['Geometry'])
    group.links.new(delete.outputs['Geometry'],dest.inputs['Geometry'])
    return group,source,delete


def roof_group():
    group=bpy.data.node_groups.get(ROOF+' v1')
    if group:return group
    group,source,delete=node_group(ROOF+' v1')
    height=group.interface.new_socket(name='Opening Height',in_out='INPUT',socket_type='NodeSocketFloat')
    height.default_value=.65;height.min_value=.15;height.max_value=.95
    bounds=group.nodes.new('GeometryNodeBoundBox')
    group.links.new(source.outputs['Geometry'],bounds.inputs['Geometry'])
    lower=group.nodes.new('ShaderNodeSeparateXYZ');upper=group.nodes.new('ShaderNodeSeparateXYZ')
    group.links.new(bounds.outputs['Min'],lower.inputs[0]);group.links.new(bounds.outputs['Max'],upper.inputs[0])
    level=group.nodes.new('ShaderNodeMapRange')
    group.links.new(source.outputs['Opening Height'],level.inputs['Value'])
    group.links.new(lower.outputs['Y'],level.inputs['To Min']);group.links.new(upper.outputs['Y'],level.inputs['To Max'])
    position=group.nodes.new('GeometryNodeInputPosition');axis=group.nodes.new('ShaderNodeSeparateXYZ')
    group.links.new(position.outputs[0],axis.inputs[0])
    compare=group.nodes.new('ShaderNodeMath');compare.operation='GREATER_THAN'
    group.links.new(axis.outputs['Y'],compare.inputs[0]);group.links.new(level.outputs['Result'],compare.inputs[1])
    group.links.new(compare.outputs[0],delete.inputs['Selection'])
    clamp=group.nodes.new('ShaderNodeMath');clamp.operation='MINIMUM'
    group.links.new(axis.outputs['Y'],clamp.inputs[0]);group.links.new(level.outputs['Result'],clamp.inputs[1])
    clipped=group.nodes.new('ShaderNodeCombineXYZ')
    group.links.new(axis.outputs['X'],clipped.inputs['X']);group.links.new(axis.outputs['Z'],clipped.inputs['Z'])
    group.links.new(clamp.outputs[0],clipped.inputs['Y'])
    position_node=group.nodes.new('GeometryNodeSetPosition')
    group.links.new(delete.outputs['Geometry'],position_node.inputs['Geometry'])
    group.links.new(clipped.outputs[0],position_node.inputs['Position'])
    destination=next(n for n in group.nodes if n.type=='GROUP_OUTPUT')
    group.links.new(position_node.outputs['Geometry'],destination.inputs['Geometry'])
    return group


def update_roof(obj,context=None):
    if not enclosed(obj):return
    modifier=obj.modifiers.get(ROOF)
    if modifier is None and obj.bbe_hide_ceiling:
        modifier=obj.modifiers.new(ROOF,'NODES')
    if modifier is not None and modifier.node_group is None:
        modifier.node_group=roof_group()
    if modifier is not None:
        modifier.show_viewport=obj.bbe_hide_ceiling
        modifier.show_render=False
        for item in modifier.node_group.interface.items_tree:
            if item.item_type=='SOCKET' and item.in_out=='INPUT' and item.name=='Opening Height':
                interface = getattr(modifier, 'properties', None)
                if hasattr(interface, 'inputs'):
                    # Blender 5.2 stores each socket value inside its input record.
                    interface.inputs[item.identifier]['value'] = obj.bbe_ceiling_height
                else:
                    modifier[item.identifier] = obj.bbe_ceiling_height
        obj.update_tag(refresh={'DATA'})
        if context and context.window_manager:
            for window in context.window_manager.windows:
                for area in window.screen.areas:
                    if area.type == 'VIEW_3D':
                        area.tag_redraw()


def beam_materials(obj):
    return tuple(mat for mat in obj.data.materials if mat and
                 'tractorbeamcone' in (mat.name+' '+mat.get('nms_material_path','')).lower())


def update_beam(obj,context=None):
    if obj.type!='MESH' or obj.get('ObjectID') not in BEAM_IDS:return
    materials=beam_materials(obj)
    if not materials:return
    modifier=obj.modifiers.get(BEAM)
    if modifier is None:
        modifier=obj.modifiers.new(BEAM,'NODES')
    # Bind the actual beam materials, including after switching proxy packs.
    signature='|'.join(mat.name for mat in materials)
    if modifier.node_group is None or modifier.node_group.get('bbe_beam_materials')!=signature:
        group=next((g for g in bpy.data.node_groups if g.get('bbe_beam_materials')==signature),None)
        if group is None:
            group,source,delete=node_group(BEAM)
            previous=None
            for mat in materials:
                selection=group.nodes.new('GeometryNodeMaterialSelection');selection.inputs['Material'].default_value=mat
                output=selection.outputs['Selection']
                if previous is not None:
                    either=group.nodes.new('FunctionNodeBooleanMath');either.operation='OR'
                    group.links.new(previous,either.inputs[0]);group.links.new(output,either.inputs[1]);output=either.outputs[0]
                previous=output
            group.links.new(previous,delete.inputs['Selection']);group['bbe_beam_materials']=signature
        modifier.node_group=group
    enabled=not obj.bbe_show_magnetic_beam
    if modifier.show_viewport!=enabled:modifier.show_viewport=enabled
    if modifier.show_render!=enabled:modifier.show_render=enabled


def display_settings(obj):
    if obj.get('ObjectID') in BEAM_IDS and obj.bbe_show_magnetic_beam:
        return {'bbe_show_magnetic_beam': True}
    if enclosed(obj):
        return {key: getattr(obj, key) for key in ('bbe_hide_ceiling', 'bbe_ceiling_height')
                if obj.is_property_set(key)}
    return {}


def restore_display(obj, entry):
    for key, value in entry.get('display', {}).items():
        if key in ('bbe_hide_ceiling', 'bbe_ceiling_height', 'bbe_show_magnetic_beam'):
            setattr(obj, key, value)


_GROUP_ROOF = 'BBE Group Cutaway'
_ROOF_MODE = 'bbe_group_roof_mode'


def group_roof_modifier(obj):
    if _ROOF_MODE not in obj.data.attributes or obj.modifiers.get(_GROUP_ROOF):
        return
    group = bpy.data.node_groups.get(_GROUP_ROOF)
    if group is None:
        group, _, delete = node_group(_GROUP_ROOF)
        mode = group.nodes.new('GeometryNodeInputNamedAttribute')
        mode.data_type = 'INT'
        mode.inputs['Name'].default_value = _ROOF_MODE
        viewport = group.nodes.new('GeometryNodeIsViewport')
        switch = group.nodes.new('GeometryNodeSwitch')
        switch.input_type = 'INT'
        switch.inputs['True'].default_value = 1   # Full room is render-only.
        switch.inputs['False'].default_value = 2  # Cutaway is viewport-only.
        group.links.new(viewport.outputs[0], switch.inputs['Switch'])
        compare = group.nodes.new('FunctionNodeCompare')
        compare.data_type = 'INT'
        compare.operation = 'EQUAL'
        inputs = [i for i in compare.inputs if i.enabled and i.name in ('A', 'B')]
        group.links.new(mode.outputs['Attribute'], inputs[0])
        group.links.new(switch.outputs[0], inputs[1])
        group.links.new(compare.outputs[0], delete.inputs['Selection'])
    obj.modifiers.new(_GROUP_ROOF, 'NODES').node_group = group


def merge_display_parts(objects):
    """Join each child's display geometry, retaining complete rooms for renders."""
    from .utils import blend_utils
    temporary, meshes, sources = [], [], []

    def scratch(obj):
        part = obj.copy()
        temporary.append(part)
        obj.users_collection[0].objects.link(part)
        if 'ObjectID' in part:
            del part['ObjectID']
        return part

    def mark(mesh, mode):
        from array import array
        attr = mesh.attributes.new(_ROOF_MODE, 'INT', 'FACE')
        attr.data.foreach_set('value', array('i', [mode]) * len(mesh.polygons))

    try:
        for obj in objects:
            is_roof = enclosed(obj) and obj.bbe_hide_ceiling
            is_beam = obj.get('ObjectID') in BEAM_IDS and not obj.bbe_show_magnetic_beam
            if not (is_roof or is_beam):
                sources.append(obj)
                continue
            if is_beam:
                update_beam(obj)
            else:
                update_roof(obj)
            display = scratch(obj)
            for modifier in list(display.modifiers):
                if modifier.name not in (BEAM, ROOF):
                    display.modifiers.remove(modifier)
            graph = bpy.context.evaluated_depsgraph_get()
            evaluated = display.evaluated_get(graph)
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=graph)
            meshes.append(mesh)
            display.modifiers.clear()
            for key, value in obj.data.items():
                if key not in mesh:
                    mesh[key] = value
            display.data = mesh
            sources.append(display)
            if is_roof:
                mark(mesh, 2)
                full = scratch(obj)
                full.modifiers.clear()
                full.data = obj.data.copy()
                meshes.append(full.data)
                mark(full.data, 1)
                sources.append(full)
        merged = blend_utils.merge_objects(sources, 'Grouped_Objects')
        if merged:
            for name in (ROOF, BEAM):
                modifier = merged.modifiers.get(name)
                if modifier:
                    merged.modifiers.remove(modifier)
            group_roof_modifier(merged)
        return merged
    finally:
        if temporary:
            bpy.data.batch_remove(temporary)
        for mesh in meshes:
            if not mesh.users:
                bpy.data.meshes.remove(mesh)


class BBE_OT_select_cable_end(bpy.types.Operator):
    bl_idname = 'bbe.select_cable_end'
    bl_label = 'Select Cable Endpoint'
    bl_description = 'Select the movable endpoint or its attached device for Blender transforms'
    bl_options = {'UNDO', 'INTERNAL'}
    owner: bpy.props.StringProperty(options={'SKIP_SAVE'})
    end: bpy.props.IntProperty(min=-1, max=1)

    def execute(self, context):
        cable = context.scene.objects.get(self.owner)
        if context.mode != 'OBJECT' or not cable or cable.get('ObjectID') not in cable_connections.EDITABLE_LINES:
            return {'CANCELLED'}
        ends = cable_connections.endpoints(cable)
        if not all(ends):
            return {'CANCELLED'}
        if self.end == -1:
            if any(cable_connections.attached_device(end) is not None for end in ends):
                return {'CANCELLED'}
            objects = ends
        else:
            end = ends[self.end]
            objects = (cable_connections.attached_device(end) or end,)
        if any(obj.hide_select or not obj.visible_get(view_layer=context.view_layer) for obj in objects):
            self.report({'WARNING'}, 'The endpoint or its device is hidden or locked for selection.')
            return {'CANCELLED'}
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        context.view_layer.objects.active = objects[0]
        return {'FINISHED'}


class BBE_OT_part_display(bpy.types.Operator):
    bl_idname='bbe.part_display';bl_label='Part Display';bl_options={'REGISTER','UNDO'}
    bl_description='Open the interior for decorating, or toggle the magnetic beam; game exports retain the complete part'
    owner: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    def invoke(self, context, event):
        self.object = context.scene.objects.get(self.owner) if self.owner else context.active_object
        if not self.object or not (enclosed(self.object) or self.object.get('ObjectID') in BEAM_IDS):
            return {'CANCELLED'}
        return context.window_manager.invoke_popup(self, width=290)

    def draw(self,context):
        obj=self.object
        from .save_editor.function_help import corner_help
        heading = i18n.localized_layout(self.layout).row(align=True)
        heading.label(text=obj.name, icon='OBJECT_DATA')
        corner_help(heading, 'PART_DISPLAY')
        if enclosed(obj):
            i18n.localized_layout(self.layout).prop(obj,'bbe_hide_ceiling',text='Hide Ceiling / Roof')
            if obj.bbe_hide_ceiling:
                i18n.localized_layout(self.layout).prop(obj,'bbe_ceiling_height',text='Opening Height',slider=True)
                i18n.localized_layout(self.layout).label(text='Lower for sloped roofs and upper walls.')
            i18n.localized_layout(self.layout).label(text='Viewport only; full part stays in exports.',icon='INFO')
        if obj.get('ObjectID') in BEAM_IDS:
            i18n.localized_layout(self.layout).prop(obj,'bbe_show_magnetic_beam',text='Show Magnetic Beam')
            i18n.localized_layout(self.layout).label(text='Display only; game part stays intact.',icon='INFO')
    def execute(self,context):return {'FINISHED'}


def message_module(obj):
    return obj is not None and obj.get('ObjectID','').lstrip('^') == 'MESSAGEMODULE'


class BBE_OT_edit_message(bpy.types.Operator):
    bl_idname='bbe.edit_message'
    bl_label='Edit Message'
    bl_description='Edit this Message Module text; saved in its Message custom property and build export'
    bl_options={'REGISTER','UNDO'}
    owner:bpy.props.StringProperty(options={'HIDDEN','SKIP_SAVE'})
    message:bpy.props.StringProperty(name='Message',options={'SKIP_SAVE'})
    @classmethod
    def poll(cls,context):
        return context.mode=='OBJECT' and message_module(context.active_object) and context.active_object.select_get()
    def invoke(self,context,event):
        obj=context.scene.objects.get(self.owner) if self.owner else context.active_object
        if not message_module(obj):return {'CANCELLED'}
        self.owner=obj.name
        self.message=str(obj.get('Message',''))
        return context.window_manager.invoke_props_dialog(self,width=440,confirm_text='Save Message')
    def draw(self,context):
        i18n.localized_layout(self.layout).prop(self,'message',text='')
    def execute(self,context):
        obj=context.scene.objects.get(self.owner) if self.owner else context.active_object
        if not message_module(obj):return {'CANCELLED'}
        obj['Message']=self.message
        obj.update_tag()
        return {'FINISHED'}


class BBE_GT_part_button(bpy.types.Gizmo):
    bl_idname='BBE_GT_part_button'
    __slots__=('label','width','height')
    def setup(self):self.label='';self.width=90;self.height=24
    def draw(self,context):
        from . import curve_widgets as w
        w.update_theme(context)
        shader=gpu.shader.from_builtin('UNIFORM_COLOR')
        x,y=self.matrix_basis.translation[:2];scale=context.preferences.system.ui_scale
        with w.canvas(context):
            w.rounded(shader,x,y,self.width,self.height,5*scale,(.1,.65,.3,.95) if self.is_highlight else (.035,.12,.09,.95))
            w.text(self.label,x+self.width/2,y+7*scale,11*scale,(.65,1,.8,1),'CENTER')
    def draw_select(self,context,select_id):pass
    def test_select(self,context,location):
        x,y=self.matrix_basis.translation[:2]
        return 0 if x<=location[0]<=x+self.width and y<=location[1]<=y+self.height else -1
    def cursor_get(self):return 'HAND'


def position_part_buttons(context, point, buttons):
    """Reserve screen space for the native transform gizmo and the whole button stack."""
    from .bubble_controls import overlap, panel_position
    scale=context.preferences.system.ui_scale
    region=context.region
    pad=8*scale
    left,bottom,right,top=pad,pad,region.width-pad,region.height-pad
    for side in context.area.regions:
        if side.type not in {'UI','TOOLS','HEADER','TOOL_HEADER','ASSET_SHELF','ASSET_SHELF_HEADER'}:continue
        if side.width<=1 or side.height<=1:continue
        if side.alignment=='RIGHT':right=min(right,side.x-region.x-pad)
        if side.alignment=='LEFT':left=max(left,side.x+side.width-region.x+pad)
        if side.alignment=='TOP':top=min(top,side.y-region.y-pad)
        if side.alignment=='BOTTOM':bottom=max(bottom,side.y+side.height-region.y+pad)
    width=max(b.width for b in buttons)
    height=sum(b.height for b in buttons)+5*scale*(len(buttons)-1)
    pivot=context.scene.tool_settings.transform_pivot_point
    positions=[point]
    selected=context.selected_objects
    if pivot=='CURSOR':
        center=context.scene.cursor.location
    elif len(selected)>1 and pivot in {'MEDIAN_POINT','BOUNDING_BOX_CENTER','INDIVIDUAL_ORIGINS'}:
        origins=[o.matrix_world.translation for o in selected]
        if pivot=='BOUNDING_BOX_CENTER':
            center=Vector([(min(v[i] for v in origins)+max(v[i] for v in origins))/2 for i in range(3)])
        else:center=sum(origins,Vector())/len(origins)
    else:center=None
    if center is not None:
        center=location_3d_to_region_2d(region,context.region_data,center)
        if center is not None:positions.append(center)
    radius=(max(48,context.preferences.view.gizmo_size)*1.3 if context.space_data.show_gizmo else 20)*scale
    obstacles=[(c.x-radius,c.y-radius,c.x+radius,c.y+radius) for c in positions]
    x=point.x+radius+pad
    y=max(bottom,min(top-height,point.y+12*scale))
    rect=(x,y,x+width,y+height)
    if x<left or x+width>right or any(overlap(rect,o) for o in obstacles):
        x,y=panel_position(obstacles[-1],obstacles,(left,bottom,right,top),(width,height),gap=pad)
    for button in buttons:
        button.matrix_basis=Matrix.Translation((x,y,0))
        y+=button.height+5*scale


class BBE_GGT_part_controls(bpy.types.GizmoGroup):
    bl_idname='BBE_GGT_part_controls';bl_label='Selected Part Controls'
    bl_space_type='VIEW_3D';bl_region_type='WINDOW';bl_options={'PERSISTENT'}
    @classmethod
    def poll(cls,context):
        from . import curve_surface,cable_targets
        hab_stairs.picking(context)
        from . import alignment_tools
        if alignment_tools._sessions:return False
        if context.mode!='OBJECT' or context.area.as_pointer() in repeat_along._sessions or curve_surface._sessions or cable_targets.session(context):return False
        obj=context.active_object
        return obj is not None and obj.select_get() and (repeat_along.eligible(obj) or message_module(obj) or enclosed(obj) or obj.get('ObjectID') in BEAM_IDS or snap_markers.selected_pair(context) is not None
            or bool(cable_connections.local_sockets(obj, cable_connections.SUPPLY))
            or bool(cable_connections.local_sockets(obj, cable_connections.BYTEBEAT))
            or circuit_test.eligible(obj))
    def setup(self,context):
        self.snap=self.gizmos.new('BBE_GT_part_button');self.snap.use_tooltip=True
        self.display=self.gizmos.new('BBE_GT_part_button');self.display.use_tooltip=True
        self.wiring=self.gizmos.new('BBE_GT_part_button');self.wiring.use_tooltip=True
        self.prox=self.gizmos.new('BBE_GT_part_button');self.prox.use_tooltip=True
        self.power_source = self.gizmos.new('BBE_GT_part_button')
        self.power_source.use_tooltip = True
        self.beat=self.gizmos.new('BBE_GT_part_button');self.beat.use_tooltip=True
        self.supply=self.gizmos.new('BBE_GT_part_button');self.supply.use_tooltip=True
        self.repeat=self.gizmos.new('BBE_GT_part_button');self.repeat.use_tooltip=True
        self.repeat.target_set_operator('bbe.repeat_along')
        self.stairs = self.gizmos.new('BBE_GT_part_button')
        self.stairs.use_tooltip = True
        self.stairs.target_set_operator('bbe.add_hab_stairs')
        self.test = self.gizmos.new('BBE_GT_part_button')
        self.test.use_tooltip = True
        self.input = self.gizmos.new('BBE_GT_part_button')
        self.input.use_tooltip = True
        self.landings = []
    def draw_prepare(self,context):
        obj=context.active_object;scale=context.preferences.system.ui_scale
        point=location_3d_to_region_2d(context.region,context.region_data,obj.matrix_world.translation)
        self.repeat.hide=self.snap.hide=self.display.hide=self.wiring.hide=self.beat.hide=self.prox.hide=self.supply.hide=True
        self.stairs.hide = self.test.hide = self.input.hide = self.power_source.hide = True
        for target in self.landings:
            target.hide = True
        if point is None:return
        self.configure(context,obj,scale)
        buttons=[b for b in (self.repeat,self.stairs,self.snap,self.display,self.supply,self.wiring,self.power_source,self.prox,self.beat,self.input,self.test) if not b.hide]
        if buttons:position_part_buttons(context,point,buttons)

    def configure(self,context,obj,scale):
        study = circuit_test.current(context)
        if circuit_test.eligible(obj):
            testing = study and (obj in study.ids or obj in study.wires)
            self.test.hide = False
            self.test.label = 'Stop Circuit Test' if testing else 'Test Circuit'
            self.test.width, self.test.height = 124*scale, 25*scale
            op = self.test.target_set_operator('bbe.test_circuit')
            op.action, op.owner = ('STOP' if testing else 'START'), obj.name
            if testing and obj in study.switches:
                label = circuit_test.control_label(study, obj)
                if label:
                    self.input.hide = False
                    self.input.label = label
                    self.input.width, self.input.height = 124*scale, 25*scale
                    op = self.input.target_set_operator('bbe.test_circuit')
                    op.action, op.owner = 'INPUT', obj.name
            if testing:
                return
        if repeat_along.eligible(obj) and all(repeat_along.eligible(o) for o in context.selected_objects):
            self.repeat.hide=False;self.repeat.label='Repeat Along';self.repeat.width=104*scale;self.repeat.height=25*scale
        stairs = hab_stairs.shared_landings(context)
        choosing = hab_stairs.picking(context)
        if stairs or choosing:
            self.stairs.hide = False
            self.stairs.label = 'Cancel stair placement' if choosing else 'Add Stairs'
            self.stairs.width = (140 if choosing else 104)*scale
            self.stairs.height = 25*scale
        if choosing:
            self.repeat.hide = True
            while len(self.landings) < len(stairs):
                target = self.gizmos.new('BBE_GT_snap_target')
                target.explicit_pick = True
                target.use_tooltip = True
                self.landings.append(target)
            for target, landing in zip(self.landings, stairs):
                pos = location_3d_to_region_2d(context.region, context.region_data, landing.point)
                if pos is not None:
                    target.hide = False
                    target.radius = 12*scale
                    target.matrix_basis = Matrix.Translation((*pos,0))
                    target.target_set_operator('bbe.add_hab_stairs').slot = landing.ceiling
            return
        if getattr(context.scene, 'bbe_show_connectors', True) and snap_markers.selected_pair(context) and snap_markers.objects(context) is None:
            self.snap.hide=False;self.snap.label='Snap';self.snap.width=70*scale;self.snap.height=25*scale
            self.snap.target_set_operator('bbe.quick_snap')
        if message_module(obj) or enclosed(obj) or obj.get('ObjectID') in BEAM_IDS:
            self.display.hide=False;self.display.label='Edit Message' if message_module(obj) else 'Interior' if enclosed(obj) else 'Beam Options'
            self.display.width=105*scale;self.display.height=25*scale
            self.display.target_set_operator('bbe.edit_message' if message_module(obj) else 'bbe.part_display').owner=obj.name
        if not getattr(context.scene, 'bbe_show_connectors', True):
            return
        if cable_connections.local_sockets(obj, cable_connections.SUPPLY):
            self.supply.hide = False
            self.supply.label = '+Attach Supply'
            self.supply.width, self.supply.height = 115 * scale, 25 * scale
            op = self.supply.target_set_operator('bbe.start_cable_connection')
            op.kind, op.source_name = cable_connections.SUPPLY, obj.name
        if cable_connections.local_sockets(obj, cable_connections.POWER):
            self.wiring.hide = False
            self.wiring.label = '+Attach Wiring'
            self.wiring.width = 110 * scale
            self.wiring.height = 25 * scale
            op = self.wiring.target_set_operator('bbe.start_cable_connection')
            op.kind = cable_connections.POWER
            op.source_name = obj.name
        if obj.get('rig_item') and cable_connections.placement_kind(obj) == cable_connections.POWER:
            from . import wire_selection
            if (len(context.selected_objects) == 1 and wire_selection.single_span_endpoint(obj)
                    and cable_connections.free_control(obj)):
                self.power_source.hide = False
                self.power_source.label = 'Add power source'
                self.power_source.width, self.power_source.height = 135 * scale, 25 * scale
                self.power_source.target_set_operator('bbe.add_power_source').owner = obj.name
        if obj.get('ObjectID') in door_circuit.DOORS:
            self.prox.hide = False
            self.prox.label = '+Prox Control'
            self.prox.width = 110 * scale
            self.prox.height = 25 * scale
            self.prox.target_set_operator('bbe.add_door_proximity').owner = obj.name
        if cable_connections.local_sockets(obj, cable_connections.BYTEBEAT):
            self.beat.hide = False
            self.beat.label = '+Attach ByteBeat'
            self.beat.width = 115 * scale
            self.beat.height = 25 * scale
            op = self.beat.target_set_operator('bbe.start_cable_connection')
            op.kind = cable_connections.BYTEBEAT
            op.source_name = obj.name


@persistent
def changed(scene,depsgraph):
    global _busy
    if _busy:return
    _busy=True
    try:
        for update in depsgraph.updates:
            obj=update.id.original
            if isinstance(obj,bpy.types.Object) and obj.get('ObjectID') in BEAM_IDS:update_beam(obj)
    finally:_busy=False


@persistent
def loaded(*args):
    for obj in bpy.data.objects:
        if obj.get('ObjectID') in BEAM_IDS:update_beam(obj)
        if enclosed(obj) and obj.bbe_hide_ceiling:update_roof(obj)


CLASSES=(BBE_OT_select_cable_end,repeat_along.BBE_OT_repeat_along,hab_stairs.BBE_OT_add_hab_stairs,BBE_OT_edit_message, door_circuit.BBE_OT_door_proximity,BBE_OT_part_display,BBE_GT_part_button,BBE_GGT_part_controls)
def register():
    from .supply_preview import sync_roll
    bpy.types.Object.bbe_supply_roll=bpy.props.FloatProperty(name='Pipe roll',subtype='ANGLE',
        update=sync_roll,description='Rotate both tubes around the span while keeping both endpoints connected')
    bpy.types.Object.bbe_hide_ceiling=bpy.props.BoolProperty(name='Hide Ceiling',default=False,update=update_roof)
    bpy.types.Object.bbe_ceiling_height=bpy.props.FloatProperty(name='Opening Height',default=.65,min=.15,max=.95,subtype='FACTOR',update=update_roof)
    bpy.types.Object.bbe_show_magnetic_beam=bpy.props.BoolProperty(name='Show Magnetic Beam',default=False,update=update_beam)
    for cls in CLASSES:bpy.utils.register_class(cls)
    from . import cable_edit
    cable_edit.register()
    circuit_test.register()
    for handlers in (bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre, bpy.app.handlers.load_pre):
        handlers.append(hab_stairs.clear)
    bpy.app.handlers.load_pre.append(repeat_along.stop)
    bpy.app.handlers.depsgraph_update_post.append(changed);bpy.app.handlers.load_post.append(loaded)
    bpy.app.timers.register(loaded,first_interval=.1)

def unregister():
    from . import cable_edit
    circuit_test.unregister()
    cable_edit.unregister()
    hab_stairs.clear()
    for handlers in (bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre, bpy.app.handlers.load_pre):
        if hab_stairs.clear in handlers:
            handlers.remove(hab_stairs.clear)
    repeat_along.stop()
    if repeat_along.stop in bpy.app.handlers.load_pre:bpy.app.handlers.load_pre.remove(repeat_along.stop)
    if bpy.app.timers.is_registered(loaded):bpy.app.timers.unregister(loaded)
    if changed in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.remove(changed)
    if loaded in bpy.app.handlers.load_post:bpy.app.handlers.load_post.remove(loaded)
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
    for prop in ('bbe_supply_roll','bbe_hide_ceiling','bbe_ceiling_height','bbe_show_magnetic_beam'):delattr(bpy.types.Object,prop)
