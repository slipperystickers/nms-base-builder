"""Exosuit and Multi-Tool inventory panels for the selected save slot."""
import copy
from functools import partial
import textwrap
from types import SimpleNamespace

import bpy
import gpu
import blf

from .. import menu_surface as surface, string_field
from . import equipment_data as data, equipment_files, equipment_manager
from . import weapon_rack
from . import manager_names
from . import ship_inventory_art, ship_roll_finder
from . import ship_core as core, ship_inventory as catalogue, ship_management as paint
from .save_editor_utils import ShowMessageBox

SESSION = None
ACTIVE_UI = None
TECH = 'Inventory_TechOnly'
CARGO = 'Inventory'
WIDTH, HEIGHT = paint.PANEL_WIDTH, paint.PANEL_HEIGHT


def redraw():
    if ACTIVE_UI:
        try:
            ACTIVE_UI._area.tag_redraw()
        except ReferenceError:
            pass


def finish_dialog():
    if SESSION is not None:
        SESSION['busy'] = False
        redraw()


def release_view():
    global SESSION, ACTIVE_UI
    if ACTIVE_UI is not None:
        from . import equipment_staff
        equipment_staff.clear_previews()
    SESSION = ACTIVE_UI = None


def initialize(base, context, host, kind):
    """Attach the equipment view to the manager's existing viewport and save draft."""
    global SESSION, ACTIVE_UI
    ACTIVE_UI = SimpleNamespace(
        _host=host, _area=host._area, _region=host._region, _window=context.window,
        _panel_drag=None, _drag=None, _bounds=None, _buttons=[], _cells=[], _pointer=(-100,-100))
    SESSION = dict(base, kind=None, views={}, dirty=False, busy=False, source_scene=context.scene)
    try:
        select_kind(kind)
    except Exception:
        release_view()
        raise


def select_kind(kind):
    """Keep each tab's selection and scroll position while sharing staged equipment edits."""
    s = SESSION
    previous = s.copy()
    if s['kind'] is not None:
        s['views'][s['kind']] = {key: s[key] for key in
            ('context', 'index', 'tab', 'selected', 'page', 'tool_page')}
    state = s['views'].get(kind) or dict(context=s['context'], index=None, tab=TECH,
                                         selected=(0,0), page=0, tool_page=0)
    s.update(state, kind=kind, edit=None, special_from=None, error='', rack_view=False)
    try:
        refresh()
        if s['tools'] and kind not in s['views']:
            s['tool_page'] = [index for index, _ in s['tools']].index(s['index']) // 10
    except Exception:
        s.update(previous)
        raise
    ACTIVE_UI._drag = ACTIVE_UI._panel_drag = ACTIVE_UI._bounds = None
    ACTIVE_UI._buttons, ACTIVE_UI._cells = [], []


def inventory_args():
    return tuple(SESSION[key] for key in ('root', 'context', 'kind', 'index', 'tab'))


def refresh(select_index=None):
    """Rebuild detached inventory and previews after a draft or target change."""
    s = SESSION
    s.pop('preview_appearance',None)
    if select_index is not None:
        s['index'] = select_index
    s['tools'], s['stats'], s['tool'] = [], {}, None
    s['editable_appearance'] = False
    s.update(inv=None,cells={},valid=set(),special=set(),adjacency={})
    if s['kind'] == 'MULTITOOL':
        s['tools'] = data.tools(s['root'], s['context'])
        if not s['tools']:
            redraw()
            return
        indices = [i for i, name in s['tools']]
        equipped = data.active_tool_index(s['root'], s['context'])
        s['equipped'] = equipped
        if s['index'] not in indices:
            s['index'] = equipped if equipped in indices else indices[0]
        s['tool'] = data.tool(s['root'], s['context'], s['index'])
        s['editable_appearance'] = s['tool'] is not None
        if s['tool'] is None and s['index'] == equipped:
            player = core.player(s['root'],s['context'])
            current = core.get(player,'CurrentWeapon',{})
            if isinstance(current, dict):
                resource = core.get(current,'Resource',current)
                if isinstance(resource, dict) and core.get(resource,'Filename'):
                    s['tool'] = {'Resource':resource}
    s['inv'] = data.current_inventory(*inventory_args())
    if s['kind'] == 'MULTITOOL':
        s['stats'] = data.inventory_stats(s['inv'])
    s['cells'] = {(i['Index']['X'], i['Index']['Y']): i for i in s['inv']['Slots']}
    s['valid'] = {(p['X'], p['Y']) for p in s['inv']['ValidSlotIndices']}
    s['special'] = {(p['Index']['X'], p['Index']['Y']) for p in s['inv'].get('SpecialSlots', [])
                    if p.get('Type', {}).get('InventorySpecialSlotType') == 'TechBonus'}
    s['adjacency'] = catalogue.links(s['inv'])
    redraw()


def reset_selection():
    s = SESSION
    s.update(selected=(0, 0), page=0, tool_page=0, special_from=None, edit=None, error='')
    if ACTIVE_UI:
        ACTIVE_UI._drag = None
    refresh()
    if s['tools']:
        s['tool_page'] = [i for i, name in s['tools']].index(s['index']) // 10


def stage_inventory(inv):
    data.set_inventory(*inventory_args(), inv)
    SESSION.update(dirty=True, error='')
    refresh()


