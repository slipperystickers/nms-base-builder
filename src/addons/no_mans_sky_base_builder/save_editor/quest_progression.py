"""Selected save-context unlocks from the native NMS build 27085133 tables.

MISSIONTABLE, NPCBUILDERSMISSIONTABLE and WATERMISSIONTABLE FinalStageVersions give the
terminal progress for each mission version. Named rewards and teachable tech
conditions identify the persistent knowledge. Inventory loot, ongoing NPC
interactions, repeatable missions and story choices are outside these edits.
"""

PURPLE_TECH = {'KnownTech': ('HDRIVEBOOST4',)}
AUTOPHAGE_TECH = {'KnownTech': ('UT_BUI_SCAN', 'UT_BUI_SCAN2')}

# Build 27085133 writes MissionVersion 42. FinalStageVersions is the game's
# historical migration table and stops at 41 in this build.
LAST_REVIEWED_VERSION = 42

# A tuple target gives (first mission version, terminal progress) transitions.
RULES = {
    'PURPLE_SYSTEMS': dict(
        name='Purple star system access', category='Travel access',
        note='Reveal purple systems and learn the Atlantid Drive blueprint. Install the drive on your ship to warp there.',
        flag='HasDiscoveredPurpleSystems', knowledge=PURPLE_TECH),
    'PORTAL_GLYPHS': dict(
        name='All 16 portal glyphs', category='Travel access',
        note='Learn every portal address glyph in this save context.', glyphs=True),
    'BUILDERS_KNOWN': dict(
        name='Autophage discovery', category='Faction access',
        note='Discover the Autophage and learn both Autophage scanning technologies.',
        flag='BuildersKnown', knowledge=AUTOPHAGE_TECH),
    'PURPM': dict(
        name='In Stellar Multitudes', category='Quest completion',
        note='Complete the story records, unlock purple systems and learn the starship and freighter drive upgrades and quest recipes. Story choices and inventory stay as they are.',
        versions=(30, LAST_REVIEWED_VERSION), flag='HasDiscoveredPurpleSystems',
        knowledge={'KnownTech': ('HDRIVEBOOST4','F_HACCESS4'), 'KnownProducts': ('PURPM_PACKET','PURPM_MIRROR')},
        missions={'PURPM_BOAT': 5, 'PURPM1': 27, 'PURPM2': ((30,20),(31,21),(34,24),(35,23)),
                  'PURPM3': ((30,64),(35,72))}),
    'ROBOMISS': dict(
        name='They Who Returned', category='Quest completion',
        note='Complete the Autophage story records, discover the faction and learn both scanning technologies. Staff assembly and story choices stay with the player.',
        versions=(26, LAST_REVIEWED_VERSION), flag='BuildersKnown', knowledge=AUTOPHAGE_TECH,
        missions={'ROBOMISS_BOAT': 1, 'ROBOMISS_0': 6, 'ROBOMISS_1': 22, 'ROBOMISS_1A': 4,
                  'ROBOMISS_2': ((26,58),(32,62)), 'ROBOMISS_3_NADA': 47,
                  'ROBOMISS_3_BUI': ((26,66),(29,69)), 'ROBOMISS_4': 44}),
    'WATERSTORY': dict(
        name='Dreams of the Deep', category='Quest completion',
        note='Complete five story chapters and learn the submarine, underwater base blueprints, sonar and diving helmet.',
        versions=(6, LAST_REVIEWED_VERSION),
        knowledge={'KnownProducts': ('GARAGE_SUB','WATERBUBBLE','SUBFUEL','MIRROR','PANEL_GLASS',
                                     'MOONPOOL','CORRIDOR_WATER','CORRIDORL_WATER','CORRIDORT_WATER',
                                     'CORRIDORX_WATER','CORRIDORV_WATER','BUILDDOOR_WATER',
                                     'MAINROOMCUBE_W','MAINROOM_WATER'),
                   'KnownTech': ('SUB_BINOCS',), 'KnownSpecials': ('SPEC_DIVEHELMET',)},
        missions={'WATERSTORY1': ((6,7),(8,8),(10,9),(22,11)), 'WATERSTORY2': ((6,11),(22,12)),
                  'WATERSTORY3': ((6,8),(8,11),(22,12)), 'WATERSTORY4': ((6,4),(8,7),(22,8)),
                  'WATERSTORY5': ((6,24),(8,34),(22,38))}),
}

