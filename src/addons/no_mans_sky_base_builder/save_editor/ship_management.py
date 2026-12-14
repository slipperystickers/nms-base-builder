"""Ship Management: isolated save draft and a draggable inventory grid."""
from .. import i18n, menu_surface as surface
from ..furby_errors import report_error
import copy
import json
import math
import textwrap
import time
import sys
from pathlib import Path
import bpy
import blf
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader
from . import manager_names, ship_core as core, ship_files, ship_repair
from .save_editor_utils import BaseType

SESSION = None
HANDLER = None
FRAME = None
MANAGER_WINDOW = None
SOURCE_WINDOW = None
ACTIVE_UI = None


def repair_orphaned_preview_windows():
    """Recover a main window left on the empty preview by an older build."""
    wm = bpy.context.window_manager
    if wm is None:
        return None
    for window in wm.windows:
        if MANAGER_WINDOW is not None and window == MANAGER_WINDOW:
            continue
        preview = window.scene
        if preview and preview.name.startswith('BBE Ship Management Preview'):
            source_name = preview.get('bbe_ship_management_source_scene')
            source = bpy.data.scenes.get(source_name) if source_name else None
            if source and source != preview:
                window.scene = source
    return None


@persistent
def release_before_load(_):
    close_manager_view()


@persistent
def repair_after_load(_):
    bpy.app.timers.register(repair_orphaned_preview_windows, first_interval=.1)


def state():
    if SESSION is None:
        raise ValueError('Open Ship Management first')
    return SESSION


def current_inventory():
    s=state()
    return core.inventory(s['root'],s['context'],s['index'],s['container'])


def rename_ship(s, text):
    return core.rename_ship(s['root'], s['context'], s['index'], text)


def store_inventory(inv):
    s=state();core.set_inventory(s['root'],s['context'],s['index'],s['container'],inv);s['dirty']=True
    refresh_status(s)


def refresh_status(s):
    s.pop('corvette_art', None)
    root = s['root']
    s['link_issues'], s['slot_issues'], s['fleet_errors'] = {}, {}, {}
    for ctx in core.contexts(root):
        try:
            core.ships(root, ctx)
        except ValueError as exc:
            # The suit and multi-tool inventories can still be used in this context.
            s['fleet_errors'][ctx] = str(exc)
            continue
        s['link_issues'][ctx] = core.link_issues(root, ctx)
        s['slot_issues'][ctx] = ship_repair.inspect_slots(root, ctx)[0]


def pending_repair(s):
    return any(p['context'] == s['context'] for p in s.get('repairs', []))


def at(inv,pos):
    return next((i for i in inv.get('Slots',[]) if i['Index']==dict(X=pos[0],Y=pos[1])),None)


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':area.tag_redraw()


def finish_dialog():
    if SESSION: SESSION['busy']=False
    redraw()


class Dialog:
    def cancel(self,context):finish_dialog()
    def fail(self,exc):
        report_error(self, {'ERROR'},str(exc));finish_dialog();return {'CANCELLED'}