def filter_items(picker, context):
    if not SESSION:
        return
    kind, tech = SESSION['kind'], SESSION['tab'] == TECH
    picker.results.clear()
    picker.active = 0
    needle = picker.search.casefold().strip()
    entries = catalogue.EQUIPMENT_TECHNOLOGY if tech else catalogue.CATALOGUE
    for entry in entries:
        allowed = catalogue.equipment_technology_allowed(entry,kind) if tech else entry['type'] in ('Product','Substance')
        if allowed and needle in (entry['name']+' '+entry['id']).casefold():
            row = picker.results.add()
            row.item_id, row.name = entry['id'], entry['name'] or entry['id']
            if len(picker.results) >= 250:
                break


class BBE_PG_equipment_catalog(bpy.types.PropertyGroup):
    search: bpy.props.StringProperty(name='Search name or ID',update=filter_items)
    results: bpy.props.CollectionProperty(type=paint.BBE_PG_ship_catalog_item)
    active: bpy.props.IntProperty()


class BBE_OT_equipment_add_item(bpy.types.Operator):
    bl_idname = 'bbe.equipment_add_item'
    bl_label = 'Add Equipment Item'
    amount: bpy.props.IntProperty(name='Quantity / charge',min=1,max=999999,default=1)
    roll: bpy.props.StringProperty(name='Procedural roll',default='00000',maxlen=5)

    def invoke(self, context, event):
        if not SESSION or not SESSION.get('inv'):
            return {'CANCELLED'}
        self._session = SESSION
        self._target = tuple(SESSION[k] for k in ('kind','context','index','tab','selected'))
        picker = context.window_manager.bbe_equipment_catalog
        picker.search = ''
        filter_items(picker,context)
        return context.window_manager.invoke_props_dialog(self,width=535,confirm_text='Add to draft')

    def draw(self,context):
        picker = context.window_manager.bbe_equipment_catalog
        self.layout.prop(picker,'search')
        self.layout.template_list('BBE_UL_ship_catalog','equipment',picker,'results',picker,'active',rows=8)
        if picker.results:
            entry = catalogue.BY_ID[picker.results[picker.active].item_id]
            if entry['type'] != 'Technology' or entry.get('chargeable'):
                self.layout.prop(self,'amount')
            if entry.get('procedural'):
                self.layout.prop(self,'roll')

    def execute(self, context):
        if not SESSION or SESSION is not getattr(self, '_session', None):
            return {'CANCELLED'}
        try:
            if self._target != tuple(SESSION[k] for k in ('kind','context','index','tab','selected')):
                raise ValueError('The selected inventory changed. Choose a slot again.')
            inv = copy.deepcopy(SESSION['inv'])
            pos = SESSION['selected']
            if pos not in SESSION['valid'] or pos in SESSION['cells']:
                raise ValueError('Select an unlocked empty slot first.')
            picker = context.window_manager.bbe_equipment_catalog
            if not picker.results:
                raise ValueError('Choose an item in the search results.')
            entry = catalogue.BY_ID[picker.results[picker.active].item_id]
            catalogue.place_items(inv, entry, pos, self.amount, self.roll)
            stage_inventory(inv)
            return {'FINISHED'}
        except (ValueError, KeyError) as exc:
            SESSION['error'] = str(exc)
            return {'CANCELLED'}
        finally:
            finish_dialog()

    def cancel(self, context):
        if SESSION is getattr(self, '_session', None):
            finish_dialog()


def searchable(s, item):
    return (s['tab'] == TECH and not s.get('rack_view') and item is not None
            and ship_roll_finder.supported(item)
            and catalogue.equipment_technology_allowed(catalogue.info(item), s['kind']))


def manual_roll():
    SESSION['busy'] = True
    bpy.ops.bbe.equipment_review('INVOKE_DEFAULT', action='EDIT', manual=True)


class BBE_OT_equipment_review(bpy.types.Operator):
    bl_idname = 'bbe.equipment_review'
    bl_label = 'Equipment/Ship Manager'
    action: bpy.props.EnumProperty(items=[(a, a.title(), '') for a in ('EDIT','REMOVE')])
    manual: bpy.props.BoolProperty(default=False, options={'HIDDEN','SKIP_SAVE'})
    quantity: bpy.props.IntProperty(name='Quantity / charge', min=-1, max=2147483647)
    roll: bpy.props.StringProperty(name='Procedural roll', maxlen=5)

    def invoke(self, context, event):
        if not SESSION:
            return {'CANCELLED'}
        self._session = SESSION
        item = SESSION.get('cells', {}).get(SESSION['selected'])
        if self.action in ('EDIT','REMOVE') and not item:
            finish_dialog()
            return {'CANCELLED'}
        if self.action == 'EDIT':
            if not self.manual and searchable(SESSION, item):
                try:
                    search = ship_roll_finder.RollSearch(item, ship_roll_finder.target(SESSION))
                except (ValueError, OSError, KeyError, ship_roll_finder.BadZipFile):
                    self.report({'WARNING'}, 'Roll data unavailable. Enter a roll manually.')
                else:
                    SESSION.update(roll_search=search, special_from=None, error='')
                    ACTIVE_UI._roll_buttons = []
                    ACTIVE_UI._roll_bar = (0, 0, 0, 0)
                    ACTIVE_UI._drag = None
                    finish_dialog()
                    return {'FINISHED'}
            self.quantity = item['Amount']
            self.roll = item['Id'].partition('#')[2]
        titles = {'EDIT':'Edit inventory item', 'REMOVE':'Remove inventory item?'}
        return context.window_manager.invoke_props_dialog(self, width=480, title=titles[self.action])

    def draw(self, context):
        s = SESSION
        if not s:
            return
        layout = self.layout
        item = s['cells'][s['selected']]
        layout.label(text=catalogue.display_name(item))
        layout.label(text=item['Id'])
        if self.action == 'EDIT':
            if item['Type']['InventoryType'] != 'Technology' or catalogue.info(item).get('chargeable'):
                layout.prop(self, 'quantity')
            if '#' in item['Id']:
                layout.prop(self, 'roll')
            if item['Type']['InventoryType'] == 'Technology' and not (
                    catalogue.info(item).get('chargeable') or '#' in item['Id']):
                layout.label(text='This installed technology has no editable charge or roll.')
        else:
            layout.label(text='Remove this item from the draft?')

    def execute(self, context):
        s = SESSION
        if not s or s is not getattr(self, '_session', None):
            return {'CANCELLED'}
        try:
            inv = copy.deepcopy(s['inv'])
            item = paint.at(inv, s['selected'])
            if self.action == 'REMOVE':
                inv['Slots'].remove(item)
            else:
                if self.quantity != item['Amount']:
                    if not 0 <= self.quantity <= item['MaxAmount']:
                        raise ValueError(f'Enter an amount from 0 to {item["MaxAmount"]}.')
                    item['Amount'] = self.quantity
                if '#' in item['Id'] and self.roll != item['Id'].partition('#')[2]:
                    catalogue.set_roll(item, self.roll)
            stage_inventory(inv)
            return {'FINISHED'}
        except Exception as exc:
            s['error'] = str(exc)
            return {'CANCELLED'}
        finally:
            finish_dialog()

    def cancel(self, context):
        if SESSION is getattr(self, '_session', None):
            finish_dialog()


