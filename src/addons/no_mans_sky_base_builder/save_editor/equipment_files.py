"""Publish equipment changes to each selected save point's own game state."""
import copy
from dataclasses import dataclass
import marshal
from pathlib import Path

from .. import progress_ui
from . import equipment_data as data, raw_json_core, ship_core as core, ship_files
from .save_file import SaveFile


@dataclass(frozen=True)
class _SaveSnapshot:
    links: tuple
    source: Path
    hashes: dict
    original: dict
    context: str
    _draft_bytes: bytes

    def new_root(self):
        # Only decode the in-memory copy we encoded from the game's parsed
        # JSON. No file or externally supplied bytes use this format.
        return marshal.loads(self._draft_bytes)


def read_snapshot(paths):
    """Read and fingerprint the selected pair once for all manager tabs."""
    paths = tuple(Path(path).resolve() for path in paths)
    if not paths or len(set(paths)) != len(paths):
        raise ValueError('Select a save slot with readable save points.')
    expected = ship_files.export_hashes(paths)
    source = max(paths, key=lambda path: (path.stat().st_mtime_ns, str(path)))
    save = SaveFile(source, preserve_invalid_utf8=True)
    root = save.load()
    if save.source_hash != expected[str(source)]:
        raise ValueError('The save changed while opening. Reopen Equipment/Ship Manager.')
    return snapshot_from_root(paths, source, expected, root)


def snapshot_from_root(paths, source, hashes, root):
    """Use the validated, published root as a new read-only baseline."""
    contexts = core.contexts(root)
    if not contexts:
        raise ValueError('The save has no supported player context.')
    context = core.get(root, 'ActiveContext')
    return _SaveSnapshot(tuple(Path(path).resolve() for path in paths), Path(source).resolve(),
                         hashes.copy(), root, context if context in contexts else contexts[0],
                         marshal.dumps(root))


def open_session(paths, *, snapshot=None):
    """Each draft can be edited independently of its siblings and read baseline."""
    if snapshot is None:
        snapshot = read_snapshot(paths)
    elif tuple(Path(path).resolve() for path in paths) != snapshot.links:
        raise ValueError('This snapshot belongs to a different save slot.')
    return dict(root=snapshot.new_root(), original=snapshot.original, hashes=snapshot.hashes.copy(),
                links=list(snapshot.links), source=snapshot.source, context=snapshot.context)


def _apply_inventory(original, draft, target, ctx, kind, index, tab):
    args = (ctx, kind, index, tab)
    old = data.current_inventory(original, *args)
    new = data.current_inventory(draft, *args)
    if old != new:
        current = data.current_inventory(target, *args)
        merged = data.merge_edits(old, new, current, tab)
        if merged != current:
            data.set_inventory(target, *args, merged)


def _player_view(context, player):
    field = 'BaseContext' if context == 'Main' else 'ExpeditionContext'
    return {field: {'PlayerStateData': player}}


def _apply_tool_details(original, draft, target, ctx, index, *, archived=False):
    old, old_wrapper = data._tool_records(original, ctx, index, archived)
    new, new_wrapper = data._tool_records(draft, ctx, index, archived)
    current, current_wrapper = data._tool_records(target, ctx, index, archived)
    if any(core.translate(core.get(old, field)) != core.translate(core.get(current, field))
           for field in ('Seed','Resource')):
        raise ValueError(f'The save points have different multi-tools in slot {index+1}.')
    def values(record, wrapper):
        def grade(inventory):
            return core.get(core.get(inventory, 'Class'), 'InventoryClass')
        names = (core.get(record, 'Name'),)
        grades = (grade(core.get(record, 'Store')), grade(core.get(record, 'Store_TechOnly')))
        if archived:
            names += (core.get(wrapper, 'ArchivedName'),)
            grades += (core.get(core.get(wrapper, 'ArchivedInventoryClass'), 'InventoryClass'),)
        return names, grades
    old_names, old_grades = values(old, old_wrapper)
    new_names, new_grades = values(new, new_wrapper)
    names, grades = values(current, current_wrapper)
    if new_names != old_names and any(value not in (before, after) for value, before, after in zip(names, old_names, new_names)):
        raise ValueError(f'The save points have different names for multi-tool {index+1}.')
    if new_grades != old_grades:
        if any(value not in (before, after) for value, before, after in zip(grades, old_grades, new_grades)):
            raise ValueError(f'The save points have conflicting classes for multi-tool {index+1}.')
        # Slot changes are replayed separately so a subsequent manual removal is retained.
        data.set_tool_class(target, ctx, index, new_grades[0], archived=archived, allocate_slots=False)
    if archived:
        stores = [core.get(tool, 'Store') for tool in (old, new, current)]
        old_slots, new_slots, current_slots = [core.translate(core.get(store, 'SpecialSlots', []))
                                                for store in stores]
        if old_slots != new_slots:
            slots = data.merge_edits(old_slots, new_slots, current_slots, 'SpecialSlots')
            store = stores[-1]
            key = 'SpecialSlots' if 'Slots' in store else core.key(store, 'SpecialSlots')
            store[key] = slots if 'Slots' in store else core.translate(slots, False)
    if new_names != old_names:
        data.set_tool_name(target, ctx, index, new_names[0], archived=archived)