class BBE_OT_ship_copy_technology(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_copy_technology';bl_label='Copy All'
    bl_description='Copy all technology, exact rolls, slot positions and hyperslots from this draft'
    def execute(self,context):
        try:
            s=state();ship=core.ships(s['root'],s['context'])[s['index']]
            if s['container']!='Inventory_TechOnly' or not core.occupied(ship):
                raise ValueError('Select an owned ship and its Technology tab')
            layout=core.copy_technology_layout(current_inventory())
            name=core.get(ship,'Name') or f"Ship {s['index']+1}"
            s['technology_clipboard']={'layout':layout,'name':name}
            s['move_special']=None
            s['error']=f'Copied all technology from {name}. Select another ship and Paste All Technology.'
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


class BBE_OT_ship_paste_technology(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_paste_technology';bl_label='Paste All Technology'
    bl_description='Replace this ship\'s technology and hyperslot layout with the copied snapshot; review before applying'
    def invoke(self,context,event):
        try:
            s=state();ship=core.ships(s['root'],s['context'])[s['index']]
            if s['container']!='Inventory_TechOnly' or not core.occupied(ship):
                raise ValueError('Select an owned ship and its Technology tab')
            if not s.get('technology_clipboard'):raise ValueError('Copy All from a source ship first')
            self._session=s;self._target=(s['context'],s['index'])
            self._before=current_inventory()
            self._clipboard=copy.deepcopy(s['technology_clipboard'])
            self._replacement=core.paste_technology_layout(self._before,self._clipboard['layout'])
            self._destination=core.get(ship,'Name') or f"Ship {s['index']+1}"
            s['busy']=True
            return context.window_manager.invoke_props_dialog(self,width=560,confirm_text='Replace Technology')
        except Exception as exc:return self.fail(exc)
    def draw(self,context):
        l=i18n.localized_layout(self.layout)
        l.label(text='Copy from: '+self._clipboard['name'],icon='COPYDOWN')
        l.label(text='Replace technology on: '+self._destination,icon='PASTEDOWN')
        layout=self._clipboard['layout']
        hyperslots=sum(v['Type']['InventorySpecialSlotType']=='TechBonus' for v in layout['SpecialSlots'])
        l.label(text=f"{len(layout['Slots'])} technologies, {len(layout['ValidSlotIndices'])} unlocked cells, {hyperslots} hyperslots")
        l.label(text='Replaces all existing technology, unlocked cells and hyperslot positions.')
        l.label(text='Preserves exact module rolls, charge, damage and installation state.')
        l.label(text='Cargo, ship identity, class and base stats stay unchanged.')
        l.label(text='Ship-specific technology may not work on a different ship type.',icon='INFO')
        l.label(text='Applied to the draft only. Use Save Changes to write the game save.')
    def execute(self,context):
        try:
            s=state()
            if (s is not getattr(self,'_session',None) or
                (s['context'],s['index'])!=self._target or
                s['container']!='Inventory_TechOnly' or current_inventory()!=self._before or
                s.get('technology_clipboard')!=self._clipboard):
                raise ValueError('The ship or copied technology changed. Review Paste All Technology again.')
            store_inventory(self._replacement)
            s['selected']=(0,0);s['move_special']=None;s['context_menu']=None;s['discard']=False
            s['error']=f"Replaced technology on {self._destination} from {self._clipboard['name']} in the draft."
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


class BBE_OT_ship_class(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_class';bl_label='Ship Class'
    ship_class:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Class',items=[(v,v+' class','') for v in ('C','B','A','S')])
    def invoke(self,context,event):
        s=state();ship=core.ships(s['root'],s['context'])[s['index']]
        if not core.occupied(ship):return self.fail(ValueError('Select an owned ship'))
        self.ship_class=core.get(core.get(core.get(ship,'Inventory',{}),'Class',{}),'InventoryClass','C')
        return context.window_manager.invoke_props_dialog(self,width=440)
    def draw(self,context):
        i18n.localized_layout(self.layout).prop(self,'ship_class',expand=True)
        i18n.localized_layout(self.layout).label(text='Changes ship class; preserves existing rolled base stats.')
        i18n.localized_layout(self.layout).label(text='Inventory, technology and hyperslots are kept.')
    def execute(self,context):
        try:
            s=state();draft=copy.deepcopy(s['root']);core.set_class(draft,s['context'],s['index'],self.ship_class);s['root']=draft;s['dirty']=True
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


# English ship-inventory labels from NMS_LOC1_USENGLISH.
STAT_NAMES = {
    'SHIP_DAMAGE': 'Damage Potential',
    'SHIP_SHIELD': 'Shield Strength',
    'SHIP_HYPERDRIVE': 'Hyperdrive Range',
    'SHIP_AGILE': 'Maneuverability',
}


def ship_stats(ship):
    return core.get(core.get(ship, 'Inventory', {}), 'BaseStatValues', [])


def stat_label(stat):
    stat_id = str(core.get(stat, 'BaseStatID', '')).lstrip('^')
    return STAT_NAMES.get(stat_id, stat_id.removeprefix('SHIP_').replace('_', ' ').title())


def focus_stat(s, row):
    ship = core.ships(s['root'], s['context'])[s['index']]
    stats = ship_stats(ship)
    if not core.occupied(ship) or not 0 <= row < len(stats):
        raise ValueError('Select a ship with saved base stats.')
    stat = stats[row]
    value = core.get(stat, 'Value')
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('This stat has no readable numeric value.')
    # Display the full original value on focus so a click and Enter is lossless.
    value_text = str(value)
    s['stat_edit'] = dict(row=row, stat=stat, text=value_text, anchor=0, caret=len(value_text))
    s['error'] = ''


def commit_stat(s):
    edit = s['stat_edit']
    ship = core.ships(s['root'], s['context'])[s['index']]
    stats = ship_stats(ship)
    if edit['row'] >= len(stats) or stats[edit['row']] is not edit['stat']:
        s.pop('stat_edit')
        s['error'] = 'The selected ship changed. Select the stat again.'
        return False
    try:
        value = float(edit['text'].strip())
        if not math.isfinite(value) or abs(value) > 3.4028234663852886e38:
            raise ValueError
    except (ValueError, OverflowError):
        s['error'] = 'Enter a finite ship stat within the game’s numeric range, or press Esc to cancel.'
        edit['invalid'] = True
        return False
    stat = edit['stat']
    if value != core.get(stat, 'Value'):
        core.put(stat, 'Value', value)
        s['dirty'] = True
    s.pop('stat_edit')
    s['error'] = ''
    return True


def stat_edit_event(s, context, event, region):
    """Return True for consumed events; valid outside clicks continue to their target."""
    if event.value != 'PRESS':
        return True
    edit = s['stat_edit']
    if event.type == 'LEFTMOUSE' and 'bounds' in edit:
        x, y, w, h, scale = edit['bounds']
        mx, my = event.mouse_x - region.x, event.mouse_y - region.y
        if x <= mx <= x+w and y <= my <= y+h:
            first, visible, left = edit['visible']
            blf.size(0, 13*scale)
            caret = first + min(range(len(visible)+1),
                                key=lambda i: abs(left + blf.dimensions(0, visible[:i])[0] - mx))
            edit['caret'] = caret
            if not event.shift:
                edit['anchor'] = caret
            return True
    if event.type in {'ESC', 'RIGHTMOUSE'}:
        s.pop('stat_edit')
        s['error'] = ''
    elif event.type in {'RET', 'NUMPAD_ENTER', 'TAB', 'LEFTMOUSE'}:
        if commit_stat(s):
            if event.type == 'LEFTMOUSE':
                return False
            if event.type == 'TAB':
                ship = core.ships(s['root'], s['context'])[s['index']]
                focus_stat(s, (edit['row'] + (-1 if event.shift else 1)) % len(ship_stats(ship)))
    else:
        from .. import string_field
        old, anchor, caret = edit['text'], edit['anchor'], edit['caret']
        string_field.handle_key(edit, context, event)
        if len(edit['text']) > 64:
            edit.update(text=old, anchor=anchor, caret=caret)
            s['error'] = 'Enter a numeric value of up to 64 characters.'
            return True
        if edit['text'] != old:
            edit.pop('invalid', None)
            s['error'] = ''
    return True


def draw_stat_fields(self, ship, x, top, width):
    from .. import menu_surface as ui
    edit = SESSION.get('stat_edit')
    for index, stat in enumerate(ship_stats(ship)):
        y = top - 26
        value = core.get(stat, 'Value')
        active = edit is not None and edit['row'] == index
        field_width = max(54, min(123, width * .41))
        field_x = x + width - field_width
        text(x, y + 10, stat_label(stat), 12, ui.TEXT, field_x - x - 4)
        outline = (1., .44, .30, 1.) if active and edit.get('invalid') else ui.ACCENT if active else ui.EDGE
        rounded_rect(field_x, y, field_width, 26, outline, 5)
        rounded_rect(field_x + 1, y + 1, field_width - 2, 24, ui.SURFACE, 4)
        if active:
            from .. import string_field
            scale = FRAME['scale']
            bounds = field_x*scale, y*scale, field_width*scale, 26*scale
            first, visible, left, anchor, caret = string_field.text_geometry(edit, scale, bounds[0], bounds[2])
            ox, oy = FRAME['origin']
            edit['visible'] = first, visible, ox + left
            edit['bounds'] = (ox + bounds[0], oy + bounds[1], bounds[2], bounds[3], scale)
            lo, hi = sorted((anchor/scale, caret/scale))
            if hi > lo:
                rounded_rect(lo, y+5, hi-lo, 21, ui.HOVER, 2)
            text(left/scale, y+10, visible, 13, ui.TEXT)
            rect(caret/scale, y+6, 1.3, 19, ui.ACCENT)
        else:
            label = f'{value:.4f}' if type(value) in (int, float) else '—'
            text(field_x + 7, y + 10, label, 12, ui.TEXT, field_width - 13)
        self._buttons.append((x, y, width, 26, ('stat_field', index)))
        top -= 29
    return top


class BBE_OT_ship_stats(bpy.types.Operator):
    bl_idname = 'bbe.ship_stats'
    bl_label = 'Edit Ship Stats'
    bl_description = 'Edit base stats directly in the Ship Manager'
    @classmethod
    def poll(cls, context):
        return SESSION is not None and ACTIVE_UI is not None and not SESSION.get('busy')
    def execute(self, context):
        try:
            focus_stat(state(), 0)
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        redraw()
        return {'FINISHED'}


class BBE_OT_ship_add(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_add';bl_label='Add Minimal Corvette'
    ship_name:bpy.props.StringProperty(name='Name',default='New Corvette',maxlen=80)
    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self,width=430)
    def draw(self,context):
        i18n.localized_layout(self.layout).label(text='Create an S-class starter Corvette in the selected EMPTY slot.')
        i18n.localized_layout(self.layout).prop(self,'ship_name')
        i18n.localized_layout(self.layout).label(text='Staged until Save Changes. Then export your Blender build to it.')
    def execute(self,context):
        try:
            s=state();draft=copy.deepcopy(s['root']);core.add_minimal(draft,s['context'],s['index'],self.ship_name);s['root']=draft;s['dirty']=True
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


def roll_choices(self,context):
    from . import ship_inventory as catalog
    s=SESSION
    values=[('KEEP','Current roll','Keep the number shown below')]
    if s:
        item=at(current_inventory(),s['selected'])
        if item:
            values += [(v,'#'+v,'Existing roll for this exact upgrade in this save') for v in catalog.known_rolls(s['root'],item['Id'])]
    # Keep strings alive for Blender's dynamic enum.
    BBE_OT_ship_item._choices=values
    return values


class BBE_OT_ship_item(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_item';bl_label='Edit Inventory Item'
    bl_description='Edit this item quantity or procedural roll, or remove the selected item from the draft'
    action:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", items=[('EDIT','Edit',''),('REMOVE','Remove','')])
    amount:bpy.props.IntProperty(name='Quantity / charge',min=-1,max=2147483647)
    roll:bpy.props.StringProperty(name='Procedural roll',description='Decimal RNG suffix after #. Preview the module bonuses below before applying',options={'TEXTEDIT_UPDATE'})
    existing:bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Reuse existing roll',items=roll_choices)
    manual:bpy.props.BoolProperty(default=False,options={'HIDDEN','SKIP_SAVE'})
    def invoke(self,context,event):
        state()['busy']=True
        item=at(current_inventory(),state()['selected'])
        if not item:return self.fail(ValueError('Select an item first'))
        if self.action=='EDIT' and not self.manual:
            from . import ship_roll_finder
            if ship_roll_finder.supported(item):
                ship_roll_finder.open_search(sys.modules[__name__])
                redraw();return {'FINISHED'}
        self.amount=item['Amount'];self.roll=item['Id'].split('#',1)[1] if '#' in item['Id'] else ''
        self.existing='KEEP'
        return context.window_manager.invoke_props_dialog(self,width=470)
    def draw(self,context):
        from . import ship_inventory as catalog
        item=at(current_inventory(),state()['selected']);l=i18n.localized_layout(self.layout)
        l.label(text=catalog.display_name(item));l.label(text=item['Id'])
        if self.action=='REMOVE':l.label(text='Remove this item from the draft?',icon='TRASH');return
        entry=catalog.info(item)
        if item['Type']['InventoryType']!='Technology':
            l.prop(self,'amount',text='Total quantity')
            l.label(text=f"{catalog.required_cells(entry,self.amount)} slot(s) needed; capacity {catalog.capacity_for(entry)} each" if entry else f"Saved capacity: {item['MaxAmount']}")
        elif entry.get('chargeable'):
            l.prop(self,'amount',text='Charge')
            l.label(text=f"Charge capacity: {item['MaxAmount']}")
        if '#' in item['Id'] or catalog.info(item).get('procedural'):
            l.prop(self,'roll');l.prop(self,'existing')
        if item['Type']['InventoryType']=='Technology':
            preview=copy.deepcopy(item)
            if self.roll:
                try:catalog.set_roll(preview,self.existing if self.existing!='KEEP' else self.roll)
                except ValueError:
                    l.label(text='Enter a decimal roll from 00000 to 99999.',icon='ERROR');return
            draw_bonus_details(l,preview)
    def execute(self,context):
        from . import ship_inventory as catalog
        try:
            inv=current_inventory();item=at(inv,state()['selected'])
            if not item:raise ValueError('Item no longer exists')
            if self.action=='REMOVE':inv['Slots'].remove(item)
            else:
                entry=catalog.info(item)
                if item['Type']['InventoryType']!='Technology' and entry:
                    roll=item['Id'].split('#',1)[1] if '#' in item['Id'] else '00000'
                    catalog.place_items(inv,entry,state()['selected'],self.amount,roll,replace=item)
                else:
                    if not -1<=self.amount<=item['MaxAmount']:raise ValueError('Charge exceeds capacity')
                    if entry.get('chargeable'):item['Amount']=self.amount
                if self.roll:catalog.set_roll(item,self.existing if self.existing!='KEEP' else self.roll)
            store_inventory(inv)
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


def draw_bonus_details(layout,item):
    from . import ship_technology_stats
    detail=ship_technology_stats.details(item)
    box=layout.box()
    box.label(text='Technology bonuses',icon='INFO')
    for name,value in detail['rows']:
        row=box.row();row.label(text=name);row.label(text=value)
    for note in detail['notes']:
        for line in textwrap.wrap(note,68):box.label(text=line)


class BBE_OT_ship_technology_details(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_technology_details';bl_label='Technology Bonuses'
    bl_description='Inspect this module bonus values before supercharge and adjacency'
    def invoke(self,context,event):
        item=at(current_inventory(),state()['selected'])
        if not item:return self.fail(ValueError('Select a technology first'))
        state()['busy']=True
        return context.window_manager.invoke_props_dialog(self,width=520,confirm_text='Close')
    def draw(self,context):
        from . import ship_inventory as catalog
        item=at(current_inventory(),state()['selected'])
        l=i18n.localized_layout(self.layout)
        if item:
            l.label(text=catalog.display_name(item))
            l.label(text=item['Id']);draw_bonus_details(l,item)
    def execute(self,context):
        finish_dialog();return {'FINISHED'}


class BBE_PG_ship_catalog_item(bpy.types.PropertyGroup):
    item_id:bpy.props.StringProperty()


def search_changed(self,context):
    from . import ship_inventory as catalog
    if not SESSION:return
    ship=core.ships(SESSION['root'],SESSION['context'])[SESSION['index']]
    tech=SESSION['container']=='Inventory_TechOnly'
    needle=self.search.casefold().strip();self.results.clear();self.active=0
    for item in catalog.CATALOGUE:
        if catalog.allowed(item,ship,tech) and (not needle or needle in (item['id']+' '+item['name']).casefold()):
            row=self.results.add();row.item_id=item['id'];row.name=item['name'] or item['id']
            if len(self.results)>=250:break


class BBE_PG_ship_catalog(bpy.types.PropertyGroup):
    search:bpy.props.StringProperty(name='Search name or ID',update=search_changed)
    results:bpy.props.CollectionProperty(type=BBE_PG_ship_catalog_item)
    active:bpy.props.IntProperty()


class BBE_UL_ship_catalog(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        row=layout.row();row.label(text=item.name);row.label(text=item.item_id)


class BBE_OT_ship_insert(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_insert';bl_label='Add Inventory Item'
    amount:bpy.props.IntProperty(name='Quantity / charge',default=1,min=1,max=99999)
    roll:bpy.props.StringProperty(name='Procedural roll',default='00000')
    def invoke(self,context,event):
        st=context.window_manager.bbe_ship_catalog;st.search='';search_changed(st,context)
        return context.window_manager.invoke_props_dialog(self,width=620)
    def draw(self,context):
        from . import ship_inventory as catalog
        st=context.window_manager.bbe_ship_catalog;l=i18n.localized_layout(self.layout);l.prop(st,'search')
        l.template_list('BBE_UL_ship_catalog','',st,'results',st,'active',rows=9)
        if st.results:
            entry=catalog.BY_ID[st.results[st.active].item_id]
            if entry['type']!='Technology':
                l.prop(self,'amount',text='Total quantity')
                l.label(text=f"Uses {catalog.required_cells(entry,self.amount)} slot(s); {catalog.capacity_for(entry)} per slot")
            elif entry.get('chargeable'):l.prop(self,'amount',text='Charge')
            if entry.get('procedural'):l.prop(self,'roll')
        l.label(text='Items are filtered for this ship; type more to narrow large result sets.')
    def execute(self,context):
        from . import ship_inventory as catalog
        try:
            s=state();inv=current_inventory();pos=s['selected'];st=context.window_manager.bbe_ship_catalog
            if at(inv,pos):raise ValueError('Choose an empty cell first')
            if dict(X=pos[0],Y=pos[1]) not in inv.get('ValidSlotIndices',[]):raise ValueError('Unlock the cell first')
            if not st.results:raise ValueError('No matching item')
            entry=catalog.BY_ID[st.results[st.active].item_id]
            catalog.place_items(inv,entry,pos,self.amount,self.roll);store_inventory(inv)
        except Exception as exc:return self.fail(exc)
        finish_dialog();return {'FINISHED'}


class BBE_OT_ship_replace_file(Dialog, bpy.types.Operator):
    bl_idname = 'bbe.ship_replace_file'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Replace / Repair Ship'
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(default='*.nmsship;*.json;*.txt;*.nmsbase;*.nmsprefab', options={'HIDDEN'})
    mode: bpy.props.EnumProperty(translation_context="BBEExtendedInterface", name='Replacement', items=[
        ('FULL', 'Replace entire ship', 'Replace ship, inventories, appearance and build from a complete Corvette package'),
        ('OBJECTS', 'Replace build objects only', 'Keep the ship record, inventories and appearance; requires a correctly linked Corvette')])

    def invoke(self, context, event):
        s = state()
        self._session = s
        self._target = (s['context'], s['index'])
        s['busy'] = True
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        i18n.localized_layout(self.layout).prop(self, 'mode')
        i18n.localized_layout(self.layout).label(text='Full replacement requires a complete .nmsship package.')
        i18n.localized_layout(self.layout).label(text='Next: review destination and linked builds. No save writes yet.')

    def execute(self, context):
        try:
            s = state()
            if s is not getattr(self, '_session', None) or self._target != (s['context'], s['index']):
                raise ValueError('The selected save or ship changed; choose the replacement again.')
            payload = ship_repair.read_replacement(self.filepath, self.mode)
            records = ship_repair.linked_builds(s['root'], *self._target)
            if self.mode == 'OBJECTS':
                ship_repair.make_plan(s['root'], *self._target, payload, self.mode)
            s['replacement_review'] = dict(payload=payload, mode=self.mode,
                context=self._target[0], index=self._target[1], records=records,
                source=Path(self.filepath).name, fingerprint=ship_repair.fingerprint(s['root']))
            bpy.ops.bbe.ship_replace_review('INVOKE_DEFAULT')
            return {'FINISHED'}
        except Exception as exc:
            return self.fail(exc)


class BBE_OT_ship_replace_review(Dialog, bpy.types.Operator):
    bl_idname = 'bbe.ship_replace_review'
    bl_translation_context = "BBEExtendedInterface"
    bl_label = 'Review Ship Replacement'
    anchor: bpy.props.IntProperty(name='Keep destination metadata from build record', min=1)
    confirm_duplicates: bpy.props.BoolProperty(name='Replace ALL duplicate linked builds listed above', default=False)
    confirm_target: bpy.props.BoolProperty(name='I confirm this destination and the replacement shown above', default=False)

    def invoke(self, context, event):
        s = state()
        review = s.get('replacement_review')
        if review is None:
            return self.fail(ValueError('Choose a replacement file first.'))
        self._session = s
        self._review = review
        self.anchor = review['records'][0] + 1 if review['records'] else 1
        self.confirm_duplicates = self.confirm_target = False
        return context.window_manager.invoke_props_dialog(self, width=700, confirm_text='Stage Replacement')

    def draw(self, context):
        s = state(); r = self._review; l = i18n.localized_layout(self.layout)
        from .function_help import help_button
        help_button(l, 'REPLACE')
        ship = core.ships(s['root'], r['context'])[r['index']]
        l.label(text=f"Destination: {r['context']} / Slot {r['index'] + 1:02} / {core.get(ship, 'Name') or 'Unnamed / empty'}", icon='ERROR')
        l.label(text=f"Source: {r['source']}")
        full = r['mode'] == 'FULL'
        l.label(text='REPLACE ENTIRE SHIP' if full else 'REPLACE BUILD OBJECTS ONLY')
        if full:
            l.label(text=f"New Corvette: {core.get(r['payload']['ship'], 'Name')} / {len(r['payload']['objects'])} parts")
            l.label(text='Replaces ship record, cargo, technology, class, stats, hyperslots and appearance.')
            l.label(text='Appearance: package settings' if r['payload'].get('custom') is not None else 'Appearance: default Corvette settings (package has no appearance record)')
        else:
            l.label(text=f"New build: {len(r['payload']['objects'])} parts")
            l.label(text='Keeps ship, cargo, technology, class, stats, hyperslots and appearance.')
        from .corvette_actions import warning
        warning(l, r['payload']['objects'])
        bases = core.get(core.player(s['root'], r['context']), 'PersistentPlayerBases', [])
        box = l.box(); box.label(text='Build records replaced:')
        for number in r['records']:
            base = bases[number]
            box.label(text=f"Record {number + 1}: {core.get(base, 'Name') or 'Unnamed'} ({len(core.get(base, 'Objects', []))} parts)")
        if not r['records']:
            box.label(text='No linked build: create one for this slot.')
        if len(r['records']) > 1:
            box.prop(self, 'anchor')
            box.prop(self, 'confirm_duplicates')
        l.label(text='Other ship slots and the freighter are preserved.')
        l.label(text='This stages a draft. Save Changes creates verified backups before writing.')
        l.prop(self, 'confirm_target')

    def cancel(self, context):
        if SESSION is getattr(self, '_session', None):
            SESSION.pop('replacement_review', None)
        finish_dialog()

    def execute(self, context):
        try:
            s = state(); r = self._review
            if s is not self._session or s.get('replacement_review') is not r:
                raise ValueError('This replacement review expired.')
            if ship_repair.fingerprint(s['root']) != r['fingerprint']:
                raise ValueError('The draft changed; review the replacement again.')
            if not self.confirm_target:
                raise ValueError('Confirm the destination before staging replacement.')
            plan = ship_repair.make_plan(s['root'], r['context'], r['index'], r['payload'], r['mode'],
                anchor=self.anchor - 1 if r['records'] else None, replace_duplicates=self.confirm_duplicates)
            draft = ship_repair.apply_plan(s['root'], plan)
            plans = [*s.get('repairs', []), plan]
            ship_repair.validate_reviewed_draft(s['original'], draft, plans)
            s['root'] = draft; s['repairs'] = plans; s['dirty'] = True
            s.pop('replacement_review', None)
            refresh_status(s)
            s['selected'] = (0, 0); s['move_special'] = None
            s['error'] = f"Replacement staged for slot {r['index'] + 1}. Review, then Save Changes."
        except Exception as exc:
            return self.fail(exc)
        finish_dialog(); return {'FINISHED'}


class BBE_OT_ship_save(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_save';bl_label='Save Equipment/Ship Changes'
    def execute(self,context):
        try:
            from . import equipment_manager, equipment_ui
            s=state()
            if not equipment_manager.dirty():
                finish_dialog()
                return {'CANCELLED'}
            backups=equipment_manager.save(s)
        except Exception as exc:return self.fail(exc)
        message=f'Saved. {len(backups)} verified backups created.'
        try:
            s['source_scene'].nms_save_data.refresh_bases_list()
        except Exception as exc:
            message += f' Refresh the Save Manager list. {exc}'
        s['error'] = message
        if equipment_ui.SESSION is not None:
            equipment_ui.SESSION['error'] = message
        finish_dialog();return {'FINISHED'}


class BBE_OT_ship_link_status(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_link_status';bl_label='Corvette Link Status'
    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self,width=680,confirm_text='Close')
    def draw(self,context):
        s=state();l=i18n.localized_layout(self.layout)
        l.label(text='Inventory, technology, class, stats and hyperslot edits remain available.')
        l.label(text='Replace / Repair Ship reviews a specific replacement; other uncertain records stay unchanged.')
        l.label(text='Move Up/Down and Add Corvette are locked only in those contexts.')
        l.label(text='Duplicate Save / Clear Builds requires valid links in all contexts.')
        for ctx,issues in s.get('link_issues',{}).items():
            box=l.box();box.label(text='Expedition' if ctx=='Season' else 'Main',icon='ERROR' if issues else 'CHECKMARK')
            if not issues:box.label(text='All Corvette build links are recognized.')
            for issue in issues[:8]:
                for line in textwrap.wrap(issue,90):box.label(text=line)
            if len(issues)>8:box.label(text=f'{len(issues)-8} additional link warnings in this context.')
            for index, messages in s.get('slot_issues', {}).get(ctx, {}).items():
                if messages:
                    box.label(text=f"Slot {index+1:02}: {core.get(core.ships(s['root'],ctx)[index], 'Name') or 'Unnamed / empty'}", icon='ERROR')
                    for message in messages:
                        for line in textwrap.wrap(message,90):box.label(text=line)
    def execute(self,context):
        finish_dialog();return {'FINISHED'}


class BBE_PG_ship_keep(bpy.types.PropertyGroup):
    keep:bpy.props.BoolProperty(default=False)
    context_name:bpy.props.StringProperty()
    index:bpy.props.IntProperty()
    ship:bpy.props.BoolProperty()


class BBE_UL_ship_keep(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        context_label = 'Expedition' if item.context_name == 'Season' else 'Main'
        layout.prop(item, 'keep', text=f'{context_label} | {item.name}')


class BBE_OT_ship_duplicate(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_duplicate';bl_label='Duplicate Save'
    bl_description='Create a new save slot from this save, keeping selected ships and builds'
    entries: bpy.props.CollectionProperty(type=BBE_PG_ship_keep, options={'SKIP_SAVE', 'HIDDEN'})
    active: bpy.props.IntProperty(options={'SKIP_SAVE', 'HIDDEN'})
    save_name:bpy.props.StringProperty(name='New save name',default='Builder Save',maxlen=100)
    slot:bpy.props.IntProperty(name='Empty save slot',min=1,max=15,default=9)
    @classmethod
    def poll(cls,context):
        data=getattr(context.scene,'nms_save_data',None)
        return bool(data and data.get_current_slot_data())
    def invoke(self,context,event):
        try:
            slot=context.scene.nms_save_data.get_current_slot_data()
            links=list(dict.fromkeys(p for p in slot['saves'] if p and Path(p).exists()))
            if not links:raise ValueError('Select a save slot containing game save files')
            self._root,self._hashes,self._source=ship_files.read(links)
            contexts = core.contexts(self._root)
            if not contexts:
                raise ValueError('No supported player context found in this save')
            for ctx in contexts:
                core.validate_links(self._root, ctx)
            self._empty=ship_files.empty_slots(self._source.parent)
            if not self._empty:raise ValueError('No empty game save slots')
            self.slot=self._empty[0]
            self.entries.clear()
            self.active = 0
            for ctx in contexts:
                default_ship = core.default_keep(self._root, ctx)
                for i,ship in enumerate(core.ships(self._root,ctx)):
                    if not core.occupied(ship):continue
                    row = self.entries.add()
                    row.context_name = ctx
                    row.index = i
                    row.ship = True
                    row.keep = i == default_ship
                    label = 'Corvette' if core.corvette(ship) else 'Ship'
                    row.name = f"{label} {i+1}: {core.get(ship,'Name') or 'Unnamed'}"
                for i,base in enumerate(core.get(core.player(self._root,ctx),'PersistentPlayerBases',[])):
                    if core.kind(base)=='PlayerShipBase':continue
                    row = self.entries.add()
                    row.context_name = ctx
                    row.index = i
                    name = core.get(base, 'Name') or core.kind(base) or 'Unnamed build'
                    row.name = f"Base {i+1}: {name} ({len(core.get(base, 'Objects', []))} parts)"
            return context.window_manager.invoke_props_dialog(self,width=650,confirm_text='Create Copy')
        except Exception as exc:return self.fail(exc)
    def draw(self,context):
        l=i18n.localized_layout(self.layout)
        l.prop(self,'save_name');l.prop(self,'slot');l.label(text='Empty slots: '+', '.join(map(str,self._empty)))
        l.label(text='Check the bases and ships to keep. Each populated context needs one ship.')
        l.template_list('BBE_UL_ship_keep','',self.properties,'entries',self.properties,'active',rows=12)
        l.label(text='A retained Corvette also retains its linked build.')
        l.label(text='Uses the selected saved source, excluding unsaved Ship Management edits.')
        l.label(text='Creates a NEW save slot. The source save is kept intact.')
    def execute(self,context):
        try:
            if self.slot not in self._empty:raise ValueError('Choose one of the empty slots listed')
            ships={};bases={}
            for row in self.entries:
                if row.keep:(ships if row.ship else bases).setdefault(row.context_name,[]).append(row.index)
            root=core.clean_copy(self._root,self.save_name,ships,bases)
            ship_files.commit(root,ship_files.slot_paths(self._source.parent,self.slot),self._hashes,source=self._source,name=self.save_name,create=True)
            self.report({'INFO'},f'Created save slot {self.slot}: {self.save_name}. Refresh the account list to select it.')
        except Exception as exc:return self.fail(exc)
        return {'FINISHED'}


# Draw the whole background/grid in one GPU batch. Shader and batch creation
# for each individual slot made the former full-screen overlay sluggish.
def rect(x,y,w,h,colour):
    p=FRAME['pos'];c=FRAME['colour'];vertices=((x,y),(x+w,y),(x+w,y+h),(x,y),(x+w,y+h),(x,y+h))
    p.extend(vertices);c.extend([colour]*6)


# Four short arcs per card keep the grid and controls in the same GPU batch.
_CORNER_ARCS = tuple(
    tuple((math.cos(math.radians(start + step * 22.5)), math.sin(math.radians(start + step * 22.5)))
          for step in range(5))
    for start in (180, 270, 0, 90)
)


def rounded_rect(x, y, w, h, colour, radius=5):
    radius = min(radius, w / 2, h / 2)
    if radius <= 0:
        return
    corners = ((x + radius, y + radius), (x + w - radius, y + radius),
               (x + w - radius, y + h - radius), (x + radius, y + h - radius))
    edge = [(cx + dx * radius, cy + dy * radius)
            for (cx, cy), arc in zip(corners, _CORNER_ARCS) for dx, dy in arc]
    vertices = FRAME['pos']
    for i in range(1, len(edge) - 1):
        vertices.extend((edge[0], edge[i], edge[i + 1]))
    FRAME['colour'].extend([colour] * (3 * (len(edge) - 2)))


def icon_overlay(x,y,w,h,colour):
    p=FRAME['overlay_pos'];c=FRAME['overlay_colour']
    p.extend(((x,y),(x+w,y),(x+w,y+h),(x,y),(x+w,y+h),(x,y+h)))
    c.extend([colour]*6)


def text(x,y,value,size=13,colour=(.88,.91,.96,1),width=10000):
    FRAME['text'].append((x,y,str(value),size,colour,width))


def corvette_art(session, ship):
    """Read a ship's linked hull once, outside the per-cell drawing path."""
    if not core.corvette(ship):
        return {}
    context, index = session['context'], session['index']
    stamp = (id(session['root']), context, index)
    cached = session.get('corvette_art')
    if cached and cached[0] == stamp:
        return cached[1]
    from . import ship_inventory_art
    bases = core.get(core.player(session['root'], context), 'PersistentPlayerBases', [])
    matches = ship_repair.linked_builds(session['root'], context, index) if isinstance(bases, list) else []
    parts = core.get(bases[matches[0]], 'Objects', []) if len(matches) == 1 else []
    overrides = ship_inventory_art.corvette_overrides(parts) if isinstance(parts, list) else {}
    session['corvette_art'] = stamp, overrides
    return overrides


def icon_rect(item, x, y, size, corvette=None):
    from . import ship_inventory_art
    kind, identifier = item.get('Type', {}).get('InventoryType'), item.get('Id')
    key = ship_inventory_art.icon_key(kind, identifier, corvette)
    if key is not None:
        FRAME['icons'].append((key, kind, identifier, x, y, size))
    grade = ship_inventory_art.class_badge(kind, identifier)
    if grade is not None:
        badge_size = size * .66
        # The native 64px square has transparent margins around the tall shield.
        badge_key = ship_inventory_art.icon_key('Badge', grade)
        FRAME['icons'].append((badge_key, 'Badge', grade,
                               x-size*.10, y+size-badge_size+size*.03, badge_size))
    return grade


def empty_frame(scale=1.0, origin=(0, 0)):
    return dict(pos=[], colour=[], icons=[], overlay_pos=[], overlay_colour=[], text=[], scale=scale, origin=origin)


def flush_frame(extra_icons=()):
    scale = FRAME['scale']
    ox, oy = FRAME['origin']
    def transformed(coordinates):
        if scale == 1 and not (ox or oy):
            return coordinates
        return [(x*scale + ox, y*scale + oy) for x, y in coordinates]
    def draw_colours(positions, colours):
        if not FRAME[positions]:
            return
        shader = gpu.shader.from_builtin('SMOOTH_COLOR')
        shader.bind()
        batch_for_shader(shader, 'TRIS', {'pos':transformed(FRAME[positions]), 'color':FRAME[colours]}).draw(shader)
    draw_colours('pos', 'colour')
    if FRAME['icons']:
        from . import ship_icon_atlas
        atlas = ship_icon_atlas.for_grid(FRAME.get('atlas_session', SESSION),
                                        [*FRAME['icons'], *extra_icons] if extra_icons else FRAME['icons'])
        vertices, uv = [], []
        for key, _, _, x, y, size in FRAME['icons']:
            if key not in atlas['bounds']:
                continue
            u0, v0, u1, v1 = atlas['bounds'][key]
            right, top = x+size, y+size
            vertices.extend(((x,y),(right,y),(right,top),(x,y),(right,top),(x,top)))
            uv.extend(((u0,v0),(u1,v0),(u1,v1),(u0,v0),(u1,v1),(u0,v1)))
        if vertices:
            shader = gpu.shader.from_builtin('IMAGE')
            shader.bind()
            shader.uniform_sampler('image', atlas['texture'])
            batch_for_shader(shader, 'TRIS', {'pos':transformed(vertices), 'texCoord':uv}).draw(shader)
    draw_colours('overlay_pos', 'overlay_colour')
    for x,y,value,size,colour,width in FRAME['text']:
        blf.size(0,max(1, round(size * scale)))
        width *= scale
        if blf.dimensions(0,value)[0] > width:
            ellipsis = '…'
            lo,hi=0,len(value)
            while lo<hi:
                mid=(lo+hi+1)//2
                if blf.dimensions(0,value[:mid]+ellipsis)[0]<=width:lo=mid
                else:hi=mid-1
            value=value[:lo]+ellipsis if lo else ''
        blf.color(0,*colour);blf.position(0,x*scale+ox,y*scale+oy,0);blf.draw(0,value)


PANEL_WIDTH, PANEL_HEIGHT = 1100, 660


def panel_geometry(area, region, ui_scale, position):
    left, right = 0, region.width
    region_x = getattr(region, 'x', 0)
    # In overlap mode Blender includes the toolbar/sidebar in the WINDOW
    # region. Keep every panel control reachable when the sidebar is open.
    for other in getattr(area, 'regions', ()):
        if other.type not in ('TOOLS', 'UI') or other.width <= 1:
            continue
        if other.x + other.width/2 < region_x + region.width/2:
            left = max(left, other.x + other.width - region_x)
        else:
            right = min(right, other.x - region_x)
    usable = max(1, right - left)
    margin = min(24 * ui_scale, usable * .04, region.height * .04)
    scale = max(.001, min(ui_scale, .95*(usable-2*margin)/PANEL_WIDTH,
                          .95*(region.height-2*margin)/PANEL_HEIGHT))
    width, height = PANEL_WIDTH*scale, PANEL_HEIGHT*scale
    limits = (left+margin, margin, max(left+margin,right-margin-width),
              max(margin,region.height-margin-height))
    min_x,min_y,max_x,max_y = limits
    x,y = position if position is not None else ((max_x+min_x)/2, (max_y+min_y)/2)
    return (max(min_x,min(max_x,x)), max(min_y,min(max_y,y)), width, height), scale, limits


def panel_hitboxes(boxes, origin, scale):
    ox, oy = origin
    return [(ox + x*scale, oy + y*scale, w*scale, h*scale, action)
            for x,y,w,h,action in boxes]


def inside_box(x, y, box):
    return box[0] <= x <= box[0]+box[2] and box[1] <= y <= box[1]+box[3]


def draw_hyperslot_buttons(button, cell, valid, specials):
    charged = cell in specials
    button(537, 516, 136, 'Remove hyperslot' if charged else 'Add hyperslot',
           ('remove_special' if charged else 'add_special', None),
           height=29, enabled=charged or cell in valid)
    button(679, 516, 136, 'Move hyperslot', ('special', None), height=29, enabled=charged)


def panel_background(w, h):
    rounded_rect(0,0,w,h,surface.EDGE,11)
    rounded_rect(1,1,w-2,h-2,surface.INK,10)
    for x in (10,14):
        for y in (h-34,h-29,h-24):
            rounded_rect(x,y,2.3,2.3,surface.MUTED,1)


def draw_item_face(item, ix, iy, art_size, overrides, tint):
    from . import ship_inventory as catalog
    grade = icon_rect(item, ix, iy, art_size, overrides)
    icon_overlay(ix, iy, art_size, 14, (.008,.013,.025,.88))
    text(ix+2, iy+3, catalog.display_name(item, compact=True), 10, tint, width=art_size-4)
    amount = catalog.amount_label(item, catalog.info(item))
    if amount:
        width = min(art_size, 6+len(amount)*7)
        left = ix+art_size-width
        icon_overlay(left, iy+art_size-14, width, 14, (.008,.013,.025,.88))
        text(left+3, iy+art_size-11, amount, 10, tint, width=width-4)
    return grade


def draw_overlay(self):
    global FRAME
    s = SESSION
    if not s or bpy.context.region.type != 'WINDOW':
        return
    if hasattr(self,'_owner_space'):
        if bpy.context.window != MANAGER_WINDOW or bpy.context.space_data.as_pointer() != self._owner_space:
            return
        self._area, self._region = bpy.context.area, bpy.context.region
    elif bpy.context.area != self._area:
        return
    from . import equipment_manager
    if equipment_manager.active_tab() != 'SHIPS':
        from . import equipment_ui
        equipment_ui.draw(equipment_ui.ACTIVE_UI)
        return
    region = bpy.context.region
    self._buttons, self._cells, self._popup_buttons = [], [], []
    preview = getattr(self,'_ship_preview',None)
    if preview:
        preview.box = None
    bounds, scale, limits = panel_geometry(self._area, region,
        max(.75, bpy.context.preferences.system.ui_scale), getattr(self, '_panel_position', None))
    self._panel_bounds, self._panel_scale, self._panel_limits = bounds, scale, limits
    origin = bounds[:2]
    surface.use_theme(bpy.context)
    gpu.state.blend_set('ALPHA')
    try:
        FRAME = empty_frame(scale, origin)
        panel_background(PANEL_WIDTH, PANEL_HEIGHT)
        if s.get('roll_search') is not None:
            from . import ship_roll_finder
            ship_roll_finder.draw(sys.modules[__name__], self, PANEL_WIDTH, PANEL_HEIGHT)
            self._roll_buttons = panel_hitboxes(self._roll_buttons, origin, scale)
            self._roll_bar = panel_hitboxes([(*self._roll_bar, None)], origin, scale)[0][:4]
            flush_frame()
            return
        draw_inventory_window(self, s, PANEL_WIDTH, PANEL_HEIGHT, scale)
        for boxes in (self._buttons, self._cells, self._popup_buttons):
            boxes[:] = panel_hitboxes(boxes, origin, scale)
    finally:
        gpu.state.blend_set('NONE')


def draw_inventory_window(self, s, w, h, scale):
    global FRAME
    from . import equipment_manager
    pad = 16
    gap = 12
    top_edge = h - 68
    rail = min(236, max(182, w * .15))
    inspector = min(292, max(232, w * .175))
    center = pad + rail + gap
    right = w - pad - inspector
    center_w = right - gap - center
    ink, card = surface.INK, surface.SURFACE
    fg, muted = surface.TEXT, surface.MUTED
    accent = surface.ACCENT
    field = surface.paint.mix(card, fg, .065)
    warning = (1., .63, .35, 1.)
    ox, oy = FRAME['origin']
    mx, my = getattr(self, '_mouse', (-1, -1))
    mouse = ((mx-ox)/scale, (my-oy)/scale)

    def button(x, y, bw, title, action, active=False, enabled=True, *, height=29, plain=False,
               primary=False, danger=False):
        hovered = enabled and x <= mouse[0] <= x+bw and y <= mouse[1] <= y+height
        fill = field
        label = fg if enabled else surface.paint.mix(card, muted, .63)
        if primary and enabled:
            fill, _, label = surface.primary_button_colors(surface.PRIMARY, fg, hovered)
        elif active or hovered:
            fill = surface.HOVER
        elif not enabled:
            fill = surface.paint.mix(card, field, .45)
        if not plain or active or hovered:
            rounded_rect(x,y,bw,height,fill)
        if active:
            rounded_rect(x+2,y+5,3,height-10,accent,1.5)
        font = 11 if bw < 85 else 12
        text(x+8, y+(height-font)/2+1, title, font, warning if danger else label, bw-13)
        if enabled:
            self._buttons.append((x,y,bw,height,action))

    equipment_manager.draw_tabs(self, 'SHIPS')
    dirty = equipment_manager.dirty()
    editing = s.get('stat_edit')
    pending = manager_names.pending(s) or (editing and editing['text'] != str(core.get(editing['stat'], 'Value')))
    status = 'Editing name' if manager_names.pending(s) else 'Editing stat' if pending else 'Unsaved draft' if dirty else 'Saved snapshot'
    text(w-335,h-37,status,13,accent if dirty or pending else muted,110)
    button(w-218,h-48,126,'Save Changes',('save',None),enabled=dirty or pending,primary=True,height=34)
    button(w-84,h-48,68,'Close',('close',None),height=34)
    rect(pad,h-59,w-2*pad,1,surface.EDGE)
    bottom=38
    rounded_rect(pad,bottom,rail,top_edge-bottom,card,10)
    rounded_rect(center,bottom,center_w,top_edge-bottom,card,10)
    left=pad+10
    rail_w=rail-20
    text(left+3,top_edge-28,'Fleet',17,fg)
    contexts=core.contexts(s['root'])
    tab_w=(rail_w-(len(contexts)-1)*4)/len(contexts)
    for i,ctx in enumerate(contexts):
        button(left+i*(tab_w+4),top_edge-69,tab_w,'Main' if ctx=='Main' else 'Expedition',
               ('context',ctx),s['context']==ctx)
    if s['context'] in s.get('fleet_errors', {}):
        text(center+14,top_edge-31,'Ship slots unavailable',19,fg,center_w-28)
        text(center+14,top_edge-58,s['fleet_errors'][s['context']],13,muted,center_w-28)
        flush_frame()
        return
    owned=core.ships(s['root'],s['context'])
    ship=owned[s['index']]
    restricted=bool(s.get('link_issues',{}).get(s['context'])) or pending_repair(s)
    slot_issues=s.get('slot_issues',{}).get(s['context'],{})
    if any(s.get('link_issues',{}).values()) or any(slot_issues.values()):
        button(left+46,top_edge-35,rail_w-46,'Review ship links…',('links',None),danger=True,height=25)
    row_h=min(33,(top_edge-bottom-244)/max(1,len(owned)))
    for i,record in enumerate(owned):
        label=core.get(record,'Name') or ('Unnamed ship' if core.occupied(record) else 'Empty slot')
        issue=bool(slot_issues.get(i))
        button(left,top_edge-81-(i+1)*row_h,rail_w,
               f'{i+1:02}   {"! " if issue else ""}{label}',('ship',i),
               i==s['index'],height=row_h-2,plain=True,danger=issue)
    split=(rail_w-5)/2
    y=bottom+118
    rect(left,y+35,rail_w,1,surface.EDGE)
    button(left,y,split,'Move up',('move',-1),enabled=not restricted)
    button(left+split+5,y,split,'Move down',('move',1),enabled=not restricted)
    button(left,y-35,rail_w,'Add minimal Corvette',('add',None),enabled=not restricted)
    cls=core.get(core.get(core.get(ship,'Inventory',{}),'Class',{}),'InventoryClass','—')
    button(left,y-70,rail_w,'Ship class  ·  '+cls,('class',None))
    button(left,y-105,split,'Repair…',('repair',None))
    button(left+split+5,y-105,split,'Replace…',('replace',None))

    cx=center+14
    inner=center_w-28
    title=core.get(ship,'Name') or ('Unnamed ship' if core.occupied(ship) else 'Empty ship slot')
    if s.get('error'):
        text(pad+2,15,s['error'],12,warning,w-2*pad)
    if not core.occupied(ship):
        text(cx,top_edge-31,title,19,fg,inner)
        preview = getattr(self,'_ship_preview',None)
        if preview:
            preview.select(s,ship)
        text(cx,top_edge-76,'Select an owned ship.' if restricted else 'Add a minimal Corvette to use this slot.',14,muted,inner)
        flush_frame()
        return
    from . import ship_preview
    if getattr(self,'_ship_preview',None) is None:
        self._ship_preview = ship_preview.Preview(self._area)
    preview = self._ship_preview
    preview.select(s,ship)
    if preview.expanded and preview.model:
        rounded_rect(center,bottom,w-pad-center,top_edge-bottom,card,10)
        text(cx,top_edge-29,title,17,fg,w-center-300)
        button(w-255,top_edge-39,103,'Reset view',('reset_preview',None))
        button(w-146,top_edge-39,116,'Back to inventory',('ship_preview',False))
        text(cx,bottom+16,'Left-drag to pan   ·   Right-drag to orbit   ·   Scroll to zoom',12,muted,w-center-40)
        flush_frame()
        preview.draw((cx,bottom+43,w-pad-cx-12,top_edge-bottom-95),FRAME)
        return
    manager_names.draw(self,s,cx,top_edge-40,inner,title)
    for i,(container,label) in enumerate((('Inventory_TechOnly','Technology'),('Inventory','Cargo'))):
        button(cx+i*112,top_edge-76,108,label,('container',container),s['container']==container)
    page=s.get('cargo_page',0) if s['container']=='Inventory' else 0
    if s['container']=='Inventory':
        button(cx+inner-117,top_edge-76,117,'Rows 1–6   ▾' if page==0 else 'Rows 7–12   ▾',('page',None))
    panel_x=right+14
    panel_w=inspector-28
    preview_height = 113 if preview.model or preview.job else 57
    rounded_rect(right,top_edge-preview_height,inspector,preview_height,card,10)
    text(panel_x,top_edge-22,'Ship preview',14,fg,panel_w-62)
    if preview.model:
        button(right+inspector-71,top_edge-26,61,'Enlarge',('ship_preview',True),height=20)
    preview_rect = (panel_x,top_edge-preview_height+16,panel_w,preview_height-45)
    text(panel_x,top_edge-preview_height+5 if preview.model else top_edge-44,preview.message,10,muted,panel_w)
    stats_top = top_edge-preview_height-6
    stats_height = 47+max(1,len(ship_stats(ship)))*29
    rounded_rect(right,stats_top-stats_height,inspector,stats_height,card,10)
    text(panel_x,stats_top-18,'Ship stats',15,fg)
    text(panel_x,stats_top-34,'Base values before bonuses',10,muted,panel_w)
    if ship_stats(ship):
        draw_stat_fields(self,ship,panel_x,stats_top-40,panel_w)
    else:
        text(panel_x,stats_top-57,'This ship has no saved base stats.',12,muted,panel_w)
    messages=slot_issues.get(s['index'],[])
    content_top=top_edge-89
    if messages:
        text(cx,content_top-13,'! '+messages[0],12,warning,inner)
        content_top-=24
    try:
        inv=current_inventory()
        core.validate_inventory(inv)
    except (ValueError,TypeError,KeyError,AttributeError):
        text(cx,content_top-28,'Inventory unavailable. Use Repair to review this build.',13,warning,inner)
        flush_frame()
        return
    valid={(v['X'],v['Y']) for v in inv.get('ValidSlotIndices',[])}
    specials={(v['Index']['X'],v['Index']['Y']) for v in inv.get('SpecialSlots',[]) if v['Type']['InventorySpecialSlotType']=='TechBonus'}
    if s['container']=='Inventory_TechOnly':
        draw_hyperslot_buttons(button, s['selected'], valid, specials)
    tools=(('Add item','insert'),('Edit / Roll' if s['container']=='Inventory_TechOnly' else 'Edit quantity','edit'),
           ('Remove','remove'),('Unlock all','unlock'))
    button_w=min(117,(inner-5*(len(tools)-1))/len(tools))
    for i,(label,action) in enumerate(tools):
        button(cx+i*(button_w+5),content_top-31,button_w,label,(action,None))
    from . import ship_inventory as catalog
    overrides = corvette_art(s, ship) if s['container'] == 'Inventory_TechOnly' else None
    linked=catalog.links(inv)
    grid_top=content_top-45
    cw=ch=min(inner/10,(grid_top-bottom-41)/6)
    x0=cx+(inner-10*cw)/2
    top=grid_top
    rows=6
    cells={(v['Index']['X'],v['Index']['Y']):v for v in inv.get('Slots',[])}
    drag = getattr(self, '_drag', None)
    source = drag[0] if drag else None
    self._cells=[]
    for y in range(rows):
        for x in range(10):
            px=x0+x*cw;py=top-(y+1)*ch;pos=(x,y+6*page);item=cells.get(pos)
            border=(*linked[pos]['colour'],1) if pos in linked else surface.EDGE
            bg = field if pos in valid else ink
            selected_slot = pos == s['selected']
            size = cw-4
            if drag and pos != source and pos in valid and pos == self._hover:
                rounded_rect(px-2,py-2,size+4,size+4,accent,7)
            elif selected_slot:
                rounded_rect(px-1,py-1,size+2,size+2,fg,7)
            if pos in specials:
                rounded_rect(px+1,py+1,size-2,size-2,(.89,.38,1,1),6)
            inset = 4 if pos in specials else 1
            if pos in linked or pos not in specials:
                rounded_rect(px+inset,py+inset,size-2*inset,size-2*inset,border,5)
                inset += 2 if pos in linked else 1
            rounded_rect(px+inset,py+inset,size-2*inset,size-2*inset,bg,3)
            grade = None
            if item and pos != source:
                inset = 7 if pos in specials and pos in linked else 4
                ix, iy = px+inset, py+inset
                art_size = size-2*inset
                tint = (.94,.72,1,1) if pos in specials else (.94,.95,.98,1)
                grade = draw_item_face(item, ix, iy, art_size, overrides, tint)
            elif pos not in valid:text(px+7,py+ch/2-3,'Locked',10,muted,width=cw-12)
            if pos in specials:
                sc_x,sc_y = (ix+art_size-20, iy+14) if grade else (px+4,py+ch-20)
                icon_overlay(sc_x,sc_y,20,14,(.10,.035,.17,.94))
                text(sc_x+2,sc_y+4,'SC',10,(.94,.72,1,1))
            self._cells.append((px,py,cw-3,ch-3,pos))
    if s['container']=='Inventory_TechOnly' and len(specials)>4:
        text(cx,bottom+14,f'{len(specials)} supercharged slots. More than four may cause instability.',12,warning,inner)
    else:
        text(cx,bottom+14,'SC  Supercharged    ·    Matching borders show adjacent technology' if s['container']=='Inventory_TechOnly'
             else 'Drag to move or swap items. Scroll to change cargo rows.',11,muted,inner)
    selected=at(inv,s['selected'])
    has_technology=selected and selected.get('Type',{}).get('InventoryType')=='Technology'
    info_top=stats_top-stats_height-6
    info_height=112 if has_technology else 86
    rounded_rect(right,info_top-info_height,inspector,info_height,card,10)
    text(panel_x,info_top-27,'Selected slot',15,fg)
    if selected:
        text(panel_x,info_top-55,catalog.display_name(selected),14,fg,panel_w)
        text(panel_x,info_top-77,selected['Id'],11,muted,panel_w)
        if has_technology:
            button(panel_x,info_top-105,panel_w,'View bonuses…',('technology_details',None),height=24)
    else:
        text(panel_x,info_top-56,'Empty' if s['selected'] in valid else 'Locked',13,muted,panel_w)
    if s['container']=='Inventory_TechOnly':
        clip_top=info_top-info_height-6
        clipboard=s.get('technology_clipboard')
        clip_h=120 if clipboard else 76
        rounded_rect(right,clip_top-clip_h,inspector,clip_h,card,10)
        text(panel_x,clip_top-26,'Technology loadout',15,fg)
        button(panel_x,clip_top-69,panel_w,'Copy all technology',('copy_technology',None))
        if clipboard:
            button(panel_x,clip_top-103,panel_w,'Paste all technology',('paste_technology',None))
            text(panel_x,clip_top-116,'Copied from '+clipboard['name'],10,muted,panel_w)
    if not s.get('error') and restricted:
        text(pad+2,15,'Fleet order and creation are locked while ship links need review or a repair is staged.',12,warning,w-2*pad)
    # Finish all grid labels before painting the popup. GPU geometry and text
    # are batched separately, so sharing a batch put item titles over the menu.
    if source in cells:
        grid = FRAME
        FRAME = empty_frame(scale, (ox, oy))
        _, grab_x, grab_y = drag
        size = cw-4
        x = mouse[0] - grab_x*(cw-3)
        y = mouse[1] - grab_y*(ch-3)
        rounded_rect(x+3,y-4,size,size,(0,0,0,.45),6)
        rounded_rect(x,y,size,size,fg,6)
        rounded_rect(x+2,y+2,size-4,size-4,ink,4)
        draw_item_face(cells[source], x+4, y+4, size-8, overrides, fg)
        held = FRAME
        FRAME = grid
        flush_frame(extra_icons=held['icons'])
        FRAME = held
        flush_frame()
        return
    flush_frame()
    preview.draw(preview_rect,FRAME)
    FRAME=empty_frame(scale,(ox,oy))
    if s.get('context_menu') is not None:
        choices=[]
        if has_technology:choices.append(('View bonuses','technology_details'))
        if selected:choices.extend((('Edit / Roll' if has_technology else 'Edit quantity','edit'),('Remove item','remove')))
        elif s['selected'] in valid:choices.append(('Add item','insert'))
        if s['container']=='Inventory_TechOnly':
            if s['selected'] in specials:
                choices.extend((('Move hyperslot','special'),('Remove hyperslot','remove_special')))
            elif s['selected'] in valid:
                choices.append(('Add hyperslot','add_special'))
        if choices:
            mx,my=s['context_menu'];mx,my=(mx-ox)/scale,(my-oy)/scale
            mw=200;mh=6+len(choices)*29
            left=max(0,min(mx,w-mw-2));bottom=max(0,min(my-mh,h-mh-2))
            rounded_rect(left,bottom,mw,mh,surface.EDGE,7)
            rounded_rect(left+1,bottom+1,mw-2,mh-2,card,6)
            for i,(label,op) in enumerate(choices):
                py=bottom+mh-3-(i+1)*29
                if left <= mouse[0] <= left+mw and py <= mouse[1] <= py+27:
                    rounded_rect(left+3,py,mw-6,27,surface.HOVER)
                text(left+10,py+8,label,12,fg,width=mw-18)
                self._popup_buttons.append((left+3,py,mw-6,27,(op,None)))
    flush_frame()
    # Draw a separate pass so underlying grid text cannot bleed through the card.
    hover=cells.get(getattr(self,'_hover',None))
    if hover and hover.get('Type',{}).get('InventoryType')=='Technology' and not s.get('busy') and not s.get('context_menu') and not self._drag and not s.get('move_special'):
        draw_technology_hover(hover, self._hover in specials, mouse, w, h, scale, (ox, oy),
                              hint='Double-click for details. Edit / Roll previews changes.')


def draw_technology_hover(item, supercharged, mouse, w, h, scale, origin, hint=None):
    global FRAME
    from . import ship_technology_stats
    detail=ship_technology_stats.details(item)
    lines=[(detail['title'],15), (detail['id'],11)]
    lines.extend((name+':  '+value,13) for name,value in detail['rows'])
    lines.extend((line,11) for note in detail['notes'] for line in textwrap.wrap(note,55))
    if supercharged:lines.append(('Supercharged slot: extra slot effects not included.',11))
    if hint:
        lines.append((hint,11))
    tw=min(420,w-16);th=24+len(lines)*23
    mx,my=mouse
    tx=mx+18 if mx+18+tw<w else mx-tw-18
    tx=max(8,min(tx,w-tw-8));ty=max(8,min(my-th-12,h-th-8))
    FRAME=empty_frame(scale,origin)
    rounded_rect(tx-1,ty-1,tw+2,th+2,surface.EDGE,7);rounded_rect(tx,ty,tw,th,surface.INK,6)
    for i,(line,size) in enumerate(lines):text(tx+12,ty+th-25-i*23,line,size,surface.TEXT,width=tw-24)
    flush_frame()



class BBE_OT_ship_move_hyperslot(bpy.types.Operator):
    bl_idname='bbe.ship_move_hyperslot';bl_label='Move Hyperslot'
    bl_description='Move this existing supercharged slot: click an unlocked destination. No extra slots are created'
    def execute(self,context):
        s=state();s['move_special']=s['selected'];s['error']='Click an unlocked destination for this hyperslot. Escape cancels the move.'
        redraw();return {'FINISHED'}


class BBE_OT_ship_management_window(bpy.types.Operator):
    bl_idname='bbe.ship_management_window';bl_label='Equipment/Ship Manager'
    bl_description='Manage ships, exosuit inventory and multi-tools'
    def invoke(self,context,event):
        global SESSION,HANDLER,ACTIVE_UI
        if context.area.type!='VIEW_3D':report_error(self, {'ERROR'},'Open Equipment/Ship Manager in the 3D View');return {'CANCELLED'}
        try:
            if SESSION is None:raise ValueError('Open Equipment/Ship Manager from a save slot')
            self._area=context.area;self._owner_space=context.space_data.as_pointer()
            self._panel_drag=None;self._panel_position=None
            self._region=next(r for r in context.area.regions if r.type=='WINDOW');self._buttons=[];self._cells=[];self._popup_buttons=[];self._drag=None;self._hover=None;self._mouse=(0,0);self._last_click=None
            HANDLER=bpy.types.SpaceView3D.draw_handler_add(draw_overlay,(self,),'WINDOW','POST_PIXEL')
            ACTIVE_UI=self
            context.window_manager.modal_handler_add(self);context.area.tag_redraw();return {'RUNNING_MODAL'}
        except Exception as exc:report_error(self, {'ERROR'},str(exc));return {'CANCELLED'}
    def close(self):
        if ACTIVE_UI is self:
            close_manager_view()
        return {'FINISHED'}

    def modal(self,context,event):
        s=SESSION
        if ACTIVE_UI is not self or not s:return {'FINISHED'}
        if s['busy']:return {'PASS_THROUGH'}
        if hasattr(self, '_owner_space') and (not context.area or context.area.type != 'VIEW_3D'
                or context.window != MANAGER_WINDOW or context.space_data.as_pointer() != self._owner_space):
            return {'PASS_THROUGH'}
        from . import equipment_manager
        if equipment_manager.active_tab() != 'SHIPS':
            from . import equipment_ui
            return equipment_ui.handle_event(equipment_ui.ACTIVE_UI, context, event)
        mx,my=event.mouse_x-self._region.x,event.mouse_y-self._region.y
        self._mouse=(mx,my)
        if manager_names.handle(s,rename_ship,context,event,mx,my):
            if event.value == 'PRESS':
                self._area.tag_redraw()
            return {'RUNNING_MODAL'}
        panel = getattr(self,'_panel_bounds',None)
        grab = getattr(self,'_panel_drag',None)
        preview = getattr(self,'_ship_preview',None)
        if (preview and preview.box and grab is None and not self._drag and not s.get('stat_edit')
                and s.get('context_menu') is None and not s.get('roll_search')
                and preview.camera.input(event,mx,my,preview.box)):
            self._area.tag_redraw()
            return {'RUNNING_MODAL'}
        if grab is not None:
            if event.type == 'MOUSEMOVE':
                min_x,min_y,max_x,max_y = self._panel_limits
                self._panel_position = (max(min_x,min(max_x,mx-grab[0])),
                                        max(min_y,min(max_y,my-grab[1])))
            elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                self._panel_drag = None
            elif event.type == 'ESC' and event.value == 'PRESS':
                self._panel_position = grab[2]
                self._panel_drag = None
            self._area.tag_redraw()
            return {'RUNNING_MODAL'}
        # A drag begun on an item or scrollbar keeps the release, even if it
        # ends outside the panel. Orbit, zoom and clicks elsewhere are Blender's.
        search = s.get('roll_search')
        outside = panel is not None and not inside_box(mx,my,panel)
        pointer = ('MOUSE' in event.type or event.type.startswith(('TRACKPAD','NDOF')))
        if outside and pointer and not self._drag and not (search and search.dragging):
            if self._hover is not None:
                self._hover = None
                self._area.tag_redraw()
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                s['context_menu'] = None
                if s.get('stat_edit') and not commit_stat(s):
                    self._area.tag_redraw()
                    return {'RUNNING_MODAL'}
                self._area.tag_redraw()
            return {'PASS_THROUGH'}
        if s.get('stat_edit') and stat_edit_event(s, context, event, self._region):
            if event.value == 'PRESS':
                self._area.tag_redraw()
            return {'RUNNING_MODAL'}
        if panel and event.type == 'LEFTMOUSE' and event.value == 'PRESS' and not outside:
            header_height = 39 if search else 59
            buttons = self._roll_buttons if search else self._buttons
            if my >= panel[1]+panel[3]-header_height*self._panel_scale and not any(
                    inside_box(mx,my,box) for box in buttons):
                self._panel_drag=(mx-panel[0], my-panel[1], getattr(self,'_panel_position',None))
                self._hover=None
                s['context_menu']=None
                self._area.tag_redraw()
                return {'RUNNING_MODAL'}
        if search is not None:
            from . import ship_roll_finder
            return ship_roll_finder.modal(sys.modules[__name__],self,event)
        if self._drag and event.type in ('ESC','RIGHTMOUSE','WINDOW_DEACTIVATE') and (
                event.value == 'PRESS' or event.type == 'WINDOW_DEACTIVATE'):
            self._drag = None
            self._last_click = None
            self._area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type=='ESC' and event.value=='PRESS':
            if preview and preview.expanded:
                preview.expanded=False;redraw();return {'RUNNING_MODAL'}
            if s.get('context_menu') is not None:
                s['context_menu']=None;redraw();return {'RUNNING_MODAL'}
            if s.get('move_special') is not None:
                s['move_special']=None;s['error']='Hyperslot move cancelled.';redraw();return {'RUNNING_MODAL'}
            bpy.ops.bbe.ship_discard('INVOKE_DEFAULT');return {'RUNNING_MODAL'}
        if event.type in ('WHEELUPMOUSE','WHEELDOWNMOUSE') and s['container']=='Inventory':
            s['cargo_page']=0 if event.type=='WHEELUPMOUSE' else 1;redraw();return {'RUNNING_MODAL'}
        if event.type not in ('LEFTMOUSE','RIGHTMOUSE','MOUSEMOVE'):
            return {'PASS_THROUGH'} if outside else {'RUNNING_MODAL'}
        hit=lambda box:inside_box(mx,my,box)
        cell_box=next((b for b in self._cells if hit(b)),None)
        cell=cell_box[4] if cell_box else None
        self._hover=cell;self._mouse=(mx,my)
        try:
            if event.type=='LEFTMOUSE' and event.value=='DOUBLE_CLICK' and cell is not None:
                item=at(current_inventory(),cell)
                if item and item.get('Type',{}).get('InventoryType')=='Technology':
                    s['selected']=cell;self._drag=None;s['context_menu']=None;self._last_click=None
                    bpy.ops.bbe.ship_technology_details('INVOKE_DEFAULT');return {'RUNNING_MODAL'}
            if event.type=='RIGHTMOUSE' and event.value=='PRESS':
                s['context_menu']=(mx,my) if cell is not None else None
                if cell is not None:s['selected']=cell
                self._area.tag_redraw();return {'RUNNING_MODAL'}
            menu_action=None
            if event.type=='LEFTMOUSE' and event.value=='PRESS' and s.get('context_menu') is not None:
                menu_action=next((b[4] for b in self._popup_buttons if hit(b)),None)
                s['context_menu']=None
                if menu_action is None:
                    self._area.tag_redraw();return {'RUNNING_MODAL'}
                cell=None
            if event.type=='LEFTMOUSE' and event.value=='RELEASE' and self._drag:
                start=self._drag[0];self._drag=None
                if cell is not None and cell!=start:
                    self._last_click=None
                    inv=current_inventory()
                    core.move_item(inv,start,cell)
                    store_inventory(inv);s['selected']=cell;s['discard']=False
                elif cell==start:
                    # Modal handlers do not consistently receive DOUBLE_CLICK.
                    # Recognize two stationary releases without changing drag/swap.
                    now=time.monotonic();previous=self._last_click;self._last_click=(cell,now,mx,my)
                    if previous and previous[0]==cell and now-previous[1]<.4 and abs(mx-previous[2])+abs(my-previous[3])<8:
                        item=at(current_inventory(),cell)
                        if item and item.get('Type',{}).get('InventoryType')=='Technology':
                            self._last_click=None
                            bpy.ops.bbe.ship_technology_details('INVOKE_DEFAULT');return {'RUNNING_MODAL'}
            elif event.value=='PRESS' and event.type in ('LEFTMOUSE','RIGHTMOUSE'):
                action=menu_action or next((b[4] for b in self._buttons if hit(b)),None)
                if cell is not None:
                    s['selected']=cell
                    if s.get('move_special') is not None:
                        inv=current_inventory();core.move_supercharge(inv,s['move_special'],cell);store_inventory(inv);s['move_special']=None;s['error']='Hyperslot moved; total count unchanged.'
                    elif at(current_inventory(), cell):
                        x, y, width, height, _ = cell_box
                        self._drag = (cell, (mx-x)/width, (my-y)/height)
                if action:
                    self._last_click=None
                    op,arg=action;s['error']='';s['discard']=False
                    if op in ('context','ship','container','move','copy_technology','paste_technology'):s['move_special']=None;self._drag=None;self._hover=None
                    if op=='manager_tab':
                        equipment_manager.switch_tab(arg, context)
                    elif op=='rename':
                        ship = core.ships(s['root'],s['context'])[s['index']]
                        manager_names.start(s,core.get(ship,'Name',''))
                    elif op=='ship_preview':
                        preview.expanded=arg
                    elif op=='reset_preview':
                        from .equipment_orbit import Camera
                        preview.camera=Camera()
                        preview.stamp=None
                    elif op=='context':s['context']=arg;s['index']=0;self._cells=[]
                    elif op=='ship':s['index']=arg;self._cells=[]
                    elif op=='container':s['container']=arg;self._cells=[]
                    elif op=='page':s['cargo_page']=1-s.get('cargo_page',0);self._cells=[]
                    elif op=='move':
                        i=s['index'];j=i+arg
                        if 0<=j<12:
                            order=list(range(12));order[i],order[j]=order[j],order[i]
                            draft=copy.deepcopy(s['root']);core.reorder(draft,s['context'],order);s['root']=draft;s['dirty']=True;s['index']=j
                    elif op=='unlock':inv=current_inventory();core.unlock(inv,s['container']=='Inventory_TechOnly');store_inventory(inv)
                    elif op in ('add_special','remove_special'):
                        inv=current_inventory()
                        if op=='add_special':
                            core.add_supercharge(inv,s['selected'])
                        else:
                            core.remove_supercharge(inv,s['selected'])
                        store_inventory(inv)
                        s['move_special']=None
                    elif op=='special':
                        if s['container']!='Inventory_TechOnly':raise ValueError('Hyperslots belong in Technology')
                        inv=current_inventory()
                        if not any(v['Index']==dict(X=s['selected'][0],Y=s['selected'][1]) and v['Type']['InventorySpecialSlotType']=='TechBonus' for v in inv.get('SpecialSlots',[])):raise ValueError('Select an existing hyperslot first')
                        bpy.ops.bbe.ship_move_hyperslot()
                    elif op=='stat_field':
                        focus_stat(s, arg)
                        s['move_special']=None;self._drag=None;self._hover=None
                    elif op=='close':bpy.ops.bbe.ship_discard('INVOKE_DEFAULT')
                    else:
                        s['busy']=True
                        if op=='class':bpy.ops.bbe.ship_class('INVOKE_DEFAULT')
                        elif op=='links':bpy.ops.bbe.ship_link_status('INVOKE_DEFAULT')
                        elif op=='replace':bpy.ops.bbe.ship_replace_file('INVOKE_DEFAULT')
                        elif op=='repair':bpy.ops.bbe.corvette_repair_keep('INVOKE_DEFAULT', in_manager=True)
                        elif op=='technology_details':bpy.ops.bbe.ship_technology_details('INVOKE_DEFAULT')
                        elif op=='add':bpy.ops.bbe.ship_add('INVOKE_DEFAULT')
                        elif op=='save':bpy.ops.bbe.ship_save()
                        elif op=='insert':bpy.ops.bbe.ship_insert('INVOKE_DEFAULT')
                        elif op=='copy_technology':bpy.ops.bbe.ship_copy_technology()
                        elif op=='paste_technology':bpy.ops.bbe.ship_paste_technology('INVOKE_DEFAULT')
                        elif op in ('edit','remove'):bpy.ops.bbe.ship_item('INVOKE_DEFAULT',action='REMOVE' if op=='remove' else 'EDIT')
        except Exception as exc:s['error']=str(exc);s['busy']=False
        self._area.tag_redraw();return {'RUNNING_MODAL'}
    def cancel(self,context):
        if ACTIVE_UI is self:
            close_manager_view()


class BBE_OT_ship_discard(Dialog,bpy.types.Operator):
    bl_idname='bbe.ship_discard';bl_label='Close Equipment/Ship Manager'
    def invoke(self,context,event):
        from . import equipment_manager
        if SESSION is None:return {'CANCELLED'}
        if not equipment_manager.dirty():return self.execute(context)
        SESSION['busy']=True
        return context.window_manager.invoke_props_dialog(self,width=450,confirm_text='Discard Draft')
    def draw(self,context):
        i18n.localized_layout(self.layout).label(text='Discard unsaved changes across all equipment tabs?',icon='QUESTION')
        i18n.localized_layout(self.layout).label(text='Nothing has been written to the game save.')
    def execute(self,context):
        close_manager_view()
        return {'FINISHED'}


def release_manager_draft():
    global ACTIVE_UI,HANDLER,SESSION,FRAME,SOURCE_WINDOW
    from . import equipment_manager
    if HANDLER is not None:
        bpy.types.SpaceView3D.draw_handler_remove(HANDLER, 'WINDOW')
    if ACTIVE_UI is not None and getattr(ACTIVE_UI, '_ship_preview', None):
        ACTIVE_UI._ship_preview.close()
    if SESSION is not None:
        from . import ship_inventory_art
        SESSION.pop('inventory_icon_atlas', None)
        ship_inventory_art.clear_cache()
    ACTIVE_UI = HANDLER = SESSION = FRAME = SOURCE_WINDOW = None
    equipment_manager.release()


def close_manager_view():
    global MANAGER_WINDOW
    was_open = MANAGER_WINDOW is not None
    release_manager_draft()
    MANAGER_WINDOW = None
    if was_open:
        redraw()


def open_manager_window(wm):
    global MANAGER_WINDOW
    window = SOURCE_WINDOW or bpy.context.window
    area = bpy.context.area
    if not area or area.type != 'VIEW_3D' or area not in list(window.screen.areas):
        area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    if area is None:
        raise ValueError('Open Equipment/Ship Manager from a 3D viewport')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    MANAGER_WINDOW = window
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            result = bpy.ops.bbe.ship_management_window('INVOKE_DEFAULT')
        if result != {'RUNNING_MODAL'}:
            raise ValueError('Unable to open Equipment/Ship Manager in this viewport')
    except Exception:
        close_manager_view()
        raise


def create_session(base, context):
    data = context.scene.nms_save_data
    selected = data.get_current_base_identifiers()
    root = base['root']
    contexts = core.contexts(root)
    if not contexts:
        raise ValueError('This save has no player inventory.')
    ctx = getattr(selected, 'save_context', None)
    if ctx not in contexts:
        ctx = base.get('context') if base.get('context') in contexts else contexts[0]
    session = dict(base, context=ctx, index=0, container='Inventory_TechOnly', selected=(0,0),
                   dirty=False, busy=False, error='', repairs=[], source_scene=context.scene)
    refresh_status(session)
    if ctx in session['fleet_errors']:
        return session
    ships = core.ships(root, ctx)
    index = getattr(selected, 'user_data', None) if data.nms_base_type == BaseType.CORVETTE else None
    if type(index) is not int or not 0 <= index < len(ships) or not core.occupied(ships[index]):
        index = core.get(core.player(root, ctx), 'PrimaryShip', 0)
    if type(index) is not int or not 0 <= index < len(ships) or not core.occupied(ships[index]):
        index = next((i for i, ship in enumerate(ships) if core.occupied(ship)), 0)
    session['index'] = index
    return session


class BBE_OT_ship_management(bpy.types.Operator):
    bl_idname='bbe.ship_management';bl_label='Equipment/Ship Manager'
    bl_description='Open the selected save’s ships, exosuit and multi-tools'
    @classmethod
    def poll(cls,context):
        data=getattr(context.scene,'nms_save_data',None)
        return bool(data and data.get_current_slot_data())
    def invoke(self,context,event):
        from . import equipment_manager
        try:
            equipment_manager.open_manager(context, 'SHIPS')
            return {'FINISHED'}
        except Exception as exc:
            report_error(self, {'ERROR'},str(exc));return {'CANCELLED'}


CLASSES=(BBE_PG_ship_catalog_item,BBE_PG_ship_catalog,BBE_UL_ship_catalog,BBE_PG_ship_keep,BBE_UL_ship_keep,BBE_OT_ship_class,BBE_OT_ship_stats,BBE_OT_ship_add,BBE_OT_ship_item,BBE_OT_ship_insert,BBE_OT_ship_replace_file,BBE_OT_ship_replace_review,BBE_OT_ship_save,BBE_OT_ship_link_status,BBE_OT_ship_duplicate,BBE_OT_ship_move_hyperslot,BBE_OT_ship_discard,BBE_OT_ship_management_window,BBE_OT_ship_management)
CLASSES+=(BBE_OT_ship_copy_technology,BBE_OT_ship_paste_technology,BBE_OT_ship_technology_details)

def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.WindowManager.bbe_ship_catalog=bpy.props.PointerProperty(type=BBE_PG_ship_catalog)
    bpy.app.handlers.load_pre.append(release_before_load)
    bpy.app.handlers.load_post.append(repair_after_load)
    bpy.app.timers.register(repair_orphaned_preview_windows, first_interval=.1)

def unregister():
    close_manager_view()
    if release_before_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(release_before_load)
    if repair_after_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(repair_after_load)
    if bpy.app.timers.is_registered(repair_orphaned_preview_windows):
        bpy.app.timers.unregister(repair_orphaned_preview_windows)
    del bpy.types.WindowManager.bbe_ship_catalog
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
