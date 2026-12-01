# ASTRObjectify (AOY)

> **A note from the author — sorry.**
> This project (code, UI, and docs) was written almost entirely by **OpenCode**, the awesome
> AI coding agent I worked with. I directed it and tested it, but I did not hand-write the
> implementation, so it may contain mistakes, awkward choices, or things I don't fully
> understand. Please don't treat it as a polished, professionally built tool — read it before
> you trust it, back up your mods and game files, and apologies in advance for anything rough.
> Bug reports and fixes are very welcome. (The agent did a great job; any rough edges are on
> me for steering it.)

A cross-platform mod manager for **Astroneer**, with a built-in recipe (trade table) editor.
All trade-table read/write is handled by UAssetAPI through a small C# helper (`tools/AOYTrade`);
no raw-byte parsing.

## Install

### Windows
1. Open `Installers/`
2. Double-click `WINDOWS.bat`

### Linux
1. Open `Installers/`
2. In a terminal there, run `chmod +x ./LINUX.sh`
3. Run `./LINUX.sh`

The installer downloads and stages everything it needs into `local/` (Python, PySide6,
.NET/CAS, repak/unpak, the UEAssetToolkit plugins, and the AOYTrade UAssetAPI helper).
Unreal Engine 4.27 is optional and only needed for advanced asset cooking, not trade mods.

## Run
Run `py interface.py` from the project folder (the old `Run-AOY.bat` no longer exists).

> WARNING: features will not work if install/setup fails. If something breaks, re-run the installer.

## Main menu
- **Create New Mod** — makes a fresh workspace to start modmaking.
- **Edit Existing Mod** — open a workspace you've already made.
- **Import Mod** — pull a `.pak` back into the Workspace editor if you lost yours, or want to edit someone else's.
- **About** / **Exit** — standard.

The most recently edited mod shows in the bottom-right corner (**Quick-Edit**).

Exported mods land in `Workspaces\NAME\versions\`.

## Editing recipes
Open **Registry ▸ Recipes ▸ Trade Platform**. You can add/remove sections and rows, and
edit item values. Only the game's three trade categories (Scrap, Astronium, Fault Finder)
are shown; extra rows are fine, but the game doesn't support new categories.

Open **Registry ▸ Recipes ▸ Printers** to edit what each of the four printers
(Backpack, Small/T1, Medium/T2, Large/T3) can build:

- Each printer is a row on the left; its craftable items are rows on the right. Use
  **Edit** on a row to change its `ConstructionRecipe` ingredients (counts, add/remove).
  Recipe edits stage the item's `ItemType` asset into the mod, like the trade editor.
- **+ Add Item** puts a vanilla craftable into the printer. This is written to the mod's
  `metadata.json` under `integrator.item_list_entries` (the documented mod-integrator
  route), so no base printer asset is edited. Rows added this way show an **✕** button to
  remove them again; vanilla rows can't be removed because the integrator only adds items.

Printer keys used in `metadata.json`:
`/Game/Items/BackpackRail`, `/Game/Components_Small/Printer_Breadboards_T1`,
`/Game/Components_Medium/Printer_Breadboards_T2`, `/Game/Components_Large/Printer_Breadboards_T3`
(each with `"PrinterComponent.Blueprints"`).

## Issues / support
Contact **jamee6232** on Discord, or email **clennersupport@gmail.com**.