@dataclass
class _ToolLayoutPaste:
    context: str
    index: int
    archived: bool
    layout: dict
    before: dict
    after: dict


def has_layout_paste(session):
    return any(isinstance(edit, _ToolLayoutPaste) for edit in session.get('rack_transfers', ()))


def stage_tool_layout(session, context, index, archived, layout):
    from . import weapon_rack
    root = session['root']
    player = core.player(root, context)
    before = weapon_rack.checkpoint(player)
    changed = data.replace_tool_layout(root, context, index, archived, layout)
    # The second save point may have a different layout even if the primary already matches.
    if changed or len(session.get('links', ())) > 1:
        edit = _ToolLayoutPaste(context, index, archived, copy.deepcopy(layout),
                                before, weapon_rack.checkpoint(player))
        session.setdefault('rack_transfers', []).append(edit)
        session['dirty'] = True
        return True
    return False


def _paste_on_save_point(edit, target):
    # Rack and carried indices can refer to a different weapon on an older save point.
    reviewed = _player_view(edit.context, edit.before)
    def identity(root):
        record, _ = data._tool_records(root, edit.context, edit.index, edit.archived)
        if record is None:
            current = core.get(core.player(root, edit.context), 'CurrentWeapon')
            return core.get(current, 'Filename'), core.get(current, 'GenerationSeed')
        return core.get(record, 'Seed'), core.translate(core.get(record, 'Resource'))
    expected = identity(reviewed)
    if identity(target) != expected:
        raise ValueError(f'The save points have different multi-tools in slot {edit.index+1}.')
    if not any(expected):
        # Older saves can lack any identity for the equipped tool.
        def layout_in(root):
            return core.copy_technology_layout(data.tool_inventory(root, edit.context, edit.index, edit.archived))
        if layout_in(target) not in (layout_in(reviewed), edit.layout):
            raise ValueError('Cannot identify the same equipped multi-tool in both save points.')
    data.replace_tool_layout(target, edit.context, edit.index, edit.archived, edit.layout)


def _replay_transfers(original, target, transfers):
    """Replay full replacements and rack moves in order, including edits between them."""
    from . import weapon_rack
    baseline = original.copy()
    for event in transfers:
        if isinstance(event, _ToolLayoutPaste):
            ctx, before, after = event.context, event.before, event.after
        else:
            ctx, index, retrieve, destination, before, after = event
        old_player = core.player(baseline,ctx)
        prior = {key:old_player[key] for key in before if key in old_player}
        apply_changes(_player_view(ctx,prior),_player_view(ctx,before),target)
        if isinstance(event, _ToolLayoutPaste):
            _paste_on_save_point(event, target)
        else:
            def record(player):
                if retrieve:
                    return core.get(weapon_rack.archived(player)[index],'MultitoolData')
                return core.get(player,'Multitools')[index]
            reviewed, current = record(before), record(core.player(target, ctx))
            if any(core.get(reviewed,k) != core.get(current,k) for k in ('Seed','Name','Resource')):
                raise ValueError('The selected multi-tool differs between save points.')
            if weapon_rack.transfer(target,ctx,index,retrieve=retrieve) != destination:
                raise ValueError('The destination slot differs between save points.')
        field = core.key(baseline,'BaseContext' if ctx=='Main' else 'ExpeditionContext')
        branch = baseline[field].copy()
        branch[core.key(branch,'PlayerStateData')] = {**old_player, **after}
        baseline[field] = branch
    return baseline


