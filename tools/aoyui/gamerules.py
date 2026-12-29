"""Astroneer game-rule definitions and read/write helpers.

Each rule points at one or more cooked assets and a property path
(``ExportName.PropName``). Values are read from the mod's staged asset when it
exists, otherwise from the extracted game content, and written through
AOYTrade's generic ``get``/``set`` (which handles int, float, byte and bool).

Rules with ``"store": "state"`` (the mission switches) have no single asset
property; their choice is kept in the workspace and applied to the game mode
blueprints when the mod is exported.
"""
import json
from pathlib import Path

import core

GAMERULE_STATE_FILE = ".aoy_gamerules.json"

DESIGN_ASTRO = "Astro/Content/Character/DesignAstro.uasset"
RESEARCH_MODULE = ("Astro/Content/Components_Large/ResearchModule/"
                   "ResearchModule_Tier2.uasset")

GAMERULES = [
    # ---- Printers & Research -------------------------------------------
    {
        "id": "SmallPrinterSpeed",
        "group": "Printers & Research",
        "label": "Small Printer Speed",
        "kind": "float",
        "min": 0.01,
        "max": 100.0,
        "help": "How fast the small printer finishes items. Vanilla is 1. "
                "Bigger is faster.",
        "targets": [
            ("Astro/Content/Components_Small/Printer_Breadboards_BASE.uasset",
             "Printer_GEN_VARIABLE.PrintSpeed"),
        ],
    },
    {
        "id": "MediumPrinterSpeed",
        "group": "Printers & Research",
        "label": "Medium Printer Speed",
        "kind": "float",
        "min": 0.001,
        "max": 100.0,
        "help": "How fast the medium printer finishes items. Vanilla is "
                "0.05. Bigger is faster.",
        "targets": [
            ("Astro/Content/Components_Medium/Printer_Breadboards_T2.uasset",
             "BreadboardPrinter_GEN_VARIABLE.PrintSpeedScalar"),
            ("Astro/Content/Components_Medium/"
             "Printer_Breadboards_T2_Starter.uasset",
             "BreadboardPrinter_GEN_VARIABLE.PrintSpeedScalar"),
        ],
    },
    {
        "id": "LargePrinterSpeed",
        "group": "Printers & Research",
        "label": "Large Printer Speed",
        "kind": "float",
        "min": 0.001,
        "max": 100.0,
        "help": "How fast the large printer finishes items. Vanilla is "
                "0.5. Bigger is faster.",
        "targets": [
            ("Astro/Content/Components_Large/Printer_Breadboards_T3.uasset",
             "BreadboardPrinter_GEN_VARIABLE.PrintSpeedScalar"),
        ],
    },
    {
        "id": "PrintWithoutPower",
        "group": "Printers & Research",
        "label": "Print Without Power",
        "kind": "bool",
        "help": "When on, a printer finishes the item it started even if its "
                "power runs out. Vanilla is off.",
        "targets": [
            ("Astro/Content/Components_Small/Printer_Breadboards_BASE.uasset",
             "Printer_GEN_VARIABLE.AllowPrintCompletionWithoutPower"),
        ],
    },
    {
        "id": "ResearchPowerNeeded",
        "group": "Printers & Research",
        "label": "Research Power Needed",
        "kind": "float",
        "min": 0.01,
        "max": 100.0,
        "help": "How much power the research module needs to run at full "
                "speed. Vanilla is 1.",
        "targets": [(RESEARCH_MODULE, "Research.ResearchPowerRequired")],
    },
    {
        "id": "ResearchMaxSpeed",
        "group": "Printers & Research",
        "label": "Research Max Speed",
        "kind": "float",
        "min": 0.01,
        "max": 100.0,
        "help": "The most research speed a well-powered research module can "
                "reach. Vanilla is 2.",
        "targets": [(RESEARCH_MODULE,
                     "Research.MaximumResearchRateMutliplier")],
    },
    {
        "id": "ResearchMaxPower",
        "group": "Printers & Research",
        "label": "Research Max Power",
        "kind": "float",
        "min": 0.01,
        "max": 100.0,
        "help": "How much extra power the research module can use before it "
                "stops speeding up. Vanilla is 2.",
        "targets": [(RESEARCH_MODULE,
                     "Research.MaximumResearchPowerMultiplier")],
    },
    {
        "id": "ResearchLostWithoutPower",
        "group": "Printers & Research",
        "label": "Research Lost Without Power",
        "kind": "bool",
        "help": "When on, the item being researched is destroyed if the power "
                "runs out. Vanilla is off.",
        "targets": [(RESEARCH_MODULE,
                     "Research.bDestroyActiveResearchSubjectsOnInterruption")],
    },

    # ---- Oxygen & Tethers ----------------------------------------------
    {
        "id": "OxygenTankCapacity",
        "group": "Oxygen & Tethers",
        "label": "Oxygen Tank Capacity",
        "kind": "float",
        "min": 0.1,
        "max": 1000.0,
        "help": "How much oxygen a small oxygen tank holds. Vanilla is 2.",
        "targets": [
            ("Astro/Content/Components_Small/Oxygen_Tank_Small.uasset",
             "Item.Capacity"),
        ],
    },
    {
        "id": "TetherPostRange",
        "group": "Oxygen & Tethers",
        "label": "Tether Post Range",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "How far a tether post reaches. Vanilla is 2500.",
        "targets": [
            ("Astro/Content/Components_Terrain/TetherPost.uasset",
             "Default__TetherPost_C.Tether Distance"),
        ],
    },
    {
        "id": "TetherLeash",
        "group": "Oxygen & Tethers",
        "label": "Tether Leash",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "How far an astronaut can get from a tether before oxygen "
                "stops. Vanilla is 2000.",
        "targets": [
            (DESIGN_ASTRO, "TetherAttach_GEN_VARIABLE.TetherAttachDistance"),
        ],
    },
    {
        "id": "SafeZoneRadius",
        "group": "Oxygen & Tethers",
        "label": "Safe Zone Radius",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "The radius of the safe zone around a shelter. Vanilla is "
                "250.",
        "targets": [
            (DESIGN_ASTRO, "Default__DesignAstro_C.SafeZoneRadius"),
        ],
    },

    # ---- Rovers & Trains -----------------------------------------------
    {
        "id": "RoverTrainCap",
        "group": "Rovers & Trains",
        "label": "Rover Train Cap",
        "kind": "int",
        "min": 0,
        "max": 9999,
        "help": "Maximum number of vehicles that can be linked in a rover "
                "train. The vanilla game allows 4.",
        "targets": [
            (f"Astro/Content/Vehicles/{name}.uasset",
             "VehicleSlot_GEN_VARIABLE.MaxConnectedVehicles")
            for name in ("RoverT1", "RoverT2", "RoverT2B", "Rover_Large",
                         "Rover_XL")
        ],
    },
    {
        "id": "EngineTrainCap",
        "group": "Rovers & Trains",
        "label": "Engine Train Cap",
        "kind": "int",
        "min": 0,
        "max": 255,
        "help": "Maximum number of cars a rail engine can pull. The vanilla "
                "game allows 6; the value is stored as a byte (max 255).",
        "targets": [
            ("Astro/Content/Vehicles/Rails/RailNetworkInstance.uasset",
             "Default__RailNetworkInstance_C.MaxCaravanLength"),
        ],
    },
    {
        "id": "RoverTrains",
        "group": "Rovers & Trains",
        "label": "Rover Trains",
        "kind": "bool",
        "help": "When on, rovers can be linked into trains. Vanilla is on "
                "(the medium rover starts with it off).",
        "targets": [
            ("Astro/Content/Vehicles/Rover_Base.uasset",
             "Default__Rover_Base_C.SupportsRoverTrains"),
            ("Astro/Content/Vehicles/RoverT2.uasset",
             "Default__RoverT2_C.SupportsRoverTrains"),
        ],
    },
    {
        "id": "RoverTowBoostCount",
        "group": "Rovers & Trains",
        "label": "Rover Tow Boost Count",
        "kind": "int",
        "min": 0,
        "max": 9999,
        "help": "How many towed vehicles get the rover's speed boost. "
                "Vanilla is 60 on most rovers.",
        "targets": [
            (f"Astro/Content/Vehicles/{name}.uasset",
             "PhysicsMovement_GEN_VARIABLE.MaxBoostedTowCount")
            for name in ("Rover_Base", "RoverT1", "RoverT2", "RoverT2B")
        ],
    },

    # ---- Tools & Shredder ----------------------------------------------
    {
        "id": "TerrainToolStrength",
        "group": "Tools & Shredder",
        "label": "Terrain Tool Power",
        "kind": "float",
        "min": 0.1,
        "max": 10000.0,
        "help": "How strong the terrain tool is. Vanilla is 50.",
        "targets": [
            (DESIGN_ASTRO, "Default__DesignAstro_C.MaxToolStrength"),
        ],
    },
    {
        "id": "TerrainToolSize",
        "group": "Tools & Shredder",
        "label": "Terrain Tool Size",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "The biggest brush size of the terrain tool. Vanilla is "
                "3000.",
        "targets": [
            (DESIGN_ASTRO, "Default__DesignAstro_C.MaxToolSize"),
        ],
    },
    {
        "id": "ShredderPowerTime",
        "group": "Tools & Shredder",
        "label": "Shredder Time",
        "kind": "float",
        "min": 0.1,
        "max": 1000.0,
        "help": "How long shredding takes per unit of power. Vanilla is 30 "
                "on the base shredder and 60 on the bigger ones.",
        "targets": [
            ("Astro/Content/Components_Large/Shredder/Shredder_Base.uasset",
             "ItemConverter_GEN_VARIABLE.MinPowerUnitProductionTime"),
            ("Astro/Content/Components_Medium/Shredder_T2.uasset",
             "ItemConverter_GEN_VARIABLE.MinPowerUnitProductionTime"),
            ("Astro/Content/Components_Large/Shredder/Shredder_T3.uasset",
             "ItemConverter_GEN_VARIABLE.MinPowerUnitProductionTime"),
            ("Astro/Content/Components_XL/Shredder_T4.uasset",
             "ItemConverter_GEN_VARIABLE.MinPowerUnitProductionTime"),
        ],
    },
    {
        "id": "ShredderLaunch",
        "group": "Tools & Shredder",
        "label": "Shredder Launch Force",
        "kind": "float",
        "min": 0.0,
        "max": 1000000.0,
        "help": "How hard the shredder throws what it makes. Vanilla is "
                "35000.",
        "targets": [
            ("Astro/Content/Components_Large/Shredder/Shredder_Base.uasset",
             "ItemConverter_GEN_VARIABLE.OutputItemEjectionForce"),
        ],
    },

    # ---- World & Fun ----------------------------------------------------
    {
        "id": "WindPowerThreshold",
        "group": "World & Fun",
        "label": "Wind Power Threshold",
        "kind": "float",
        "min": 0.0,
        "max": 100.0,
        "help": "How windy it must be before wind turbines start making "
                "power. Vanilla is 0.25.",
        "targets": [
            ("Astro/Content/Globals/AstroGameSingletonInstance.uasset",
             "Default__AstroGameSingletonInstance_C."
             "WindPowerActivationThreshold"),
        ],
    },

    # ---- Missions -------------------------------------------------------
    {
        "id": "MissionsEnabled",
        "group": "Missions",
        "label": "Missions On",
        "kind": "bool",
        "store": "state",
        "default": True,
        "help": "When off, missions are turned off in this mod's worlds. "
                "Vanilla is on.",
        "targets": [],
    },
    {
        "id": "MissionsInCreative",
        "group": "Missions",
        "label": "Missions In Creative",
        "kind": "bool",
        "store": "state",
        "default": True,
        "help": "When off, missions are turned off while creative mode is on. "
                "Vanilla is on.",
        "targets": [],
    },
]


