# Blood Echoes for macOS

[简体中文](README.zh-CN.md) · [Latest download](https://github.com/WiredThings/blood-echoes/releases/latest) · [User guide](docs/USER_GUIDE.md) · [Build from source](docs/release/BUILD-ARM64.md)

Blood Echoes runs your own copy of Bloodborne on Apple Silicon. This community fork combines the [optimized launcher](https://github.com/DiAvisoo/bbport-mac-optimized), bbport, shadPS4 and a native Metal renderer. It is unaffiliated with the game publisher.

## Install and play

**0.2.65 requires Apple Silicon and macOS 27 or later.** The default FEX runtime translates game code on your Mac. The launcher, CPU host and separate Metal renderer run as ARM64 processes without Rosetta. For macOS 26, keep [0.2.51](https://github.com/WiredThings/blood-echoes/releases/tag/v0.2.51) and its Rosetta setup.

Provide your own decrypted game folder with update **1.09** merged. The ZIP includes Python and the runtime libraries. Install the Metal Toolchain in Xcode for local Metal compilation. The optional bbcpu backend in the ZIP expects a full Xcode installation at `/Applications/Xcode.app`. Start with FEX.

1. Download the **macOS.zip** installation package from [Latest Release](https://github.com/WiredThings/blood-echoes/releases/latest).
2. Extract it and move **Blood Echoes.app** into Applications. Quit the old app before replacing it.
3. Select the merged game folder containing `eboot.bin`, `sce_sys` and `dvdroot_ps4`.
   Select the full installation, rather than the separate `CUSA…-patch` update folder.
4. Choose launcher/game language, output resolution and fullscreen mode, then press **Play** (⌘R).
   Open **Settings → Graphics** for MetalFX and effects. Frame rate is on **Common**. Optimization controls are under **Settings → Metal**.

The app is ad-hoc signed, not Apple-notarized. If macOS blocks it, use the app-specific
**Open Anyway** option in System Settings → Privacy & Security. See the
[guide](docs/USER_GUIDE.md) for merging updates, controls, save locations and troubleshooting.

## Prepare the game folder

The supported runtime is built for **CUSA03173 with update 1.09**. Unlike an emulator
that mounts the base game and update separately, this launcher needs one **complete merged
folder**. A PKG, an encrypted dump, or the update folder alone is not enough.

1. Prepare your own decrypted base-game and matching 1.09 update dumps. If an extraction
   contains an `app0` wrapper, use the folder *inside* it that contains `eboot.bin`.
2. Copy the complete base game into a **new directory**, then overlay the **contents** of
   the update onto it. Merge subdirectories, overwrite matching files and keep files only
   present in the base. This includes the update's `eboot.bin`, `sce_sys/param.sfo`,
   `sce_module` and `dvdroot_ps4` contents. Do not nest `CUSA03173-patch` inside the base.
3. Select the resulting directory in **Game folder**. Its name is arbitrary; its structure
   should be:

```text
CUSA03173-1.09/          ← select this directory
├── eboot.bin           ← from update 1.09
├── sce_sys/
│   └── param.sfo       ← APP_VER = 01.09
├── sce_module/
│   └── libc.prx
└── dvdroot_ps4/
    ├── menu/
    ├── msg/
    ├── map/
    ├── shader/
    └── …               ← keep all other base/update resources
```

For example, on macOS, adjust these three paths to match your extracted folders, then run:

```sh
GAME_BASE="$HOME/Downloads/shadps4-game/CUSA03173"
GAME_UPDATE="$HOME/Downloads/shadps4-game/CUSA03173-patch"
GAME_MERGED="$HOME/Downloads/shadps4-game/CUSA03173-1.09"

mkdir "$GAME_MERGED" && \
  rsync -aL "$GAME_BASE/" "$GAME_MERGED/" && \
  rsync -aL "$GAME_UPDATE/" "$GAME_MERGED/"
```

Use a **new, nonexistent** destination; the commands stop if it already exists. They leave
the two source folders untouched, overlay without `--delete`, and materialize linked files
(`-L`) into the copy. Allow space for a complete second installation. The trailing `/` means
copy the directory's contents. With Finder, merge subfolders rather than replacing an entire
base resource directory with the smaller update directory.

Select neither the parent holding both dumps nor `dvdroot_ps4` itself. Keep `menu` inside
`dvdroot_ps4`; do not move it to the game root. For ultrawide UI management, `dvdroot_ps4`
and `dvdroot_ps4/menu` must be real directories, not symbolic links. `missing folder or
unsupported link: menu` means that directory is absent or linked, often because only the
update was selected or subfolders were replaced instead of merged.

Seeing **01.09** alone is insufficient: the startup check also verifies the loaded executable
image and tests shader extraction. A 1.09 `param.sfo` alongside a 1.00 `eboot.bin` is invalid;
renaming a folder or editing metadata cannot repair it. This app does not supply game files,
updates or Chinese text/font assets. See the [guide](docs/USER_GUIDE.md#prepare-the-game-folder)
for game-file checks and [Chinese support](#chinese-game-text-and-community-patches).

## What happens on launch

First launch prepares local FEX code and Metal libraries. Leave the launcher open between games for history recovery, FEX maintenance and incremental pipeline work. Play has priority. Changed or missing entries may be rebuilt and new scenes can still stutter. Neither game code nor caches are shipped. See the [release notes](docs/release/0.2.65.md).

## Chinese game text and community patches

Select **Game language → 简体中文 / 繁體中文**. A **Chinese text** selector then appears:

- **Official Chinese (region unlock)**: uses the game’s built-in Chinese without any external font pack and
  automatically applies **Unlock Game Region**, credited to **Lance McDonald (manfightdragon)
  and Kyo**. The patch existed upstream; this fork connects it to language selection.
- **Community retranslation**: import the matching **GOTY zh-cn / zh-tw** ZIP or extracted folder
  from [Supuritto's Bloodborne Chinese Retranslation](https://www.nexusmods.com/bloodborne/mods/146?tab=files).
  These GOTY packages replace English text/fonts and work around the western **CUSA03173**
  language restriction. The launcher runs the English US slot while preserving your Chinese
  selection. Chinese variants and imported packages are stored independently. This is a separate
  retranslation from the native Chinese in CUSA01363/CUSA03023; choose according to text preference.

Both modes apply on the next game launch; voice audio is unchanged. Original game files are
preserved through a per-launch overlay. Community translation overrides English text/font mods
in that overlay, even if the general Mods switch is off. Switch to official or another language
to stop applying it. Importing alone does not enable it.

**No translation pack, Chinese game data or fonts are redistributed.** Download the author's
GOTY package separately; a Nexus account may be required. The launcher checks its six English
assets before launch and blocks missing, corrupt or mismatched packages. Official mode uses the game’s built-in Chinese and requires no external font pack.

Other bundled frame-rate, resolution, effect and debug patches keep the authors recorded in
[`patches/Bloodborne.xml`](patches/Bloodborne.xml). Optional ultrawide UI packs and debug fonts
must be obtained separately. Details: [languages](docs/USER_GUIDE.md#launcher-and-game-languages)
and [patch credits](docs/THIRD_PARTY_CHANGES.md#game-language-and-community-patches).

## Settings and performance

- **Resolution** is the output size. **Settings → Graphics → Upscaler → Preset** controls MetalFX input size;
  the launcher displays the actual scene-render resolution. MetalFX is temporal, and Native AA is 1:1.
- Supported native-host packages have 36 Metal controls: **22 ON / 14 optional experiments OFF** (35 / 21 ON without the native host). Saved explicit
  choices are retained. Object-motion vectors and experimental occlusion culling have separate controls.
- The original five optional experiments are cross-chunk snapshot reuse, fragment-parameter specialization,
  compute-based small writes, relaxed math and binary pipeline-archive persistence. Their benefits
  remain uncertain, and some have measured memory costs. Six restored alternatives cover native
  clear batching, overlay merging, native fill, residency memoization, identical copy stores and
  in-pass small writes. They remain OFF even where correctness passed; earlier M4 comparisons
  did not establish a gain. These controls ship in 0.2.48. See [control evidence](docs/release/METAL-OPTIMIZATION-CONTROLS.md).
  The depth/stencil layout continuation added in 0.2.49 is experimental OFF: matching attachment
  descriptors alone do not prove feedback/query safety, and the M4 comparison does not establish a gain.
- This fork's local validation focuses on a **base M4 Mac mini, 10-core GPU, 16 GB RAM**.
  Frame rate depends on scene, render size, effects and cache warmth. **60 FPS is not guaranteed.**
  Earlier fixed-scene results and memory tradeoffs are documented in [changes and measurements](docs/THIRD_PARTY_CHANGES.md#measurements-and-limits).

Optimizations preserve the selected resolution/effects and valid cache capacities. Some features
have their own cost, including velocity textures and optional pipeline archives; memory budgeting
is not a hard process-RAM limit. First visits can still stutter during asset loading or shader/pipeline
compilation.

## Experimental online play

Version 0.2.65 includes an opt-in **Online** section for The Hunter’s Dream, using
an optional bbnet module on the Metal backend. Website/device sign-in, the in-game server
announcement and chalice **search → join** were exercised with an isolated client. Message
write/list/delete was exercised in game; a second client has not verified delivery. Direct
glyph lookup, co-op and invasions are not yet validated. Online defaults OFF. Online and offline share game saves; old checkpoints are archived and replaced with a fresh baseline before online play. F2 saves in either mode; F3 always restarts offline and stays offline until explicitly re-enabled. The launcher includes a save manager, click-to-copy device codes. See [setup, backups and test boundaries](docs/ONLINE.md).

## Controls, saves and updates

**F1** settings · **F2** quicksave · **F3** quickload; click the launcher's shortcut labels to remap.
Quicksave is optional and restores a disk-save checkpoint with a game restart, rather than a
full memory save state. [Default keyboard mappings and save paths](docs/USER_GUIDE.md#controls-and-quicksave).

Saves and settings live outside the app, so replacing the complete app preserves them.
The default save root is `~/Library/Application Support/bbport/user`; existing bbport installations
share it. Choose a copied save folder for isolated trials.

Save Manager separates live normal saves and active checkpoints from backup history, with folder, backup and verified-export actions. See [Save Manager](docs/USER_GUIDE.md#save-manager).

## Build from source

Use the [ARM64 build guide](docs/release/BUILD-ARM64.md). The release source archive and a plain clone include the renderer, both CPU source trees and the online module. No recursive submodule checkout, installed app or game files are required. External development packages are listed in the guide.

## Source, credits and distribution

- [Source retrieval, pinned dependencies and building](docs/release/SOURCE.md)
- [Full branch changes and third-party attribution](docs/THIRD_PARTY_CHANGES.md)
- [0.2.65 release notes](docs/release/0.2.65.md) · [Report a problem](https://github.com/WiredThings/blood-echoes/issues)

Built on **DiAvisoo's optimized launcher, bmy/bbport-mac, deadinside28's bbport, shadPS4,
Huax-1839, IFreemz, Awakenchan, Wooloomooloo2/Mark Hall**, and the component contributors.
See the provenance table, [LICENSE](LICENSE), source-file notices and bundled third-party licenses.
The Hunter's Mark launcher artwork is credited [separately](launcher-macos/Sources/BBLauncher/Resources/Artwork/ATTRIBUTION.txt).

Public assets contain **no game executable/data, saves, shader caches, downloaded mods, World Warper,
QA apps, private route recordings or local sampling artifacts**. The credited Hunter's Mark and normalized game-cover application icons are intentional artwork
assets. The game uses the same cover before window initialization and during restart, and still
reads the player's game-folder cover for its runtime icon. See the [game-icon attribution](tools/macos/resources/ATTRIBUTION.txt).
Historical upstream notes are preserved in [UPSTREAM-README](docs/UPSTREAM-README.md) and Git history.

Blood Echoes was previously named Bloodborne Optimized. The app and repository names
changed; bundle identifiers, preferences and existing save/data paths are retained.
No migration is required.

Save history uses 3 previous checkpoints, 3 pre-F3 copies and 5 automatic archives, with manual/pinned protection. Optional iCloud Drive sync transfers only latest normal saves and requires a choice for concurrent progress. See [Save Manager](docs/USER_GUIDE.md#save-manager) and [sync format](docs/SAVE_SYNC.md).
