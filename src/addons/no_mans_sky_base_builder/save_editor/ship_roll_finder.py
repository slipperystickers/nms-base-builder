"""Virtualized, best-first technology seed browser over the offline reference."""
import copy
import math
from operator import itemgetter
import struct
from zipfile import BadZipFile
from . import ship_inventory as catalog, ship_technology_stats as stats

REDUCTIONS = {
    'Ship_PulseDrive_MiniJumpFuelSpending': 'Pulse fuel reduction',
    'Ship_Launcher_TakeOffCost': 'Launch fuel reduction',
    'Ship_Weapons_Guns_CoolTime': 'Cooldown reduction',
    'Ship_Weapons_Guns_Dispersion': 'Dispersion reduction',
    'Suit_Jetpack_Drain': 'Jetpack savings',
    'Suit_DamageReduce_Cold': 'Cold reduction',
    'Suit_DamageReduce_Heat': 'Heat reduction',
    'Suit_DamageReduce_Toxic': 'Toxic reduction',
    'Suit_DamageReduce_Radiation': 'Radiation reduction',
    'Weapon_Laser_Mining_Speed': 'Mining time reduction',
    'Weapon_Laser_ReloadTime': 'Cooldown reduction',
    'Weapon_Laser_ChargeTime': 'Charge time saved',
    'Weapon_Projectile_ReloadTime': 'Reload time saved',
    'Weapon_Projectile_BurstCooldown': 'Cooldown saved',
    'Weapon_ChargedProjectile_ChargeTime': 'Charge time saved',
}
# Six-bonus upgrades have just 150 points per column at normal scale.
SHORT_LABELS = {
    'Suit_Jetpack_Tank': 'Jetpack tank',
    'Suit_Jetpack_Ignition': 'Jetpack ignition',
    'Suit_Armour_Shield_Strength': 'Shield strength',
    'Suit_Armour_Health': 'Health',
    'Suit_Stamina_Recovery': 'Stamina regen',
    'Suit_Jetpack_Refill': 'Jetpack refill',
    'Suit_Stamina_Strength': 'Stamina',
    'Suit_Protection_HeatDrain': 'Heat resistance',
    'Suit_Protection_ColdDrain': 'Cold resistance',
    'Suit_Protection_RadDrain': 'Radiation resistance',
    'Suit_Protection_ToxDrain': 'Toxic resistance',
    'Weapon_Projectile_Damage': 'Damage',
    'Weapon_Projectile_Rate': 'Fire rate',
    'Weapon_Projectile_ClipSize': 'Clip size',
    'Weapon_Projectile_BurstCap': 'Burst size',
    'Weapon_Projectile_MaximumCharge': 'Max charge',
    'Weapon_ChargedProjectile_ExtraSpeed': 'Extra speed',
    'Weapon_Scan_Discovery_Creature': 'Fauna rewards',
    'Weapon_Scan_Discovery_Flora': 'Flora rewards',
    'Weapon_Scan_Discovery_Mineral': 'Mineral rewards',
}
PREFERRED = ['Ship_Boost', 'Ship_BoostManeuverability',
             'Ship_PulseDrive_MiniJumpFuelSpending', 'Ship_Launcher_TakeOffCost',
             'Ship_Weapons_Guns_Damage', 'Ship_Weapons_Lasers_Damage',
             'Ship_Weapons_Guns_Rate', 'Ship_Weapons_Guns_HeatTime',
             'Ship_Hyperdrive_JumpDistance']


def supported(item):
    if not item or item.get('Type', {}).get('InventoryType') != 'Technology':
        return False
    base = catalog.base_id(item.get('Id', ''))
    entry = catalog.BY_ID.get(base, {})
    if not entry.get('procedural'):
        return False
    try:
        return bool(stats.reference(stats.archive_for(entry)).get(base, {}).get('procedural'))
    except (OSError, ValueError, KeyError, BadZipFile):
        # Manual entry must still be available without an offline reference.
        return False


def bonus_number(column, raw):
    """Express sorting in the same units/precision as the displayed bonuses."""
    if not math.isfinite(raw):
        return None
    name = column['id']
    if column.get('function') == 'Multiply':
        value = (raw - 1) * 100
    elif column.get('function') == 'Add' and (column.get('base') or name == 'Ship_Hyperdrive_JumpsPerCell'):
        value = raw / (column.get('base') or 1) * 100
    else:
        value = raw
    return -value if name in REDUCTIONS else value


def value_text(column, raw):
    if not math.isfinite(raw):
        return '—'
    if column['id'] in REDUCTIONS:
        return f'{bonus_number(column, raw):+.2f}%'
    return stats.format_value(column, raw)