def layout_target(s):
    if s['kind'] != 'MULTITOOL' or s['tab'] != TECH:
        raise ValueError('Select a multi-tool to copy or paste technology.')
    archived = bool(s.get('rack_view'))
    return s['context'], s.get('rack_index') if archived else s['index'], archived


def layout_target_name(s, target):
    context, index, archived = target
    return data.tool_name(s['root'], context, index, archived=archived) or f'Multi-Tool {index+1}'


class BBE_OT_equipment_paste_technology(bpy.types.Operator):
    bl_idname = 'bbe.equipment_paste_technology'
    bl_label = 'Replace Multi-Tool Technology'
    bl_description = 'Review the copied modules and slot layout before replacing this tool’s technology'

    def invoke(self, context, event):
        s = SESSION
        if not s or not s.get('tool_technology_clipboard'):
            return {'CANCELLED'}
        self._session = s
        try:
            self._target = layout_target(s)
            self._before = data.tool_inventory(s['root'], *self._target)
            self._destination = layout_target_name(s, self._target)
            self._clipboard = s['tool_technology_clipboard']
            s['busy'] = True
            return context.window_manager.invoke_props_dialog(self, width=500, confirm_text='Replace Technology')
        except (ValueError, KeyError, TypeError) as exc:
            s['error'] = str(exc)
            finish_dialog()
            return {'CANCELLED'}

    def draw(self, context):
        panel = paint.i18n.localized_layout(self.layout)
        panel.label(text=f"Copy from {self._clipboard['name']}", icon='COPYDOWN')
        panel.label(text=f"Replace technology on {self._destination}", icon='PASTEDOWN')
        layout = self._clipboard['layout']
        charged = sum(row.get('Type', {}).get('InventorySpecialSlotType') == 'TechBonus'
                      for row in layout['SpecialSlots'])
        panel.label(text=f"{len(layout['Slots'])} installed modules · {len(layout['ValidSlotIndices'])} unlocked cells · {charged} hyperslots")
        panel.label(text='This replaces the entire technology layout in the draft.')
        panel.label(text='Use Save Changes to write it to the selected save slot.')

    def execute(self, context):
        s = SESSION
        if not s or s is not getattr(self, '_session', None):
            return {'CANCELLED'}
        try:
            if (self._target != layout_target(s) or self._clipboard is not s.get('tool_technology_clipboard')
                    or self._before != data.tool_inventory(s['root'], *self._target)):
                raise ValueError('The destination or copied layout changed. Review the paste again.')
            changed = equipment_files.stage_tool_layout(s, *self._target, self._clipboard['layout'])
            s.update(selected=(0,0), page=0, special_from=None)
            refresh()
            s['error'] = (f"Copied technology from {self._clipboard['name']} to {self._destination}."
                          if changed else 'This tool already has the copied technology layout.')
            return {'FINISHED'}
        except (ValueError, KeyError, TypeError) as exc:
            s['error'] = str(exc)
            return {'CANCELLED'}
        finally:
            finish_dialog()

    def cancel(self, context):
        if SESSION is getattr(self, '_session', None):
            finish_dialog()


def button(ui, x, y, w, label, action, *, selected=False, enabled=True, height=28, primary=False, grade=None):
    box = (x, y, w, height)
    hover = enabled and paint.inside_box(*ui._mouse, box)
    fill = surface.HOVER if selected or hover else surface.paint.mix(surface.SURFACE, surface.TEXT, .065)
    colour = surface.TEXT if enabled else surface.MUTED
    if primary and enabled:
        fill, _, colour = surface.primary_button_colors(surface.PRIMARY, surface.TEXT, hover)
    paint.rounded_rect(*box, fill, 5)
    if selected:
        paint.rounded_rect(x+2,y+4,3,height-8,surface.ACCENT,1.5)
    badge = grade in data.TOOL_CLASSES
    paint.text(x+8, y+height/2-4, label, 12, colour, w-39 if badge else w-14)
    if badge:
        icon = ship_inventory_art.icon_key('Badge',grade)
        paint.FRAME['icons'].append((icon,'Badge',grade,x+w-29,y+(height-28)/2,28))
    if enabled:
        ui._buttons.append((*box, action))