def rule(rule_id: str) -> dict:
    for entry in GAMERULES:
        if entry["id"] == rule_id:
            return entry
    raise ValueError(f"Unknown gamerule: {rule_id}")


def _asset(workspace, rel: str) -> Path:
    """Staged (mod) asset when present, otherwise the extracted game asset."""
    try:
        staged = core.mod_game_asset(workspace, rel)
        if staged is not None and staged.is_file() and not staged.is_symlink():
            return staged
    except (FileNotFoundError, OSError, ValueError):
        pass
    return core.get_extracted_game_path() / rel


def _state_path(workspace) -> Path:
    return Path(workspace) / GAMERULE_STATE_FILE


def read_rule_state(workspace) -> dict:
    """The saved mission switches (only entries the user chose)."""
    try:
        data = json.loads(_state_path(workspace).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def mission_switches(workspace) -> tuple[bool, bool]:
    """(missions on, missions allowed in creative mode)."""
    data = read_rule_state(workspace)
    enabled = data.get("MissionsEnabled")
    creative = data.get("MissionsInCreative")
    return (True if enabled is None else bool(enabled),
            True if creative is None else bool(creative))


def _coerce(entry: dict, value):
    if entry["kind"] == "int":
        if "min" not in entry or "max" not in entry:
            raise ValueError(f"{entry['label']} needs a min and a max.")
        low, high = int(entry["min"]), int(entry["max"])
        return max(low, min(high, int(value)))
    if entry["kind"] == "float":
        number = float(value)
        if "min" in entry:
            number = max(float(entry["min"]), number)
        if "max" in entry:
            number = min(float(entry["max"]), number)
        return number
    return bool(value)


def read_gamerule(workspace, rule_id: str):
    entry = rule(rule_id)
    if entry.get("store") == "state":
        data = read_rule_state(workspace)
        value = data.get(rule_id)
        return entry.get("default", False) if value is None else bool(value)
    for rel, prop in entry["targets"]:
        path = _asset(workspace, rel)
        if not path.is_file():
            continue
        try:
            data = core._aoytrade_json("get", path, prop)
        except (OSError, ValueError):
            continue
        value = (data.get("node") or {}).get("value")
        if value is None:
            continue
        try:
            if entry["kind"] == "bool":
                return bool(value)
            if entry["kind"] == "float":
                return float(value)
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def set_gamerule(workspace, rule_id: str, value) -> list[str]:
    entry = rule(rule_id)
    value = _coerce(entry, value)
    if entry.get("store") == "state":
        data = read_rule_state(workspace)
        data[rule_id] = bool(value)
        try:
            _write_state(_state_path(workspace), data)
        except OSError:
            pass
        enabled, creative = mission_switches(workspace)
        return core.apply_mission_gamerules(workspace, enabled, creative)
    payload = json.dumps(value)
    touched: list[str] = []
    for rel, prop in entry["targets"]:
        core.stage_game_asset(workspace, rel)
        staged = core.mod_game_asset(workspace, rel)
        core._aoytrade_json("set", staged, prop, payload)
        touched.append(rel)
    return touched


def _write_state(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
