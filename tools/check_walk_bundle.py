"""Guard the public Blender extension against incomplete Walk or curve updates."""
from pathlib import Path
import sys
import tomllib
from zipfile import ZipFile

ADDON = Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder'
HANGAR = {'hangar.py', 'hangar_avatar.py', 'hangar_motion.py'}
MODULES = """
__init__ curve_assembly curve_bind curve_links curve_reconnect curve_studio curve_tools
duplication_tools repeat_removal tools/build_tool_operators utils/curve utils/curve_utils
workspace_controls curve_follow preview_changes character_references suit_finish
wasd_navigation viewport_cutaway walk_appearance walk_around walk_avatar walk_controls
walk_cycles walk_hud walk_motion walk_playback walk_tracks walk_world pilot_math/skinning
""".split()
PRESETS = 'ASTRO_ARMOURED ASTRO_DEFAULT BUI_DEFAULT FOURTH_DEFAULT GEK_DEFAULT KORVAX_DEFAULT VYKEEN_DEFAULT'.split()


def required_files():
    manifest = tomllib.loads((ADDON / 'blender_manifest.toml').read_text('utf8'))
    excluded = manifest['build']['paths_exclude_pattern']
    for name in HANGAR:
        if '/' + name not in excluded:
            raise ValueError(f'Development module must stay out of public builds: {name}')
    files = {'blender_manifest.toml', 'resources/character_references/manifest.json'}
    files.update(name + '.py' for name in MODULES)
    files.update(p.relative_to(ADDON).as_posix() for p in (ADDON / 'pilot_math').glob('*.py'))
    files.update(w.removeprefix('./') for w in manifest['wheels'])
    files.add('qt_runtime.py')
    for wheel in ('pyside6_essentials', 'shiboken6'):
        (path,) = (ADDON / 'wheels').glob(wheel + '-*.whl')
        files.add('wheels/' + path.name)
    for race in PRESETS:
        files.add(f'resources/pilot_references/{race}.skin.npz')
        files.add(f'resources/walk_skins/{race}.npz')
    return sorted(files)


def check(archive=None):
    files = required_files()
    for name in files:
        path = ADDON / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'Missing BBE dependency: {name}')
    if archive:
        with ZipFile(archive) as bundle:
            names = set(bundle.namelist())
            unexpected = HANGAR.intersection(names)
            if unexpected:
                raise ValueError(f'Unexpected development files: {sorted(unexpected)}')
            for name in files:
                if name not in names:
                    raise ValueError(f'Missing from extension: {name}')
                # Blender can rewrite manifest metadata for per-platform builds.
                if name != 'blender_manifest.toml' and bundle.read(name) != (ADDON / name).read_bytes():
                    raise ValueError(f'Outdated or damaged extension file: {name}')
    print(f'Checked {len(files)} Walk and curve dependencies in {archive or ADDON}')


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    if len(args) > 1:
        raise ValueError('Expected one BBE extension archive')
    check(*args)
