# Base Builder Extended (BBE)

[Base Builder Extended (BBE)](https://furiousfurby.com/bbe/) is a Blender add-on for building bases and customizing Corvettes in No Man’s Sky (NMS). FuriousFurby and community contributors extend DjMonkey’s original Base Builder with editable curves, Shape Studio, an expanded asset browser and save tools.

**BBE 18.3.9** runs on Windows x64. This release was tested in Blender
5.1.2, 5.2.0 LTS, 5.2.4 LTS, and 5.3.0.

[Download the latest release](https://github.com/slipperystickers/nms-base-builder/releases/latest) · [BBE tutorials](https://furiousfurby.com/bbe-tutorials/) · [18.3.9 screenshots and guide](docs/releases/18.3.9/guide.md)

## What’s new in 18.3.9

- Walk around your ship in Material Preview, switch views and take off with the jetpack.
- Build connected catwalks and preview freighter room openings.
- Adjust viewport opacity for individual parts, blanks and reference images.
- Return a populated shell to its editable blank and compare ranked equipment rolls.
- Reselect curve guides and keep mirrored rows in place when detaching and reconnecting.

[![Exploring Vespera on foot in Blender](docs/releases/18.3.9/images/walk.png)](docs/releases/18.3.9/guide.md)

## Previous release 18.3.8

- Pull or sculpt a surface of existing parts with **Surface Grid**. Choose automatic refinement or a fixed part count.
- Arrange **blank shapes**, merge them and sculpt the shell before choosing a building part.
- Layer colors and preview **Match Curve** on a hull. Reposition individual copies while they follow a curve.
- Review part scale before export and manage ship, exosuit and multi-tool equipment.

[![Surface Grid on a ringed planet built from No Man’s Sky panels](docs/releases/18.3.8/images/surface-grid.webp)](docs/releases/18.3.8/guide.md)

## Languages

BBE 18.2.49 adds Italian menus and feature guides. In Blender, open **Edit → Preferences → Interface → Language**, choose **Italiano**, and enable **Interface** and **Tooltips**. Click **?** in a BBE menu for its guide. The asset browser accepts Italian names, English names, and part IDs.

Per usare BBE in italiano, scegli **Italiano** nelle preferenze di traduzione di Blender e attiva **Interfaccia** e **Suggerimenti**. Premi **?** nel menu che stai usando per leggere la guida. Nel catalogo prova a cercare **pavimento di legno**.

Additional languages use UTF-8 message catalogues under the add-on’s `locales/` folder. Copy `it_IT.json` to a Blender locale name, translate the values, and preserve the English keys and fields in braces. Optional game part names go in `locales/parts/<locale>.json` keyed by ObjectID.

## Building and installation

Build bubble tube routes with nearby part icons, rotation controls and all eight
basic shapes. Add one new pathway at a time, redirect unused openings, and join
an elbow into the side of a straight with a T or draft +. Tube controls hide when
multiple parts are selected.

Closed sides no longer trigger false proximity warnings. Tube warnings stay
advisory so you can export and test your own designs in game. See
[release notes](release_notes.md) for details and validation limits.

Includes early Corvette warnings and reviewed keep-build repairs,
one-step export to a new ship slot, saved ship metadata, optional WASD navigation,
cockpit-order controls, restored Asset Browser layouts, faster export validation,
and opt-in diagnostic tickets. The Corvette picker closes after selection and
excludes freighters. The website diagnostic service is deployed and verified.

[Download the installer and read the release notes](https://github.com/slipperystickers/nms-base-builder/releases/latest).
Install the attached plugin ZIP through Blender's **Install from Disk**, then
restart Blender. Existing Detailed Proxy users receive missing or updated packs
automatically when Blender Online Access is enabled; no fresh install is needed.
Keep Blender open until the HD progress finishes. Only changed or missing
components download, and the previous compatible pack stays usable meanwhile.
Use Detailed Proxies > Retry Download if a transfer fails.

BBE includes Curve from Edges / Faces with hover previews, expanded
point-and-click snapping, a persistent Auto-Snap switch, interior cutaways,
connected hab doorways and corrected magnetic wall assemblies. See the release
notes for the complete list.

Recovery defaults to every 10 minutes, with an optional placement-count trigger.
The latest three consecutive recovery copies are kept without overwriting the
original project. The Recovery menu shows its countdown and backup status.
Version 18.1.79 also fixes group default-colour reset and checks for Charon Forge
before BBE activates. The two add-ons cannot run together; the activation prompt
lets users keep Charon or disable it and continue with BBE. Automatic update
checks remain opt-in. Keep the previous installer for rollback.

Version 18.1.80 resolves detailed-proxy texture paths before models enter the
scene, falls back to simple proxies when a shared project's detailed textures
are unavailable, and removes the hidden Asset Browser helper from the Outliner
after its window closes. The optional detailed-proxy pack is not required.

Version 18.1.81 keeps Ship Management available when existing Corvette links
are uncertain. Inventory, class, stats and hyperslot edits preserve those links
exactly; structural edits are locked only in affected contexts. Link Status
explains the issue locally without requiring users to upload their saves.

**Base Builder by DjMonkey. Extended by FuriousFurby.** Based on Kuma's 18.0.0
build; the original guides, Patreon, Discord and Steam Games links are preserved.


<p align="center" style="font-size:26px">
  <img src="https://raw.githubusercontent.com/djmonkeyuk/nms-base-builder/master/images/CommunityBadge.png" alt="No Mans Sky"  width="50%">
  <br />
A plugin for Blender to build bases in No Mans Sky.<br />
<span style="font-size:18">Community Discord: <a href="https://discord.gg/kpGVRKPn5W">https://discord.gg/kpGVRKPn5W</a></span>
</p>



<p align="center">
  <a href="#key-features">Key Features</a> ·
  <a href="#requirements">Requirements</a> ·
  <a href="#how-to-use">Guides</a> ·
  <a href="#credits">Credits & Support</a> ·
  <a href="#screenshots">Screenshots</a> ·
</p>

<a name="key-features"></a>
## Key Features

* Build bases for No Mans Sky using proxy representations for building parts.
* Translate, rotate and scale any base part to any position and any size!
* Define presets to build complex items quickly. Share or download presets online.
* Save and Load bases to disk (.json format).
* Import and Export back and forth from the game using the No Mans Sky Save Editor.
* Snapping features help with the placement of base parts. Similar to the snapping features in-game.
* A Power and Logic UI panel helps manage electricity and switches.
* An asset browser for searching and locating base parts.

<p align="center" style="font-size:26px">
<img src="https://djmonkey.uk/images/public/asset_browser.png" alt="No Mans Sky"  width="75%">
</p>


<a name="requirements"></a>
## Requirements

* Blender
    * https://www.blender.org
* [Latest Base Builder Extended release](https://github.com/slipperystickers/nms-base-builder/releases/latest)
* Optional external No Man’s Sky save editors
    * GoatFungus - https://github.com/goatfungus/NMSSaveEditor
    * NomNom - https://github.com/zencq/NomNom
    * NMSBaseJsonEditor - https://www.nexusmods.com/nomanssky/mods/3849

<br />


<a name="how-to-use"></a>

## Guides

Start with [BBE tutorials](https://furiousfurby.com/bbe-tutorials/) or the [18.3.8 feature guide](docs/releases/18.3.8/guide.md).

For the original Base Builder, see DjMonkey’s <a href="https://djmonkey.uk/no-mans-sky-base-builder-blender/guides/" target="_blank">official guide pages.</a>

<a href="https://djmonkey.uk/no-mans-sky-base-builder-blender/guides/" target="_blank"><img src="https://djmonkey.uk/images/public/blender_guide_screen_30.png" /></a>


## Preset Location

Presets are stored in your "**%USERPROFILE%\NoMansSkyBaseBuilder\presets**" directory.
These can be downloaded and shared with other people.

Visit the <a href="https://discord.gg/kpGVRKPn5W" target="_blank">Community Discord</a> where creators share their own prefabs!

## Technical Dependencies

Casual users may ignore this section. These Python dependencies are installed automatically on execution of the Asset Browser UI.

* PySide6


<a name="credits"></a>

## Credits & Support

FuriousFurby maintains [Base Builder Extended](https://furiousfurby.com/bbe/) with community contributions. DjMonkey created the [original Base Builder](https://github.com/djmonkeyuk/nms-base-builder). You can find DjMonkey here.

* Discord: <a href="https://discord.gg/kpGVRKPn5W">https://discord.gg/kpGVRKPn5W</a>
* Threads: <a href="https://www.threads.net/@djmonkeyuk" target="_blank">@djmonkeyuk</a>
* Twitter/X: <a href="https://www.x.com/djmonkeyuk" target="_blank">@djmonkeyuk</a>
* BlueSky: <a href="https://bsky.app/profile/djmonkeyuk.bsky.social" target="_blank">@djmonkeyuk.bsky.social</a>

## Play my Indie Game!

If you have enjoyed using my tools, consider playing my very own indie game! It is the best way you can support me!

> <i>'Tales from the Dancing Moon' is a life-sim RPG set in a parallel universe inspired by UK culture and fantasy novels. After the events of a shadow-beast invasion on a seaside town, complete villager quests and collect hidden diaries to understand your role in this mysterious character-driven story.</i>

There is a <a href="https://store.steampowered.com/app/1782420/Tales_from_The_Dancing_Moon/" target="_blank">FREE demo</a>. You would help me a lot by either wishlisting it, grabbing a copy, or even sharing it with your friends!

Click the image below to be taken to the Steam page!

<p align="center">
  <a href="https://store.steampowered.com/app/1782420/Tales_from_The_Dancing_Moon/" target="_blank"><img src="https://raw.githubusercontent.com/djmonkeyuk/nms-base-builder/master/images/SteamDemoBanner.png" alt="Tales from The Dancing Moon Steam Store Page" width="50%"></a>
</p>


<a name="screenshots"></a>
## Screenshots

<p align="center">
  <img src="https://raw.githubusercontent.com/djmonkeyuk/nms-base-builder/feature/blender2.8/images/blender_showcase.png" alt="NMS1" width="100%">
</p>
