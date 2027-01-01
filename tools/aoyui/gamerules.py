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
        "help": "How fast the Small Printer makes things. Bigger is "
                "faster.",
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
        "help": "How fast the Medium Printer makes things. Bigger is "
                "faster.",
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
        "help": "How fast the Large Printer makes things. Bigger is "
                "faster.",
        "targets": [
            ("Astro/Content/Components_Large/Printer_Breadboards_T3.uasset",
             "BreadboardPrinter_GEN_VARIABLE.PrintSpeedScalar"),
        ],
    },
    {
        "id": "PrintWithoutPower",
        "group": "Printers & Research",
        "label": "Finish Printing Without Power",
        "kind": "bool",
        "help": "On: a printer finishes what it started even if the "
                "power runs out.",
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
        "help": "How much power researching takes to run at full speed.",
        "targets": [(RESEARCH_MODULE, "Research.ResearchPowerRequired")],
    },
    {
        "id": "ResearchMaxPower",
        "group": "Printers & Research",
        "label": "Most Research Power",
        "kind": "float",
        "min": 0.01,
        "max": 100.0,
        "help": "How much extra power can speed up research. Bigger "
                "means it can go faster.",
        "targets": [(RESEARCH_MODULE,
                     "Research.MaximumResearchPowerMultiplier")],
    },
    {
        "id": "ResearchLostWithoutPower",
        "group": "Printers & Research",
        "label": "Lose Research When Power Runs Out",
        "kind": "bool",
        "help": "On: the item you are researching is destroyed if the "
                "power runs out.",
        "targets": [(RESEARCH_MODULE,
                     "Research.bDestroyActiveResearchSubjectsOnInterruption")],
    },

    # ---- Oxygen & Tethers ----------------------------------------------
    {
        "id": "OxygenTankCapacity",
        "group": "Oxygen & Tethers",
        "label": "Oxygen Tank Size",
        "kind": "float",
        "min": 0.1,
        "max": 1000.0,
        "help": "How much oxygen a small oxygen tank holds.",
        "targets": [
            ("Astro/Content/Components_Small/Oxygen_Tank_Small.uasset",
             "Item.Capacity"),
        ],
    },
    {
        "id": "TetherPostRange",
        "group": "Oxygen & Tethers",
        "label": "Tether Distance",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "How far apart two tethers can be and still connect.",
        "targets": [
            ("Astro/Content/Components_Terrain/TetherPost.uasset",
             "Default__TetherPost_C.Tether Distance"),
        ],
    },
    {
        "id": "TetherLeash",
        "group": "Oxygen & Tethers",
        "label": "How Far You Reach a Tether",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "How far you can walk from a tether and still get "
                "oxygen.",
        "targets": [
            (DESIGN_ASTRO, "TetherAttach_GEN_VARIABLE.TetherAttachDistance"),
        ],
    },
    {
        "id": "SafeZoneRadius",
        "group": "Oxygen & Tethers",
        "label": "Shelter Safe Zone Size",
        "kind": "float",
        "min": 1.0,
        "max": 100000.0,
        "help": "How big the safe area around a shelter is.",
        "targets": [
            (DESIGN_ASTRO, "Default__DesignAstro_C.SafeZoneRadius"),
        ],
    },

    # ---- Rovers & Trains -----------------------------------------------
    {
        "id": "RoverTrainCap",
        "group": "Rovers & Trains",
        "label": "Most Rovers in a Train",
        "kind": "int",
        "min": 0,
        "max": 9999,
        "help": "How many rovers can be linked together.",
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
        "label": "Most Cars on a Train",
        "kind": "int",
        "min": 0,
        "max": 255,
        "help": "How many cars a rail engine can pull.",
        "targets": [
            ("Astro/Content/Vehicles/Rails/RailNetworkInstance.uasset",
             "Default__RailNetworkInstance_C.MaxCaravanLength"),
        ],
    },
    {
        "id": "RoverTrains",
        "group": "Rovers & Trains",
        "label": "Rovers Can Link Up",
        "kind": "bool",
        "help": "On: rovers can be linked together into a train.",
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
        "label": "Boosted Towed Rovers",
        "kind": "int",
        "min": 0,
        "max": 9999,
        "help": "How many towed rovers get the front rover's speed "
                "boost.",
        "targets": [
            (f"Astro/Content/Vehicles/{name}.uasset",
             "PhysicsMovement_GEN_VARIABLE.MaxBoostedTowCount")
            for name in ("Rover_Base", "RoverT1", "RoverT2", "RoverT2B")
        ],
    },

    # ---- Tools & Shredder ----------------------------------------------
    {
        "id": "ShredderPowerTime",
        "group": "Tools & Shredder",
        "label": "Shredding Time",
        "kind": "float",
        "min": 0.1,
        "max": 1000.0,
        "help": "How long shredding takes. Smaller is faster.",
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
        "label": "Shredder Throw Strength",
        "kind": "float",
        "min": 0.0,
        "max": 1000000.0,
        "help": "How hard the shredder throws out what it makes.",
        "targets": [
            ("Astro/Content/Components_Large/Shredder/Shredder_Base.uasset",
             "ItemConverter_GEN_VARIABLE.OutputItemEjectionForce"),
        ],
    },

    # ---- World & Fun ----------------------------------------------------
    {
        "id": "WindPowerThreshold",
        "group": "World & Fun",
        "label": "Wind Needed for Turbines",
        "kind": "float",
        "min": 0.0,
        "max": 100.0,
        "help": "How windy it must be before wind turbines make power. "
                "Smaller means they work more often.",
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
        "help": "Off: there are no missions in worlds that use this "
                "mod.",
        "targets": [],
    },
    {
        "id": "MissionsInCreative",
        "group": "Missions",
        "label": "Missions in Creative",
        "kind": "bool",
        "store": "state",
        "default": False,
        "help": "On: you still get missions in creative mode.",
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
            False if creative is None else bool(creative))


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