def layer(s, scale, origin):
    frame = paint.empty_frame(scale, origin)
    frame['atlas_session'] = s
    return frame


def draw_grid(ui, s):
    x0, top, pitch = 220, 476, 60
    for row in range(6):
        for col in range(10):
            pos = (col, row+s['page']*6)
            x, y = x0+pitch*col, top-(row+1)*pitch
            box = (x, y, pitch-3, pitch-3)
            item = s['cells'].get(pos)
            held = ui._drag and ui._drag[0] == pos
            special = pos in s['special']
            edge = surface.EDGE
            if special:
                edge = (.86,.38,1,1)
            if pos in s['adjacency']:
                edge = (*s['adjacency'][pos]['colour'], 1)
            if pos == s['selected'] or ui._drag and pos in s['valid'] and paint.inside_box(*ui._mouse, box):
                edge = surface.TEXT
            paint.rounded_rect(*box, edge, 5)
            fill = surface.INK if pos not in s['valid'] else surface.SURFACE
            paint.rounded_rect(x+2,y+2,pitch-7,pitch-7,fill,4)
            if item and not held:
                paint.draw_item_face(item,x+4,y+4,pitch-11,None,surface.TEXT)
            if special:
                paint.icon_overlay(x+3,y+17,17,12,(.12,.04,.16,.96))
                paint.text(x+4,y+19,'SC',9,(.96,.73,1,1))
            if pos not in s['valid']:
                paint.text(x+6,y+24,'Locked',10,surface.MUTED,pitch-12)
            ui._cells.append((*box,pos))


def storage_tabs(ui, s, tools, carried, rack):
    counts = (len(tools),sum(data.owned(core.get(row,'MultitoolData')) for row in rack))
    for i,(label,total) in enumerate((('Carried',len(carried)),('Weapon Rack',len(rack)))):
        x,y,w,h = (24,458,77,49) if i==0 else (105,458,83,49)
        selected = bool(i) == bool(s.get('rack_view'))
        hot = paint.inside_box(*ui._mouse,(x,y,w,h))
        fill, ink = (surface.HOVER if hot else surface.SURFACE), surface.TEXT
        if selected:
            fill,_,ink = surface.primary_button_colors(surface.PRIMARY,surface.TEXT,hot)
        paint.rounded_rect(x,y,w,h,surface.ACCENT if selected else surface.EDGE,5)
        paint.rounded_rect(x+1,y+1,w-2,h-2,fill,4)
        for line,size,dy in ((label,12,29),(f'{counts[i]} / {total}',11,10)):
            blf.size(0,size)
            paint.text(x+(w-blf.dimensions(0,line)[0])/2,y+dy,line,size,ink,w-4)
        ui._buttons.append((x,y,w,h,('rack_view',bool(i))))


def tool_title(ui, s, index, title, archived):
    if data.tool_name(s['root'],s['context'],index,archived=archived) is None:
        paint.text(220,564,title,18,surface.TEXT,362)
    else:
        manager_names.draw(ui,s,220,555,360,title)
    grade = data.tool_class(s['root'],s['context'],index,archived=archived)
    paint.text(602,565,'Class',13,surface.MUTED)
    for i,choice in enumerate(data.TOOL_CLASSES):
        button(ui,646+i*42,553,37,choice,('tool_class',choice),selected=choice==grade,
               primary=choice==grade,enabled=grade is not None)


def rename_tool(s, text):
    archived = bool(s.get('rack_view'))
    index = s['rack_index'] if archived else s['index']
    changed = data.set_tool_name(s['root'],s['context'],index,text,archived=archived)
    if changed:
        refresh()
    return changed


def draw_tool_loadout(ui, s):
    button(ui,850,89,222,'Copy all technology',('copy_technology',None),height=23)
    button(ui,850,62,222,'Paste all technology',('paste_technology',None),height=23,
           enabled=bool(s.get('tool_technology_clipboard')))


