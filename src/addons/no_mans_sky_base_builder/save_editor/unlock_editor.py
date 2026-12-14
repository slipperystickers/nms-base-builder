"""The viewport review for account rewards and per-save progression."""
from functools import partial
from pathlib import Path

import blf
import bpy

from .. import curve_widgets as paint, menu_surface as ui
from ..build_editors import PagedEditor, action, section
from . import buildable_unlocks_ui as model


class ProgressionEditor(PagedEditor):
    preferred_width = 570
    menu = 'PROGRESSION_REWARDS'
    header_icon = 'package-open'

    def __init__(self, owner):
        super().__init__(owner)
        self.offsets = {'items': 0}
        self.follow = {}
        self.lists = {}
        self.show_filters = False
        self.status = 'All states'
        self.indices = []

    @property
    def state(self):
        return model._state(bpy.context)

    def handle_event(self, context, event):
        if event.type == 'WINDOW_DEACTIVATE' and not self.closed:
            # Closing the game can require switching windows during review.
            return {'PASS_THROUGH'}
        return super().handle_event(context, event)

    def switch_tab(self, tab):
        if tab == self.state.tab:
            return
        self.state.tab = tab
        self.scroll = self.offsets['items'] = 0
        self.show_filters = False
        self.status = 'All states'

    def select_item(self, index, toggle=False):
        self.state.active = index
        self.follow['items'] = index
        row = self.state.items[index]
        if toggle and row.supported and not row.already_known:
            row.selected = not row.selected

    def bulk_control(self, parent, label, scope, eligible, tip):
        state = model.bulk_state(eligible)
        button = action(parent, label, partial(model.set_bulk, eligible, state != 'ALL'),
                        bulk_scope=scope, bulk_state=state, height=29, tip=tip)
        button.enabled = bool(eligible)

    def choose_status(self, status):
        self.status = status
        self.offsets['items'] = 0
        self.rebuild(bpy.context)

    @staticmethod
    def status_of(item):
        if not item.supported:
            return 'Unavailable'
        if item.already_known:
            return 'Unlocked'
        return 'Selected' if item.selected else 'Available'

    def set_property(self, node, value):
        if node.options['key'] in ('search', 'group', 'origin', 'category', 'save_context'):
            self.offsets['items'] = 0
        super().set_property(node, value)

    def detail_text(self, parent, text, width, title=False):
        size = (14 if title else 13) * self.scale
        available = max(30,width - 10) * self.scale
        blf.size(0,size)
        lines = []
        line = ''
        for word in text.split():
            candidate = (line + ' ' + word).strip()
            if line and blf.dimensions(0,candidate)[0] > available:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
        parent.label(text=text,detail_lines=lines,detail_title=title,height=17*len(lines)+3)

    def activate(self, node, context):
        if not node.can_click:
            return {'RUNNING_MODAL'}
        if node.options.get('status_menu'):
            choices = ('All states', 'Available', 'Selected', 'Unlocked', 'Unavailable')
            self.open_choices(node, [(v,v,'') for v in choices], self.choose_status)
            return {'RUNNING_MODAL'}
        return super().activate(node, context)

    def catalogue(self, root, ceiling, state):
        tools = root.row(factor=.77)
        tools.prop(state, 'search', text='', placeholder='Search by name or ID', live_search='items')
        filters = action(tools, 'Filters', partial(setattr,self,'show_filters',not self.show_filters),
                         secondary=True, depress=self.show_filters, outline='settings-2')
        active_filters = state.group != 'ALL' or state.category != 'ALL' or state.origin != 'ALL' or self.status != 'All states'
        if active_filters:
            filters.options['text'] = 'Filters •'
        tab_items = [(i,r) for i,r in enumerate(state.items) if r.section == state.tab]
        if self.show_filters:
            groups = {r.category.split(' / ',1)[0] for _,r in tab_items}
            categories = {r.category for _,r in tab_items}
            origins = {t for _,r in tab_items for t in r.tags.split(', ')}
            fields = root.row(equal=True)
            fields.prop(state,'group',text='',choices=[v for v in model._GROUPS if v[0]=='ALL' or v[0] in groups])
            fields.prop(state,'category',text='',choices=[v for v in model._categories(state,bpy.context)
                                                          if v[0]=='ALL' or v[0] in categories])
            fields = root.row(equal=True)
            fields.prop(state,'origin',text='',choices=[v for v in model._ORIGINS
                                                        if v[0] in {'ALL','STANDARD'} or v[0] in origins])
            action(fields,self.status,None,status_menu=True,secondary=True,outline='chevron-down',tip='Filter by unlock status')
        self.indices = [i for i,r in tab_items if model._matches(r,state)
                        and (self.status == 'All states' or self.status == self.status_of(r))]
        info = root.row(factor=.54)
        matches = (state.items[i] for i in self.indices)
        eligible = [row for row in matches if row.supported and not row.already_known]
        self.bulk_control(info, 'Select all matches' if active_filters or state.search else 'Select all in tab',
                          'MATCHES', eligible, 'Check or clear every available match on all pages of this tab')
        info.label(text=f'{sum(row.selected for row in eligible):,} of {len(eligible):,} available selected',
                   section=True,height=28)

        def draw(index):
            item = state.items[index]
            row = root.row(factor=.064,gap=3)
            reason = item.reason if item.section == 'Progression' and not item.supported else ''
            if reason:
                action(row,'',partial(self.select_item,index),reason_index=index,
                       height=36,scroll_key='items',tip=reason)
            else:
                box = action(row,'',partial(self.select_item,index,True),toggle_index=index,
                             checked=item.selected or item.already_known,height=36,scroll_key='items',
                             tip='Remove selection' if item.selected else 'Select unlock')
                box.enabled = item.supported and not item.already_known
            return action(row,item.name,partial(self.select_item,index),item_index=index,
                          item_scope=item.scope, status=self.status_of(item), item_id=item.item_id,
                          unavailable_reason=reason, focused=index==state.active,height=36,
                          tip=reason or f'{item.name} · {item.category}')

        active = state.active in self.indices
        preview = None
        if active:
            from .unlock_previews import preview_for_item
            preview = preview_for_item(model.SESSION['catalogue']['items'][state.active])
        room = ceiling - 445 - (76 if self.show_filters else 0)
        if active:
            room -= 108 if preview is not None else 75
        if self.indices:
            self.list_rows(root,'items',self.indices,max(2,min(8,int(room/38))),draw)
        else:
            root.label(text='No matching unlocks',empty=True)
        if active:
            item = state.items[state.active]
            details = root
            detail_width = self.width - 24
            if preview is not None:
                card = root.row(factor=.21,gap=9)
                card.child('image', selected_preview=preview, height=102)
                details = card.column()
                detail_width = (detail_width - 9)*.79
            ids = list(dict.fromkeys([item.item_id] + [
                v.lstrip('^') for v in item.object_ids.split(', ') if v] + ([item.related_id] if item.related_id else [])))
            self.detail_text(details,' · '.join([item.name]+ids),detail_width,title=True)
            detail = f'{item.category} · {item.scope}'
            if item.supported and item.scope != 'Account reward':
                detail += f' · {item.known_count}/{item.point_count} save points unlocked'
            if item.account_reward:
                detail += ' · Account unlocked' if item.account_known else ' · Account locked'
            if item.section == 'Progression' and not item.supported:
                detail = 'Why this unlock is unavailable'
            self.detail_text(details,detail,detail_width)
            if item.reason:
                self.detail_text(details,item.reason,detail_width)

    def currencies(self, root, state):
        section(root, 'Balances in this save context')
        for balance in state.currencies:
            row = root.row(factor=.44,gap=10)
            row.prop(balance,'selected',text=balance.name,checkbox=True).enabled = balance.supported
            row.prop(balance,'amount',text='',height=34,tip='Enter the new whole-number balance').enabled = (
                balance.supported and balance.selected)
            if not balance.supported or balance.mixed:
                root.label(text=balance.reason or f'Current balances across save points: {balance.current}')

    def body(self, context, root, ceiling):
        state, session = model._state(context), model.SESSION
        pending = sum(row.selected for row in state.items)
        balances = sum(row.selected for row in state.currencies)
        changed = bool(pending or balances)
        files = ' / '.join(Path(path).name for path in session['paths'])
        destination = root.row(factor=.57)
        label = session['slot_label'] or 'Selected'
        destination.label(text=f'Slot {label} · {files}',tip=files,height=28)
        chooser = destination.prop(state,'save_context',text='',choices=model._contexts(state,context),height=28)
        chooser.enabled = not changed and len(session['contexts']) > 1
        chooser.options['tip'] = ('Clear pending changes before switching save context.' if changed else 'Save context')
        tabs = root.row(equal=True,decor='segments',gap=3)
        for tab in model.TABS:
            action(tabs,tab,partial(self.switch_tab,tab),tab=tab,depress=state.tab==tab,center=True,height=33)
        if state.tab == 'Currencies':
            self.currencies(root,state)
        else:
            if state.tab == 'Rewards':
                account = session.get('account')
                root.label(text=f"Account · {Path(account['path']).parent.name}" if account else
                           session.get('account_error') or 'Account data unavailable')
            self.catalogue(root,ceiling,state)
        root.separator()
        if state.tab != 'Currencies':
            groups = model.bulk_groups(state)
            masters = root.row(equal=True,gap=6)
            self.bulk_control(masters, 'All save unlocks', 'SAVE', groups['SAVE'],
                              'Check or clear available save-only unlocks across every tab in this save context')
            self.bulk_control(masters, 'All account rewards', 'ACCOUNT', groups['ACCOUNT'],
                              'Check or clear all available account rewards, including their linked save unlocks')
        root.label(text=f'{pending:,} unlocks selected · {balances} balances selected',section=True,height=24)
        invalid = ''
        try:
            model._currency_selection(state)
        except ValueError as exc:
            invalid = str(exc)
            root.label(text=invalid,notice=True).alert=True
        root.prop(self.modal_owner.properties,'game_closed',text='No Man’s Sky is closed',checkbox=True,height=29)
        bar = root.row(equal=True,gap=8)
        action(bar,'Cancel',self.finish,secondary=True,center=True)
        apply = action(bar,'Apply changes',self.apply,primary=True,center=True,outline='check',proceed=True,
                       tip='Create verified backups, then save the selected changes')
        apply.enabled = changed and self.modal_owner.game_closed and not invalid

    def paint_node(self,node,rect):
        o = node.options
        if 'detail_lines' in o:
            x,y,w,h = rect
            s = self.scale
            size = (14 if o['detail_title'] else 13)*s
            for i,line in enumerate(o['detail_lines']):
                paint.text(ui.trim(line,w-8*s,size),x+4*s,y+h-(14+i*17)*s,size,
                           ui.TEXT if o['detail_title'] else ui.MUTED)
            return
        if 'selected_preview' in o:
            x,y,w,h = rect
            preview = o['selected_preview']
            size = min(w,h)
            ui.draw_image(preview.icon_id,x+(w-size)/2,y+(h-size)/2,size,size,preview=preview)
            return
        if not any(key in o for key in ('toggle_index','item_index','reason_index','bulk_scope')):
            return super().paint_node(node,rect)
        x,y,w,h = rect
        s = self.scale
        hot = self.hover is node and node.can_click
        paint.rounded(self.shader,x,y,w,h,5*s,ui.HOVER if hot or o.get('focused') else ui.SURFACE)
        if 'reason_index' in o:
            size = min(17*s,w-4*s)
            ui.draw_image(ui.outline_icon('circle-help'),x+(w-size)/2,y+(h-size)/2,size,size,tint=ui.ACCENT)
        elif 'toggle_index' in o or 'bulk_scope' in o:
            size = min(17*s,w-4*s)
            master = 'bulk_scope' in o
            left = x+7*s if master else x+(w-size)/2
            bottom = y+(h-size)/2
            edge = ui.ACCENT if node.can_click else ui.MUTED
            paint.rounded(self.shader,left,bottom,size,size,4*s,edge)
            paint.rounded(self.shader,left+s,bottom+s,size-2*s,size-2*s,3*s,ui.SURFACE)
            if o.get('checked') or o.get('bulk_state') == 'ALL':
                ui.draw_image(ui.outline_icon('check'),left,bottom,size,size,tint=edge)
            elif o.get('bulk_state') == 'PARTIAL':
                paint.line(self.shader,(left+4*s,bottom+size/2),(left+size-4*s,bottom+size/2),2*s,edge)
            if master:
                paint.text(ui.trim(o['text'],w-36*s,13*s),left+size+7*s,y+h/2-4*s,13*s,
                           ui.TEXT if node.can_click else ui.MUTED)
        else:
            status = o['status'] if o['status'] != 'Available' else o['item_scope']
            reason = o['unavailable_reason']
            paint.text(ui.trim(o['text'],w-118*s,14*s),x+8*s,y+19*s,14*s,ui.TEXT)
            if reason:
                paint.text('Unavailable',x+w-8*s,y+19*s,12*s,ui.ACCENT,'RIGHT')
                paint.text(ui.trim(reason,w-16*s,11*s),x+8*s,y+4*s,11*s,ui.TEXT)
            else:
                paint.text(ui.trim(o['item_id'],w-118*s,11*s),x+8*s,y+4*s,11*s,ui.MUTED)
                paint.text(status,x+w-8*s,y+h/2-4*s,12*s,ui.ACCENT if o['status']=='Selected' else ui.MUTED,'RIGHT')
