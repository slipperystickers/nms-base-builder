"""Navigation and reviewed save drafts for the single Equipment/Ship Manager panel."""
from pathlib import Path

from . import equipment_files, raw_json_core, ship_files, ship_repair


TABS = (('SHIPS', 'Ship Management', 174), ('EXOSUIT', 'Exosuit', 116),
        ('MULTITOOL', 'Multi-Tool', 132))
_active = 'SHIPS'
_snapshot = None


def active_tab():
    return _active


def dirty():
    from . import equipment_ui, ship_management
    return any(session and session.get('dirty') for session in
               (ship_management.SESSION, equipment_ui.SESSION))


def draw_tabs(ui, active):
    import blf
    from . import ship_management as paint
    theme = paint.surface
    height = paint.PANEL_HEIGHT
    paint.text(27, height-38, 'Equipment/Ship Manager', 17, theme.TEXT, 224)
    x, y = 257, height-49
    for kind, label, width in TABS:
        selected = kind == active
        fill, ink = theme.SURFACE, theme.TEXT
        if selected:
            fill, _, ink = theme.primary_button_colors(theme.PRIMARY, theme.TEXT, False)
        paint.rounded_rect(x, y, width, 37, theme.ACCENT if selected else theme.EDGE, 6)
        paint.rounded_rect(x+1, y+1, width-2, 35, fill, 5)
        if selected:
            paint.rounded_rect(x+9, y+2, width-18, 3, theme.ACCENT, 1.5)
        blf.size(0, 16)
        label_width = blf.dimensions(0, label)[0]
        paint.text(x+(width-label_width)/2, y+12, label, 16, ink, width-12)
        ui._buttons.append((x, y, width, 37, ('manager_tab', kind)))
        x += width+6


def open_manager(context, kind='SHIPS'):
    from . import ship_management as ship
    global _snapshot
    slot = context.scene.nms_save_data.get_current_slot_data()
    if not slot:
        raise ValueError('Select an account and a save slot first.')
    paths = tuple(dict.fromkeys(Path(p).resolve() for p in slot['saves'] if p and Path(p).is_file()))
    if not paths:
        raise ValueError('Select a slot containing a game save.')
    if ship.SESSION is not None:
        if (ship.SOURCE_WINDOW != context.window or ship.SESSION['source_scene'] != context.scene
                or paths != tuple(ship.SESSION['links'])):
            raise ValueError('Close the open Equipment/Ship Manager before opening another save or window.')
        switch_tab(kind, context)
        return {'FINISHED'}
    try:
        _snapshot = equipment_files.read_snapshot(paths)
        base = equipment_files.open_session(paths, snapshot=_snapshot)
        ship.SESSION = ship.create_session(base, context)
        ship.SOURCE_WINDOW = context.window
        ship.open_manager_window(context.window_manager)
        switch_tab(kind, context)
    except Exception:
        ship.close_manager_view()
        raise
    return {'FINISHED'}


def switch_tab(kind, context):
    from . import manager_names, equipment_ui as equipment, ship_management as ship
    global _active
    if kind not in {tab[0] for tab in TABS}:
        raise ValueError('Unknown manager tab.')
    if kind == _active or ship.SESSION['busy'] or (equipment.SESSION and equipment.SESSION['busy']):
        return
    current = ship if _active == 'SHIPS' else equipment
    if current.SESSION.get('roll_search') is not None:
        return
    if current.SESSION.get('name_edit'):
        setter = ship.rename_ship if _active == 'SHIPS' else equipment.rename_tool
        if not manager_names.commit(current.SESSION,setter):
            return
    if _active == 'SHIPS' and ship.SESSION.get('stat_edit') and not ship.commit_stat(ship.SESSION):
        return
    if kind != 'SHIPS':
        if equipment.SESSION is None:
            base = equipment_files.open_session(_snapshot.links, snapshot=_snapshot)
            equipment.initialize(base, context, ship.ACTIVE_UI, kind)
        elif equipment.SESSION['kind'] != kind:
            equipment.select_kind(kind)
    _active = kind
    ship.SESSION['context_menu'] = None
    ship.ACTIVE_UI._drag = ship.ACTIVE_UI._hover = None
    ship.ACTIVE_UI._area.tag_redraw()


def release():
    from . import equipment_ui
    global _active, _snapshot
    _active, _snapshot = 'SHIPS', None
    equipment_ui.release_view()