def draw_panel(ui, s):
    paint.panel_background(WIDTH, HEIGHT)
    equipment_manager.draw_tabs(ui,s['kind'])
    dirty = equipment_manager.dirty()
    edit = s.get('edit')
    pending = manager_names.pending(s) or (edit and edit['text'] != str(s['stats'][edit['stat']]))
    status = 'Editing name' if manager_names.pending(s) else 'Editing stat' if pending else 'Unsaved draft' if dirty else 'Saved snapshot'
    paint.text(WIDTH-335,HEIGHT-37,status,13,surface.ACCENT if dirty or pending else surface.MUTED,110)
    button(ui,WIDTH-218,HEIGHT-48,126,'Save Changes',('save',None),enabled=dirty or pending,primary=True,height=34)
    button(ui,WIDTH-84,HEIGHT-48,68,'Close',('close',None),height=34)
    paint.rect(16,HEIGHT-59,WIDTH-32,1,surface.EDGE)
    if s['kind']=='MULTITOOL' and s.get('preview_expanded'):
        paint.rounded_rect(14,57,1072,537,surface.SURFACE,10)
        paint.text(29,560,'Model preview',18,surface.TEXT)
        paint.text(29,28,'Left-drag to pan   ·   Right-drag to orbit   ·   Scroll to zoom at the pointer',12,surface.MUTED)
        button(ui,796,550,116,'Reset view',('preview_reset',None))
        button(ui,920,550,151,'Back to tools',('preview_expand',False))
        return
    for x,w in ((14,185),(208,620),(838,248)):
        paint.rounded_rect(x,57,w,537,surface.SURFACE,10)
    paint.text(26,564,'Save context',16,surface.TEXT)
    for i,ctx in enumerate(core.contexts(s['root'])):
        button(ui,26+i*80,521,77,'Main' if ctx=='Main' else 'Expedition',('context',ctx),selected=ctx==s['context'])
    if s['kind'] == 'MULTITOOL':
        tools = s['tools']
        player = core.player(s['root'], s['context'])
        rack = weapon_rack.archived(player)
        carried = core.get(player,'Multitools',[])
        storage_tabs(ui,s,tools,carried,rack)
        if s.get('rack_view'):
            draw_rack(ui,s,rack)
            return
        first = s['tool_page']*10
        for j,(index,name) in enumerate(tools[first:first+10]):
            prefix = '● ' if index == s.get('equipped') else ''
            grade = data.tool_class(s['root'],s['context'],index)
            button(ui,26,405-j*32,159,prefix+name,('tool',index),selected=index==s['index'],height=28,grade=grade)
        if len(tools)>10:
            button(ui,26,105,75,'Previous',('toolpage',-1),enabled=first>0)
            button(ui,106,105,79,'Next',('toolpage',1),enabled=first+10<len(tools))
        button(ui,26,68,159,'Create staff…',('staff','CREATE'))
        button(ui,26,143,159,'Move to weapon rack',('archive',None),enabled=bool(tools))
        if carried and not any(weapon_rack.vacant(record) for record in carried):
            paint.text(27,109,'All carried slots are full',12,(1,.71,.42,1),159)
    title = 'Exosuit' if s['kind']=='EXOSUIT' else dict(s['tools']).get(s['index'], 'Multi-Tool')
    if s['kind']=='MULTITOOL' and s['tools']:
        tool_title(ui,s,s['index'],title,False)
    else:
        paint.text(220,565,title,18,surface.TEXT,590)
    if s['inv'] is None:
        paint.text(220,508,s.get('error') or 'No owned multi-tools in this save context.',14,
                   (1,.71,.42,1) if s.get('error') else surface.MUTED,600)
        return
    button(ui,220,518,120,'Technology',('tab',TECH),selected=s['tab']==TECH)
    if s['kind']=='EXOSUIT':
        button(ui,346,518,102,'Cargo',('tab',CARGO),selected=s['tab']==CARGO)
    if s['tab']==CARGO:
        button(ui,672,518,143,'Rows 7–12' if s['page'] else 'Rows 1–6',('page',1-s['page']))
    draw_grid(ui, s)
    cell = s['selected']
    item = s['cells'].get(cell)
    if s['kind']=='MULTITOOL':
        paint.draw_hyperslot_buttons(partial(button, ui), cell, s['valid'], s['special'])
        if len(s['special'])>4:
            paint.text(220,103,f"{len(s['special'])} supercharged slots. More than four may cause instability.",
                       12,(1,.71,.42,1),590)
    edit_label = 'Edit / Roll' if searchable(s, item) else 'Edit item'
    tools = [('Add item','add',cell in s['valid'] and not item), (edit_label,'edit',bool(item)),
             ('Remove','remove',bool(item)), ('Unlock slots','unlock',True)]
    if s['kind']=='EXOSUIT':
        tools.append(('Move hyperslot','special',cell in s['special']))
    for j,(label,op,enabled) in enumerate(tools):
        button(ui,220+j*119,71,113,label,(op,None),enabled=enabled)
    if s['kind']=='MULTITOOL':
        from . import equipment_staff
        caption = equipment_staff.preview_caption(s['tool']) if s['tool'] else 'Tool appearance unavailable'
        paint.text(850,565,'Tool preview',15,surface.TEXT,145)
        paint.text(850,544,caption,10,surface.MUTED,224)
        if s['index']==s['equipped']:
            paint.text(1004,566,'Equipped',11,surface.ACCENT,76)
        if s['editable_appearance'] and equipment_staff.is_modular(s['tool']):
            button(ui,850,390,222,'Edit staff…',('staff','EDIT'))
        paint.text(850,358,'Saved base stats',14,surface.TEXT)
        for i,(name,val) in enumerate(s['stats'].items()):
            y = 315-i*30
            edit = s.get('edit')
            active = edit and edit['stat']==name
            paint.text(850,y+10,name,12,surface.TEXT,124)
            button(ui,977,y,95,'' if active else f'{val:.4f}',('stat',name),selected=bool(active),height=26)
            if active:
                scale = paint.FRAME['scale']
                _, visible, left, anchor, caret = string_field.text_geometry(edit, scale, 977*scale, 95*scale)
                lo, hi = sorted((anchor/scale, caret/scale))
                if hi > lo:
                    paint.rounded_rect(lo, y+4, hi-lo, 18, surface.EDGE, 2)
                paint.text(left/scale, y+8, visible, 13, surface.TEXT, 87)
                paint.rect(caret/scale, y+4, 1.2, 18, surface.ACCENT)
    sy = 170 if s['kind']=='MULTITOOL' else 543
    paint.text(850,sy,'Selected slot',15,surface.TEXT)
    paint.text(850,sy-28,catalogue.display_name(item) if item else ('Empty' if cell in s['valid'] else 'Locked'),
               13,surface.TEXT,221)
    if item:
        paint.text(850,sy-50,item['Id'],11,surface.MUTED,221)
    if s['kind'] == 'MULTITOOL':
        draw_tool_loadout(ui, s)
    message = s.get('error') or ('Click an unlocked destination for this hyperslot. Esc cancels.' if s['special_from']
               else 'Drag items to move or swap them.')
    for i,line in enumerate(textwrap.wrap(message, 145)[:2]):
        paint.text(24,33-i*15,line,12,(1,.71,.42,1) if s['error'] else surface.MUTED,WIDTH-48)