class RollSearch:
    def __init__(self, item, target):
        if not supported(item):
            raise ValueError('This technology has no searchable procedural rolls.')
        self.original = copy.deepcopy(item)
        self.target = target
        self.base = catalog.base_id(item['Id'])
        archive = stats.archive_for(catalog.info(item))
        entry = stats.reference(archive)[self.base]
        self.columns = list(entry['stats'])
        raw = stats.seed_table(entry.get('table', self.base), archive)
        if not self.columns or len(raw) != 100000 * 4 * len(self.columns):
            raise ValueError('The offline roll table is incomplete.')
        self.rows = list(struct.iter_unpack('<' + 'f' * len(self.columns), raw))
        # Sort visible precision first: equal displayed bonuses are resolved by
        # the other stats, not invisible float noise. Missing stats sort last.
        # Flat additive values (including Jetpack Tank) display three decimals.
        digits = [3 if c.get('function') == 'Add' and not c.get('base')
                  and c['id'] != 'Ship_Hyperdrive_JumpsPerCell' else 2 for c in self.columns]
        self.keys = [tuple(-math.inf if (v := bonus_number(c, raw)) is None else round(v, precision)
                           for c, raw, precision in zip(self.columns, row, digits)) for row in self.rows]
        names = [c['id'] for c in self.columns]
        self.priority = sorted(range(len(names)), key=lambda i:
                               (PREFERRED.index(names[i]) if names[i] in PREFERRED else len(PREFERRED), i))
        self.offset = 0
        self.selected = None
        self.error = ''
        self.dragging = False
        self.resort()
        self.selected = self.order[0]

    def resort(self, column=None):
        if column is not None:
            self.priority = [column] + [i for i in self.priority if i != column]
        priority = itemgetter(*self.priority)
        # Python's stable sort leaves exact displayed ties in ascending seed order.
        self.order = sorted(range(len(self.rows)), key=lambda seed: priority(self.keys[seed]), reverse=True)
        self.offset = 0

    def scroll(self, amount, visible):
        self.offset = max(0, min(self.offset + amount, max(0, len(self.order) - visible)))

    def replacement(self, item, target):
        if target != self.target or item != self.original:
            raise ValueError('The target technology changed. Close and reopen Edit / Roll.')
        if self.selected is None or not 0 <= self.selected < len(self.rows):
            raise ValueError('Select a roll first.')
        result = copy.deepcopy(item)
        catalog.set_roll(result, f'{self.selected:05d}')
        return result


def target(session):
    return (session.get('kind', 'SHIPS'), session['context'], session['index'],
            session.get('tab', session.get('container')), tuple(session['selected']))


def open_search(manager):
    s = manager.state()
    item = manager.at(manager.current_inventory(), s['selected'])
    s['roll_search'] = RollSearch(item, target(s))
    s['context_menu'] = None
    s['move_special'] = None
    s['busy'] = False