def apply_changes(original, draft, target, transfers=()):
    """Merge decoded data and recalculate active mirrors for the destination."""
    if transfers:
        original = _replay_transfers(original,target,transfers)
    for ctx in core.contexts(original):
        before_player = core.player(original, ctx)
        after_player = core.player(draft, ctx)
        for tab in data.SUIT_TABS:
            if core.get(before_player, tab) != core.get(after_player, tab):
                _apply_inventory(original, draft, target, ctx, 'EXOSUIT', 0, tab)
        before_tools = core.get(before_player, 'Multitools', [])
        after_tools = core.get(after_player, 'Multitools', [])
        if len(before_tools) != len(after_tools):
            raise ValueError('The multi-tool rack changed size.')
        if not before_tools and core.get(before_player, 'WeaponInventory') != core.get(after_player, 'WeaponInventory'):
            if core.get(core.player(target, ctx), 'Multitools'):
                raise ValueError('The save points use different multi-tool rack formats.')
            _apply_inventory(original, draft, target, ctx, 'MULTITOOL', 0, 'Inventory_TechOnly')
        before_rack = core.get(before_player, 'ArchivedMultitools', [])
        after_rack = core.get(after_player, 'ArchivedMultitools', [])
        if len(before_rack) != len(after_rack):
            raise ValueError('The weapon rack changed size.')
        for index,(old,new) in enumerate(zip(before_rack,after_rack)):
            if old != new:
                _apply_tool_details(original, draft, target, ctx, index, archived=True)
        for index, (old, new) in enumerate(zip(before_tools, after_tools)):
            if old == new:
                continue
            if not data.owned(old):
                data.create_staff(target, ctx, core.translate(new), index=index)
                continue
            _apply_tool_details(original, draft, target, ctx, index)
            if core.get(old, 'Store') != core.get(new, 'Store'):
                _apply_inventory(original, draft, target, ctx, 'MULTITOOL', index, 'Inventory_TechOnly')
            old_custom = core.translate(core.get(old, 'CustomisationData'))
            new_custom = core.translate(core.get(new, 'CustomisationData'))
            if old_custom != new_custom:
                data.set_tool_customisation(target, ctx, index, new_custom, before=old_custom)
        # An equipped record and its live inventory can start at different classes.
        # Selecting the stored class then edits only the live mirror in the source.
        active = data.active_tool_index(original, ctx)
        if (before_tools and type(active) is int and 0 <= active < len(before_tools)
                and active == data.active_tool_index(target, ctx)):
            old_live = core.get(core.get(core.get(before_player, 'WeaponInventory'), 'Class'), 'InventoryClass')
            new_live = core.get(core.get(core.get(after_player, 'WeaponInventory'), 'Class'), 'InventoryClass')
            if (new_live != old_live and data.tool_class(original, ctx, active)
                    == data.tool_class(draft, ctx, active) == new_live):
                _apply_tool_details(original, draft, target, ctx, active)
                if data.tool_class(target, ctx, active) != new_live:
                    raise ValueError('The equipped multi-tool class differs between save points.')
                data.set_tool_class(target, ctx, active, new_live, allocate_slots=False)
    return target


def save_session(session):
    if raw_json_core.game_running():
        raise ValueError('Close No Man’s Sky before saving equipment changes.')
    paths, expected = session['links'], session['hashes']
    if ship_files.export_hashes(paths) != expected:
        raise ValueError('The save changed. Reopen Equipment/Ship Manager before saving.')
    roots = {}
    with progress_ui.Activity('Saving equipment changes') as progress:
        for path in paths:
            target = SaveFile(path, preserve_invalid_utf8=True).load()
            try:
                roots[path] = apply_changes(session['original'], session['root'], target, session.get('rack_transfers', ()))
            except ValueError as exc:
                raise ValueError(f'{path.name}: {exc}') from exc
        if roots[session['source']] != session['root']:
            raise ValueError('The equipment draft contains changes outside the reviewed fields.')
        backups = ship_files.commit_roots(roots, expected, progress, preserve_invalid_utf8=True)
    session['hashes'] = ship_files.export_hashes(paths)
    session['original'] = roots[session['source']]
    session.pop('rack_transfers', None)
    session['dirty'] = False
    return backups