def _read(path: Path, prop: str, kind: str):
    """One value from a game file, or None when it can't be read."""
    if not path.is_file():
        return None
    try:
        value = (core._aoytrade_json("get", path, prop).get("node")
                 or {}).get("value")
        if value is None:
            return None
        if kind == "bool":
            # The helper answers with the word, and bool("False") is True.
            return str(value).strip().casefold() in ("true", "1")
        return float(value) if kind == "float" else int(float(value))
    except (OSError, ValueError, TypeError):
        return None


def read_gamerule(workspace, rule_id: str):
    entry = rule(rule_id)
    if entry.get("store") == "state":
        data = read_rule_state(workspace)
        value = data.get(rule_id)
        return entry.get("default", False) if value is None else bool(value)
    for rel, prop in entry["targets"]:
        value = _read(_asset(workspace, rel), prop, entry["kind"])
        if value is not None:
            return value
    return None


def normal_value(rule_id: str):
    """What the game itself uses."""
    entry = rule(rule_id)
    if entry.get("store") == "state":
        return entry.get("default", False)
    for rel, prop in entry["targets"]:
        value = _read(core.get_extracted_game_path() / rel, prop,
                      entry["kind"])
        if value is not None:
            return value
    return None


def is_changed(workspace, rule_id: str) -> bool:
    """True when the mod has its own copy of a file this rule is in."""
    entry = rule(rule_id)
    if entry.get("store") == "state":
        return rule_id in read_rule_state(workspace)
    game = core.get_extracted_game_path()
    return any(_asset(workspace, rel) != game / rel
               for rel, _prop in entry["targets"])


def times_normal(workspace, rule_id: str) -> float:
    """How many times the game's normal a decimal rule is set to."""
    if not is_changed(workspace, rule_id):
        return 1.0
    now, normal = read_gamerule(workspace, rule_id), normal_value(rule_id)
    return now / normal if now is not None and normal else 1.0


def describe(workspace, rule_id: str) -> str:
    """A rule's value in words."""
    entry = rule(rule_id)
    if entry["kind"] == "float":
        times = f"{times_normal(workspace, rule_id):.2f}".rstrip("0").rstrip(".")
        return "Normal" if times == "1" else f"{times}x normal"
    value = read_gamerule(workspace, rule_id)
    if value is None:
        return "—"
    shown = (("On" if value else "Off") if entry["kind"] == "bool"
             else str(value))
    same = (not is_changed(workspace, rule_id)
            or value == normal_value(rule_id))
    return f"{shown} (normal)" if same else shown


def describe_all(workspace) -> list[str]:
    """Every rule's value in words, in the order of the list."""
    return core._all_at_once(
        lambda entry: describe(workspace, entry["id"]), GAMERULES)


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
    return _write(workspace, entry, lambda _rel, _prop: value)


def _write(workspace, entry: dict, value_for) -> list[str]:
    touched: list[str] = []
    for rel, prop in entry["targets"]:
        value = value_for(rel, prop)
        if value is None:
            raise ValueError(f"Could not read the game's {entry['label']}.")
        core.stage_game_asset(workspace, rel)
        staged = core.mod_game_asset(workspace, rel)
        core._aoytrade_json("set", staged, prop, json.dumps(value))
        touched.append(rel)
    return touched


def set_gamerule_times(workspace, rule_id: str, times: float) -> list[str]:
    """Set a decimal rule to so many times what each file normally has."""
    entry = rule(rule_id)
    game = core.get_extracted_game_path()

    def value_for(rel, prop):
        normal = _read(game / rel, prop, "float")
        return None if normal is None else _coerce(entry, normal * times)

    return _write(workspace, entry, value_for)


def reset_gamerule(workspace, rule_id: str) -> list[str]:
    """Put a rule back to what the game itself uses."""
    entry = rule(rule_id)
    if entry.get("store") == "state":
        return set_gamerule(workspace, rule_id, entry.get("default", False))
    game = core.get_extracted_game_path()
    return _write(workspace, entry, lambda rel, prop: _read(
        game / rel, prop, entry["kind"]))


def _write_state(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
