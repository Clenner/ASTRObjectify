"""Astroneer game-rule definitions and read/write helpers.

Each rule points at one or more cooked assets and a property path
(``ExportName.PropName``). Values are read from the mod's staged asset when it
exists, otherwise from the extracted game content, and written through
AOYTrade's generic ``get``/``set`` (which handles int, float, byte and bool).
"""
import json
from pathlib import Path

import core

# kind: "int" | "float" | "bool"
GAMERULES = [
    {
        "id": "RoverTrainCap",
        "label": "Rover Train Cap",
        "kind": "int",
        "min": 0,
        "max": 9999,
        "help": "Maximum number of vehicles that can be linked in a rover "
                "train. The vanilla game allows 4.",
        "targets": [
            (f"Astro/Content/Vehicles/{name}.uasset",
             "VehicleSlot_GEN_VARIABLE.MaxConnectedVehicles")
            for name in ("RoverT1", "RoverT2", "RoverT2B", "Rover_Large", "Rover_XL")
        ],
    },
    {
        "id": "EngineTrainCap",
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


def read_gamerule(workspace, rule_id: str):
    entry = rule(rule_id)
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
    if entry["kind"] == "int":
        value = max(int(entry["min"]), min(int(entry["max"]), int(value)))
    elif entry["kind"] == "float":
        value = float(value)
    else:
        value = bool(value)
    payload = json.dumps(value)
    touched: list[str] = []
    for rel, prop in entry["targets"]:
        core.stage_game_asset(workspace, rel)
        staged = core.mod_game_asset(workspace, rel)
        core._aoytrade_json("set", staged, prop, payload)
        touched.append(rel)
    return touched