def _ship_draft_with_tools(ship_draft, save_point):
    """Combine the reviewed fleet with this restore point's own multi-tools."""
    from . import ship_core as core, weapon_rack
    result = ship_draft.copy()
    for context in core.contexts(save_point):
        branch_name = 'BaseContext' if context == 'Main' else 'ExpeditionContext'
        branch = core.get(ship_draft, branch_name)
        if not branch or not core.get(branch, 'PlayerStateData'):
            continue
        player = core.player(ship_draft, context).copy()
        point = core.player(save_point, context)
        named = 'PlayerStateData' in branch
        same_encoding = named == ('PlayerStateData' in core.get(save_point, branch_name))
        for field in weapon_rack.FIELDS:
            dest_key = field if named else core.KEYS.get(field, field)
            source_key = core.key(point, field)
            if field == 'CharacterCustomisationData':
                # Slot 2 belongs to the equipped tool. Other slots include ship paint.
                appearances = core.get(player, field)
                point_appearances = point.get(source_key)
                if (isinstance(appearances, list) and len(appearances) > 2
                        and isinstance(point_appearances, list) and len(point_appearances) > 2):
                    appearances = appearances.copy()
                    value = point_appearances[2]
                    appearances[2] = value if same_encoding else core.translate(value, named)
                    player[dest_key] = appearances
            elif source_key in point:
                value = point[source_key]
                player[dest_key] = value if same_encoding else core.translate(value, named)
            else:
                player.pop(dest_key, None)
        updated_branch = branch.copy()
        core.put(updated_branch, 'PlayerStateData', player)
        core.put(result, branch_name, updated_branch)
    return result


def save(ships):
    """Validate each draft in isolation before publishing one reviewed transaction."""
    from . import equipment_ui, ship_management
    global _snapshot
    equipment = equipment_ui.SESSION
    equipment_changed = bool(equipment and equipment['dirty'])
    if ships['dirty']:
        ship_repair.validate_reviewed_draft(ships['original'], ships['root'], ships.get('repairs', []))
        if equipment_changed:
            if raw_json_core.game_running():
                raise ValueError('Close No Man’s Sky before saving equipment changes.')
            replay = equipment_files.apply_changes(equipment['original'], equipment['root'], _snapshot.new_root(), equipment.get('rack_transfers', ()))
            if replay != equipment['root']:
                raise ValueError('The equipment draft contains changes outside the reviewed fields.')
            # Compose on a separate copy so a rejected or retried write leaves both drafts usable.
            merged = equipment_files.snapshot_from_root(
                ships['links'], ships['source'], ships['hashes'], ships['root']).new_root()
            published = equipment_files.apply_changes(equipment['original'], equipment['root'], merged, equipment.get('rack_transfers', ()))
        else:
            published = ships['root']
        if published == ships['original']:
            raise ValueError('No changes to save.')
        if equipment_changed and equipment_files.has_layout_paste(equipment):
            # An older restore point can hold a different tool in the same slot.
            # Replay before writing either file, and retain each tool's own metadata.
            roots = {ships['source']: published}
            for path in ships['links']:
                if path != ships['source']:
                    point = equipment_files.SaveFile(path, preserve_invalid_utf8=True).load()
                    equipment_files.apply_changes(equipment['original'], equipment['root'], point, equipment['rack_transfers'])
                    roots[path] = _ship_draft_with_tools(published, point)
            backups = ship_files.commit_roots(roots, ships['hashes'], preserve_invalid_utf8=True)
        else:
            backups = ship_files.commit(published, ships['links'], ships['hashes'], preserve_invalid_utf8=True)
        hashes = ship_files.export_hashes(ships['links'])
    elif equipment_changed:
        backups = equipment_files.save_session(equipment)
        published, hashes = equipment['original'], equipment['hashes']
    else:
        raise ValueError('No changes to save.')

    _snapshot = equipment_files.snapshot_from_root(ships['links'], ships['source'], hashes, published)
    for session in (ships, equipment):
        if session is not None:
            session.update(original=published, root=_snapshot.new_root(), hashes=hashes.copy(), dirty=False)
    if equipment is not None:
        equipment.pop('rack_transfers', None)
    ships['repairs'] = []
    ship_management.refresh_status(ships)
    if equipment is not None:
        equipment_ui.refresh()
    return backups