def draw(ui):
    s = SESSION
    ctx = bpy.context
    if ui is not ACTIVE_UI or ctx.area != ui._area or ctx.window != ui._window or ctx.region.type != 'WINDOW':
        return
    bounds, scale, limits = paint.panel_geometry(ctx.area,ctx.region,max(.75,ctx.preferences.system.ui_scale),ui._host._panel_position)
    ui._bounds, ui._scale, ui._limits = bounds, scale, limits
    origin = bounds[:2]
    ui._buttons, ui._cells = [], []
    ui._preview_box = None
    ui._mouse = ((ui._pointer[0]-origin[0])/scale, (ui._pointer[1]-origin[1])/scale)
    previous = paint.FRAME
    surface.use_theme(ctx)
    gpu.state.blend_set('ALPHA')
    try:
        paint.FRAME = layer(s,scale,origin)
        if s.get('roll_search') is not None:
            ship_roll_finder.draw(paint, ui, WIDTH, HEIGHT, s['roll_search'])
            paint.flush_frame()
            return
        draw_panel(ui,s)
        grid = paint.FRAME
        held = None
        if ui._drag:
            pos,gx,gy = ui._drag
            item = s['cells'].get(pos)
            if item:
                held = paint.FRAME = layer(s,scale,origin)
                x,y = ui._mouse[0]-gx,ui._mouse[1]-gy
                paint.rounded_rect(x+3,y-3,57,57,(0,0,0,.45),5)
                paint.rounded_rect(x,y,57,57,surface.TEXT,5)
                paint.rounded_rect(x+2,y+2,53,53,surface.INK,4)
                paint.draw_item_face(item,x+4,y+4,49,None,surface.TEXT)
        paint.FRAME = grid
        paint.flush_frame(extra_icons=held['icons'] if held else ())
        if s['tool'] or s.get('rack_view'):
            draw_preview(ui,s,scale,origin)
        if held:
            paint.FRAME = held
            paint.flush_frame()
        elif not (s['busy'] or s['edit'] or s.get('name_edit') or ui._panel_drag
                  or s['special_from'] is not None):
            pos = next((box[4] for box in ui._cells if paint.inside_box(*ui._mouse, box)), None)
            item = s['cells'].get(pos)
            if pos in s['valid'] and item and item.get('Type', {}).get('InventoryType') == 'Technology':
                paint.draw_technology_hover(item, pos in s['special'], ui._mouse,
                                            WIDTH, HEIGHT, scale, origin)
    finally:
        paint.FRAME = previous
        gpu.state.blend_set('NONE')