def draw(manager, ui, w, h, search):
    palette = manager.surface
    rect = manager.rect
    def text(x, y, value, size, colour=None, width=10000):
        manager.text(x, y, value, size, colour or palette.TEXT, width)
    ui._roll_buttons = []
    def button(x, y, width, title, action, active=False):
        manager.rounded_rect(x,y,width,29,palette.PRIMARY if active else palette.SURFACE)
        text(x+8,y+9,title,12,width=width-16)
        ui._roll_buttons.append((x,y,width,29,action))
    title = catalog.info(search.original).get('name') or search.base
    text(24,h-35,'Edit upgrade roll',20)
    text(24,h-65,title+'  |  '+search.base,15,width=w-410)
    button(w-365,h-66,200,'Enter Roll / Charge...',('manual',None))
    button(w-155,h-66,130,'Back / Cancel',('cancel',None))
    def label(i):
        name = search.columns[i]['id']
        return REDUCTIONS.get(name) or SHORT_LABELS.get(name) or stats.label(name)
    text(24,h-95,'Priority: '+' > '.join(label(i) for i in search.priority),12,width=w-48)
    text(24,h-118,f'{len(search.order):,} seeds • Best first • Click a column to make it priority 1',12,width=w-48)
    text(24,h-140,'Equal shown values use the next priority. — means that bonus is absent.',11,width=w-48)
    left, top, bottom, row_h = 24, h-190, 222, 26
    visible = max(1,int((top-bottom)/row_h))
    search.scroll(0,visible)
    ui._roll_visible = visible
    seed_x, first = left+54, left+146
    col_w = max(1,(w-first-42)/len(search.columns))
    text(left,top+13,'Rank',11)
    text(seed_x,top+13,'Seed',12)
    for i in range(len(search.columns)):
        button(first+i*col_w,top+3,col_w-4,f'{search.priority.index(i)+1} ↓ {label(i)}',('sort',i),search.priority[0]==i)
    for slot, rank in enumerate(range(search.offset,min(len(search.order),search.offset+visible))):
        seed=search.order[rank];y=top-(slot+1)*row_h
        rect(left,y,w-64,row_h-1,palette.HOVER if seed==search.selected else
             (palette.INK if slot%2 else palette.SURFACE))
        text(left+5,y+8,f'{rank+1:,}',11,width=50)
        text(seed_x,y+8,f'{seed:05d}',12,width=85)
        for i,c in enumerate(search.columns):
            text(first+i*col_w+8,y+8,value_text(c,search.rows[seed][i]),12,width=col_w-14)
        ui._roll_buttons.append((left,y,w-64,row_h,('select',seed)))
    bar_bottom=top-visible*row_h;bar_height=visible*row_h
    ui._roll_bar=(w-30,bar_bottom,14,bar_height)
    rect(*ui._roll_bar,palette.SURFACE)
    thumb=max(24,bar_height*visible/len(search.order))
    fraction=search.offset/max(1,len(search.order)-visible)
    manager.rounded_rect(w-30,bar_bottom+(1-fraction)*(bar_height-thumb),14,thumb,palette.ACCENT)
    text(24,197,f'Rows {search.offset+1:,}–{min(search.offset+visible,len(search.order)):,} of {len(search.order):,}  •  Wheel / Page Up / Page Down / Home / End',11,width=w-48)
    old_suffix=search.original['Id'].partition('#')[2]
    old=int(old_suffix) if old_suffix.isascii() and old_suffix.isdigit() and int(old_suffix)<len(search.rows) else None
    text(24,165,'CURRENT '+(f'{old:05d}' if old is not None else 'unknown'),12)
    text(24,137,'SELECTED '+f'{search.selected:05d}',12)
    for i,c in enumerate(search.columns):
        text(first+i*col_w+8,165,value_text(c,search.rows[old][i]) if old is not None else '—',12,width=col_w-14)
        text(first+i*col_w+8,137,value_text(c,search.rows[search.selected][i]),12,palette.TEXT,width=col_w-14)
    text(24,104,'Module bonuses before supercharge and adjacency. Percentages rounded to 2 decimals.',11,width=w-48)
    text(24,82,'Apply updates only this module’s seed in the draft. Save Changes writes the draft to your save.',11,width=w-48)
    text(24,27,search.error,12,(1,.67,.35,1),width=w-260)
    button(w-234,18,210,'Apply Selected Roll',('apply',None),True)

    # Both panels draw in local units but receive events in region pixels.
    origin, scale = manager.FRAME['origin'], manager.FRAME['scale']
    ui._roll_buttons = manager.panel_hitboxes(ui._roll_buttons, origin, scale)
    ui._roll_bar = manager.panel_hitboxes([(*ui._roll_bar, None)], origin, scale)[0][:4]


def modal(ui, event, s, current_inventory, store_inventory, manual):
    from .ship_management import at
    search = s['roll_search']
    visible=getattr(ui,'_roll_visible',10)
    mx,my=event.mouse_x-ui._region.x,event.mouse_y-ui._region.y
    inside=lambda b:b[0]<=mx<=b[0]+b[2] and b[1]<=my<=b[1]+b[3]
    def cancel():
        s.pop('roll_search',None);ui._hover=None;ui._drag=None;ui._last_click=None
    if event.type=='ESC' and event.value=='PRESS':
        cancel()
    elif event.type in ('WHEELUPMOUSE','WHEELDOWNMOUSE','PAGE_UP','PAGE_DOWN','HOME','END') and event.value=='PRESS':
        amount={'WHEELUPMOUSE':-3,'WHEELDOWNMOUSE':3,'PAGE_UP':-visible,'PAGE_DOWN':visible,
                'HOME':-len(search.order),'END':len(search.order)}[event.type]
        search.scroll(amount,visible)
    elif event.type=='LEFTMOUSE' and event.value=='RELEASE':
        search.dragging=False
    elif (event.type=='MOUSEMOVE' and search.dragging) or (event.type=='LEFTMOUSE' and event.value=='PRESS' and inside(getattr(ui,'_roll_bar',(0,0,0,0)))):
        search.dragging=True
        _,y,_,height=ui._roll_bar
        fraction=max(0,min(1,(y+height-my)/max(1,height)))
        search.offset=round(fraction*max(0,len(search.order)-visible))
    elif event.type=='LEFTMOUSE' and event.value=='PRESS':
        action=next((b[4] for b in getattr(ui,'_roll_buttons',[]) if inside(b)),None)
        if action:
            op,arg=action
            try:
                if op=='cancel':cancel()
                elif op=='manual':
                    cancel()
                    manual()
                elif op=='select':search.selected=arg
                elif op=='sort':search.resort(arg)
                elif op=='apply':
                    inv=current_inventory();item=at(inv,s['selected'])
                    replacement=search.replacement(item,target(s))
                    if replacement!=item:
                        item.clear();item.update(replacement);store_inventory(inv)
                    cancel();s['error']=f'Applied roll {search.selected:05d} to the draft. Save Changes writes it to the save.'
            except Exception as exc:
                if 'roll_search' in s:
                    search.error = str(exc)
                else:
                    s.update(busy=False, error=str(exc))
    ui._area.tag_redraw()
    return {'RUNNING_MODAL'}