# NPCWorkers is indexed by the game's GcNPCHabitationType enum. Each quest
# includes a recruit-worker reward. Finishing it requires the real recruit
# already present so the save keeps its generated NPC, base location and seed.
SPECIALISTS = (
    ('OVERSEER', 'Expanding the Base', 2, 'Overseer',
     (6,7,10,13,16,10,12,11,10,12),
     {'KnownProducts': ('NPCBUILDERTERM','FARMPROD3','NPCSCIENCETERM','NPCWEAPONTERM',
                        'NPCFARMTERM','BUILDTERMINAL','NPCVEHICLETERM',
                        *(f'CONTAINER{i}' for i in range(1,10)))},
     'Learn specialist terminals, storage containers and the trade terminal.'),
    ('SCIENTIST', 'Scientific Research', 4, 'Scientist',
     (((30,12),(34,13)),11,14,10,11,9,9,17,10),
     {'KnownProducts': ('FARMPROD1','FARMPROD2','BUILD_REFINER3','MICROCHIP','BUILDBEACON',
                        'FARMPROD8','BUILDGASHARVEST','BUILDHARVESTER','FARMPROD6',
                        'FARMPROD5','FARMPROD9','POWERCELL')},
     'Learn the refiner, harvesting equipment, beacon and crafting recipes.'),
    ('FARMER', 'Agricultural Research', 1, 'Farmer',
     (13,9,9,9,9,9,9,9,9,10),
     {'KnownProducts': ('PLANTER','PLANTERMEGA','POOPPLANT','SNOWPLANT','SCORCHEDPLANT',
                        'TOXICPLANT','RADIOPLANT','GRAVPLANT','PEARLPLANT','SACVENOMPLANT',
                        'BARRENPLANT','LUSHPLANT','CREATUREPLANT')},
     'Learn hydroponic trays and crop blueprints.'),
    ('WEAPGUY', 'Weapons Research', 0, 'Armourer',
     (12,12,13,9,12,9,16),
     {'KnownProducts': ('SHIPCHARGE','GRENFUEL1')},
     'Learn the two fixed crafting recipes. Random rewards are skipped.'),
    ('EXOTUT', 'Exocraft Technician', 3, 'Exocraft Technician',
     (11,10,11,10,20,11,9,11,11,18,9,11,10),
     {'KnownProducts': ('GARAGE_M','GARAGE_S','GARAGE_L'),
      'KnownTech': ('VEHICLE_SCAN','VEHICLE_GUN','VEHICLE_BOOST','VEHICLE_LASER',
                    'VEHICLE_SCAN1','VEHICLE_LASER1','VEHICLE_SCAN2')},
     'Learn three geobays and seven exocraft technology blueprints.'),
)

for prefix, title, worker_index, role, stages, knowledge, rewards in SPECIALISTS:
    RULES[prefix] = dict(name=title, category='Base specialist quests', versions=(30, LAST_REVIEWED_VERSION),
                         worker=(worker_index, role), knowledge=knowledge,
                         final_chapter=f'{prefix}{len(stages)}', follow_up=f'{prefix}_LOOP',
                         missions={f'{prefix}{i}':stage for i,stage in enumerate(stages,1)},
                         note=f'Complete {len(stages)} chapters for your hired {role}. {rewards}')


def catalogue_rows():
    return [dict(id=identifier, kind='Progression', unlock_field='Progression',
                 name=rule['name'], category=rule['category'], scope_note=rule['note'])
            for identifier, rule in RULES.items()]