def draw_rack(ui,s,rack):
    entries = [(i,row) for i,row in enumerate(rack) if data.owned(core.get(row,'MultitoolData'))]
    if not entries:
        paint.text(220,564,'Weapon rack',18,surface.TEXT)
        paint.text(220,511,'The weapon rack is empty.' if rack else 'No weapon rack in this save context.',14,surface.MUTED)
        return
    selected = s.get('rack_index')
    if selected not in dict(entries):
        selected = s['rack_index'] = entries[0][0]
    for j,(index,row) in enumerate(entries):
        name = core.get(row,'ArchivedName') or core.get(core.get(row,'WeaponClass'),'WeaponStatClass','Multi-Tool')
        grade = data.tool_class(s['root'],s['context'],index,archived=True)
        button(ui,220+(j//9)*299,510-(j%9)*42,289,f'{index+1:02}   {name}',('rack_index',index),
               selected=index==selected,grade=grade)
    row = rack[selected]
    tool_title(ui,s,selected,data.tool_name(s['root'],s['context'],selected,archived=True) or 'Archived multi-tool',True)
    paint.text(850,565,'Tool preview',16,surface.TEXT,220)
    store = core.get(core.get(row,'MultitoolData'),'Store')
    paint.text(850,388,f"{len(core.get(store,'Slots',[]))} installed items",13,surface.TEXT,220)
    draw_tool_loadout(ui, s)
    button(ui,220,71,194,'Move to carried tools',('retrieve',selected))
    if s.get('error'):
        paint.text(24,29,s['error'],14,(1,.7,.42,1),WIDTH-48)


def draw_preview(ui, s, scale, origin):
    from . import equipment_orbit, equipment_staff
    paint.FRAME = layer(s,scale,origin)
    gpu.state.blend_set('ALPHA')
    tool = s['tool']
    if s.get('rack_view'):
        rack = weapon_rack.archived(core.player(s['root'],s['context']))
        index = s.get('rack_index')
        tool = core.get(rack[index],'MultitoolData') if index is not None and index < len(rack) else None
    if tool and (not s.get('rack_view') or data.owned(tool)):
        appearance = s.get('preview_appearance')
        if appearance is None or appearance[0] is not tool:
            equipped_custom = None
            if not s.get('rack_view') and s['index']==s['equipped']:
                records = core.get(core.player(s['root'],s['context']),'CharacterCustomisationData')
                if isinstance(records,list) and len(records)>2:
                    equipped_custom = core.get(records[2],'CustomData')
            key = equipment_staff._key(tool,equipped_custom)
            s['preview_appearance'] = tool,key
        else:
            key = appearance[1]
        if not all(key[0]) or equipment_orbit.framing(key[0],0) is None:
            return
        if getattr(ui,'_preview_key',None) != key:
            ui._preview_key = key
            ui._camera = equipment_orbit.Camera()
        expanded = s.get('preview_expanded')
        box = (27,68,1043,475) if expanded else (847,437,230,104)
        ui._preview_box = box
        equipment_orbit.draw(key,ui._camera,box,paint.FRAME)
        if not expanded:
            button(ui,850,417,222,'Enlarge preview…',('preview_expand',True),height=19)
            paint.flush_frame()


def do_action(op, arg, context):
    s = SESSION
    if op == 'preview_expand':
        s['preview_expanded'] = arg
    elif op == 'preview_reset':
        from .equipment_orbit import Camera
        ACTIVE_UI._camera = Camera()
    elif op == 'manager_tab':
        s['preview_expanded'] = False
        equipment_manager.switch_tab(arg,context)
    elif op == 'close':
        bpy.ops.bbe.ship_discard('INVOKE_DEFAULT')
    elif op == 'save':
        bpy.ops.bbe.ship_save()
    elif op == 'copy_technology':
        target = layout_target(s)
        layout = core.copy_technology_layout(data.tool_inventory(s['root'], *target))
        name = layout_target_name(s, target)
        s['tool_technology_clipboard'] = {'layout': layout, 'name': name}
        s.update(special_from=None, error=f'Copied all technology from {name}. Select a destination tool and choose Paste all technology.')
    elif op == 'paste_technology':
        s['special_from'] = None
        bpy.ops.bbe.equipment_paste_technology('INVOKE_DEFAULT')
    elif op in ('edit','remove'):
        s['busy'] = True
        bpy.ops.bbe.equipment_review('INVOKE_DEFAULT',action=op.upper())
    elif op == 'add':
        s['busy'] = True
        bpy.ops.bbe.equipment_add_item('INVOKE_DEFAULT')
    elif op == 'rack_view':
        s.update(rack_view=arg,rack_index=None,error='',special_from=None)
    elif op == 'rack_index':
        s.update(rack_index=arg,error='')
    elif op in ('rename','tool_class'):
        archived = bool(s.get('rack_view'))
        index = s['rack_index'] if archived else s['index']
        if op == 'rename':
            manager_names.start(s,data.tool_name(s['root'],s['context'],index,archived=archived))
        elif data.set_tool_class(s['root'],s['context'],index,arg,archived=archived):
            s.update(dirty=True,error='')
            refresh()
    elif op in ('archive','retrieve'):
        retrieve = op == 'retrieve'
        dest = weapon_rack.transfer(s['root'],s['context'],arg if retrieve else s['index'],
                                   retrieve=retrieve,journal=s.setdefault('rack_transfers',[]))
        s.update(index=dest if retrieve else None, dirty=True,rack_view=not retrieve,rack_index=dest)
        reset_selection()
    elif op == 'staff':
        s['busy'] = True
        result = bpy.ops.bbe.equipment_staff('INVOKE_DEFAULT',action=arg)
        if 'CANCELLED' in result:
            finish_dialog()
    elif op in ('context','tool','tab'):
        if op == 'context':
            s.update(context=arg,index=None,rack_index=None,rack_view=False)
        elif op == 'tool':
            s['index'] = arg
        else:
            s['tab'] = arg
        reset_selection()
    elif op == 'toolpage':
        s['tool_page'] += arg
    elif op == 'page':
        s.update(page=arg,error='')
    elif op == 'special':
        s.update(special_from=s['selected'],error='')
    elif op in ('add_special','remove_special'):
        inv = copy.deepcopy(s['inv'])
        if op == 'add_special':
            core.add_supercharge(inv,s['selected'])
        else:
            core.remove_supercharge(inv,s['selected'])
        stage_inventory(inv)
        s['special_from'] = None
    elif op == 'unlock':
        inv = copy.deepcopy(s['inv'])
        core.unlock(inv,tech=s['tab']==TECH)
        if inv != s['inv']:
            stage_inventory(inv)
    elif op == 'stat':
        val = str(s['stats'][arg])
        s['edit'] = dict(stat=arg,text=val,anchor=0,caret=len(val))
        s['error'] = ''


def edit_stat(context, event):
    s = SESSION
    edit = s['edit']
    if event.type=='LEFTMOUSE' and event.value=='RELEASE':
        return True
    if event.value != 'PRESS':
        return True
    if event.type in ('ESC','RIGHTMOUSE'):
        s.update(edit=None,error='')
    elif event.type in ('RET','NUMPAD_ENTER','LEFTMOUSE','TAB'):
        value = float(edit['text'].strip())
        if value != s['stats'][edit['stat']]:
            data.set_stat(s['root'],s['context'],s['index'],edit['stat'],value)
            s['dirty'] = True
            refresh()
        s.update(edit=None,error='')
        return event.type != 'LEFTMOUSE'
    else:
        string_field.handle_key(edit,context,event)
    return True


def handle_event(self, context, event):
    s = SESSION
    if ACTIVE_UI is not self or not s:
        return {'FINISHED'}
    if s['busy'] or context.window != self._window or not self._bounds:
        return {'PASS_THROUGH'}
    search = s.get('roll_search')
    if not search and not s['edit'] and not s.get('name_edit') and event.type not in ('LEFTMOUSE','MOUSEMOVE','RIGHTMOUSE','ESC',
            'WHEELUPMOUSE','WHEELDOWNMOUSE','WINDOW_DEACTIVATE'):
        return {'PASS_THROUGH'}
    mx,my = event.mouse_x-self._region.x,event.mouse_y-self._region.y
    previous_pointer = self._pointer
    self._pointer = (-1,-1) if event.type == 'WINDOW_DEACTIVATE' else (mx,my)
    x = (mx-self._bounds[0])/self._scale
    y = (my-self._bounds[1])/self._scale
    inside = paint.inside_box(mx,my,self._bounds)
    try:
        if search and not self._panel_drag:
            if not inside and 'MOUSE' in event.type and not search.dragging:
                return {'PASS_THROUGH'}
            if (event.type == 'LEFTMOUSE' and event.value == 'PRESS' and y >= HEIGHT-39
                    and not any(paint.inside_box(mx, my, b) for b in self._roll_buttons)):
                self._panel_drag = mx-self._bounds[0], my-self._bounds[1]
                return {'RUNNING_MODAL'}
            # Read the live draft again so a changed target cannot overwrite a newer edit.
            return ship_roll_finder.modal(
                self, event, s, lambda: data.current_inventory(*inventory_args()),
                stage_inventory, manual_roll)
        if manager_names.handle(s,rename_tool,context,event,mx,my):
            redraw()
            return {'RUNNING_MODAL'}
        box = getattr(self,'_preview_box',None)
        if (s['kind']=='MULTITOOL' and box and not s['edit'] and not self._drag and not self._panel_drag
                and self._camera.input(event,x,y,box)):
            redraw()
            return {'RUNNING_MODAL'}
        if s.get('preview_expanded') and event.type=='ESC' and event.value=='PRESS':
            s['preview_expanded'] = False
            redraw()
            return {'RUNNING_MODAL'}
        if s['edit'] and edit_stat(context,event):
            redraw()
            return {'RUNNING_MODAL'}
        if self._panel_drag:
            if event.type=='MOUSEMOVE':
                gx,gy = self._panel_drag
                a,b,c,d = self._limits
                self._host._panel_position = max(a,min(c,mx-gx)),max(b,min(d,my-gy))
            elif event.type in ('ESC','WINDOW_DEACTIVATE','RIGHTMOUSE') or (event.type=='LEFTMOUSE' and event.value=='RELEASE'):
                self._panel_drag = None
            redraw()
            return {'RUNNING_MODAL'}
        if self._drag and event.type in ('ESC','RIGHTMOUSE','WINDOW_DEACTIVATE'):
            self._drag = None
            redraw()
            return {'RUNNING_MODAL'}
        if not self._drag and (not inside or event.type == 'WINDOW_DEACTIVATE'):
            if paint.inside_box(*previous_pointer, self._bounds):
                redraw()
            return {'PASS_THROUGH'}
        cell_box = next((box for box in self._cells if paint.inside_box(x,y,box)),None)
        cell = cell_box[4] if cell_box else None
        if event.type=='LEFTMOUSE' and event.value=='RELEASE' and self._drag:
            start = self._drag[0]
            self._drag = None
            if cell is not None and start != cell:
                inv = copy.deepcopy(s['inv'])
                core.move_item(inv,start,cell)
                stage_inventory(inv)
                s['selected'] = cell
        elif event.type=='LEFTMOUSE' and event.value=='PRESS':
            action = next((box[4] for box in self._buttons if paint.inside_box(x,y,box)),None)
            if action:
                do_action(*action,context)
            elif y>=600:
                self._panel_drag = mx-self._bounds[0],my-self._bounds[1]
            elif cell is not None:
                s.update(selected=cell,error='')
                if s['special_from'] is not None:
                    inv = copy.deepcopy(s['inv'])
                    core.move_supercharge(inv,s['special_from'],cell)
                    stage_inventory(inv)
                    s['special_from'] = None
                elif cell in s['cells']:
                    self._drag = cell,x-cell_box[0],y-cell_box[1]
        elif event.type in ('WHEELUPMOUSE','WHEELDOWNMOUSE') and s['tab']==CARGO:
            s['page'] = int(event.type=='WHEELDOWNMOUSE')
        elif event.type=='ESC' and event.value=='PRESS':
            if s['special_from'] is not None:
                s.update(special_from=None,error='')
            else:
                do_action('close',None,context)
    except Exception as exc:
        s.update(busy=False,error=str(exc))
    redraw()
    return {'FINISHED'} if SESSION is None else {'RUNNING_MODAL'}


class BBE_OT_equipment_management(bpy.types.Operator):
    bl_idname = 'bbe.equipment_management'
    bl_label = 'Equipment/Ship Manager'
    kind: bpy.props.EnumProperty(items=[('SHIPS','Ships',''),('EXOSUIT','Exosuit',''),('MULTITOOL','Multi-Tool','')],
                                 default='SHIPS',options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        manager = getattr(context.scene,'nms_save_data',None)
        return bool(manager and manager.get_current_slot_data())

    def invoke(self, context, event):
        return self.execute(context)

    def execute(self, context):
        try:
            return equipment_manager.open_manager(context, self.kind)
        except Exception as exc:
            ShowMessageBox(str(exc),title='Equipment/Ship Manager',icon='ERROR')
            return {'CANCELLED'}


CLASSES = (BBE_PG_equipment_catalog, BBE_OT_equipment_add_item, BBE_OT_equipment_review,
           BBE_OT_equipment_paste_technology, BBE_OT_equipment_management)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.bbe_equipment_catalog = bpy.props.PointerProperty(type=BBE_PG_equipment_catalog)


def unregister():
    release_view()
    del bpy.types.WindowManager.bbe_equipment_catalog
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


