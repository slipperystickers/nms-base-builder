"""Station-supported modular staff parts and save-format construction."""
from copy import deepcopy
import secrets
from . import ship_core as core

RESOURCE = 'MODELS/COMMON/WEAPONS/MULTITOOL/STAFFMULTITOOL.SCENE.MBIN'
# ActivatedDescriptorGroupID and English product names from the game's
# MODULARCUSTOMISATIONDATATABLE and localisation. The station skips group 4.
PARTS = {
    'head': (('STAFF_HEAD_1', 'Concentric Transducer'), ('STAFF_HEAD_2', 'Salvaged Aerator'),
             ('STAFF_HEAD_3', 'Havoc Coil'), ('STAFF_HEAD_5', 'Reclaimed Claw'),
             ('STAFF_HEAD_5A', 'Reclaimed Head'), ('STAFF_HEAD_6', 'Radiant Heart'),
             ('STAFF_HEAD_7', 'Runic Focus')),
    'core': (('STAFF_CORE_1', 'Atlantideum Chamber'), ('STAFF_CORE_2', 'Salvaged Battery'),
             ('STAFF_CORE_3', 'Havoc Core'), ('STAFF_CORE_5', 'Reclaimed Grip'),
             ('STAFF_CORE_6', 'Radiant Chamber'), ('STAFF_CORE_7', 'Runic Core')),
    'backbone': (('STAFF_POLE_1', 'Fibreglass Grip'), ('STAFF_POLE_2', 'Salvaged Shaft'),
                 ('STAFF_POLE_3', 'Havoc Lance'), ('STAFF_POLE_5', 'Recycled Pole'),
                 ('STAFF_POLE_6', 'Radiant Bore'), ('STAFF_POLE_7', 'Runic Beam')),
}
PALETTES = (('Paint','Primary'), ('Crystal','Primary'), ('Custom_Hands','Primary'),
            ('Custom_Hands','Alternative2'), ('Rock','Primary'))
DEFAULT_COLOURS = ((.62,.39,.17), (.20,.75,.89), (.48,.53,.54), (.20,.23,.26), (.42,.36,.32))


def model_name(tool):
    file = core.get(core.get(tool,'Resource',{}),'Filename','')
    return str(file).replace('\\','/').split('/')[-1].split('.')[0].lower()


def is_modular(tool):
    return model_name(tool) == 'staffmultitool'


def groups(tool):
    values = core.get(core.get(tool,'CustomisationData',{}),'DescriptorGroups',[])
    current = {str(v).lstrip('^') for v in values}
    return tuple(next((gid for gid, _ in options if gid in current), '') for options in PARTS.values())


def colours(custom):
    saved = {}
    for row in core.get(custom, 'Colours', []):
        palette = core.get(row, 'Palette', {})
        key = core.get(palette, 'Palette'), core.get(palette, 'ColourAlt')
        rgba = core.get(row, 'Colour', [])
        if len(rgba) >= 3 and core.get(palette, 'Index', -1) == -1:
            saved[key] = tuple(rgba[:3])
    return tuple(saved.get(key, default) for key,default in zip(PALETTES, DEFAULT_COLOURS))


def customise(existing, ids, changes):
    """Edit decoded customisation, preserving unrelated descriptors and palette data."""
    if len(ids) != 3 or any(gid not in dict(choices) for gid,choices in zip(ids,PARTS.values())):
        raise ValueError('Choose one station part for the head, core and backbone.')
    custom = deepcopy(existing)
    descriptors = custom.get('DescriptorGroups', [])
    prefix = ('STAFF_HEAD_', 'STAFF_CORE_', 'STAFF_POLE_')
    selected = [str(v).lstrip('^') for v in descriptors if str(v).lstrip('^').startswith(prefix)]
    if sorted(selected) != sorted(ids):
        other = [v for v in descriptors if not str(v).lstrip('^').startswith(prefix)]
        custom['DescriptorGroups'] = other + ['^'+gid for gid in ids]
    for index, rgb in changes.items():
        set_colour(custom, PALETTES[index], rgb)
    return custom


def palette_key(row):
    palette = row.get('Palette', {})
    if palette.get('Index', -1) == -1:
        return palette.get('Palette'), palette.get('ColourAlt')
    return None


def set_colour(custom, key, rgb):
    rows = custom.setdefault('Colours', [])
    matches = [row for row in rows if palette_key(row) == key]
    if not matches:
        row = {'Palette': {'Palette': key[0], 'ColourAlt': key[1], 'Index': -1}}
        rows.append(row)
        matches = [row]
    for row in matches:
        rgba = row.get('Colour', [])
        row['Colour'] = [*rgb, rgba[3] if len(rgba) > 3 else 1.0]


def new_staff(name='Voltaic Staff', grade='C'):
    """Construct a fresh starter staff using the owned multitool record format."""
    index = lambda x,y: {'X':x,'Y':y}
    slots = []
    for x,(identifier,amount) in enumerate((('LASER',200),('SCAN1',100),('SCANBINOC1',100))):
        slots.append(dict(Type={'InventoryType':'Technology'}, Id='^'+identifier,
                          Amount=amount,MaxAmount=amount,DamageFactor=0.,FullyInstalled=True,
                          AddedAutomatically=False,Index=index(x,0)))
    staff = dict(
        Layout={'Slots':10,'Seed':[True,'0x1'],'Level':1},
        Store=dict(Slots=slots, ValidSlotIndices=[index(x,y) for y in range(2) for x in range(5)],
                   Class={'InventoryClass':grade}, StackSizeGroup={'InventoryStackSizeGroup':'Default'},
                   BaseStatValues=[{'BaseStatID':'^WEAPON_'+key,'Value':value}
                                   for key,value in [('DAMAGE',10.),('MINING',5.),('SCAN',10.)]],
                   SpecialSlots=[], Width=10, Height=6, IsCool=False, Name='', Version=1, NumSlotsFromTech=0),
        ScreenData=dict(ScreenScale=.03, ScreenOffset=[.02,.12,-.1], ScreenRotation=[0.,1.,0.,1.919862]),
        Seed=[True, f'0x{(secrets.randbits(64) or 1):X}'],
        CustomisationData=customise(dict(PaletteID='^',Colours=[],TextureOptions=[],BoneScales=[],Scale=1.),
                                    [opts[0][0] for opts in PARTS.values()], {}),
        Name=name, IsLarge=True, PrimaryMode=5, SecondaryMode=0, UseLegacyColours=True,
        Resource=dict(Filename=RESOURCE, Seed=[False,'0x0'], ProceduralTexture={'Samplers':[]}, AltId=''))
    core.ensure_class_supercharges(staff['Store'], grade)
    return staff

