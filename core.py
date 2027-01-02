from __future__ import annotations

import functools
import hashlib
import inspect
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Sequence


GAME_PAK_NAMES = ("Astro-WindowsNoEditor.pak", "pakchunk0-WindowsNoEditor.pak")
GAME_FOLDER_FILE = "game_folder.txt"
UNREAL_FOLDER_FILE = "unreal_folder.txt"
ASTRONEER_STEAM_ID = "361420"


def _settings_dir() -> Path:
    """Folder holding the locations the user picked."""
    return Path(__file__).resolve().parent / "local"


def _saved_folder(filename: str) -> Path | None:
    try:
        text = (_settings_dir() / filename).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text) if text else None


def _save_folder(filename: str, folder: Path) -> None:
    target = _settings_dir()
    target.mkdir(parents=True, exist_ok=True)
    (target / filename).write_text(str(folder) + "\n", encoding="utf-8")


def _steam_registry_folder() -> Path | None:
    """Where Windows says Steam is installed."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Valve\Steam") as key:
            folder = str(winreg.QueryValueEx(key, "SteamPath")[0]).strip()
    except (ImportError, OSError):
        return None
    return Path(folder) if folder else None


def _steam_libraries() -> list[Path]:
    """Every Steam library: the default folders plus those Steam lists."""
    installed = _steam_registry_folder()
    roots: list[Path] = [installed] if installed else []
    for env_name in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env_name)
        if base:
            roots.append(Path(base) / "Steam")
    if not sys.platform.startswith("win") or not roots:
        home = Path.home()
        roots += [
            home / ".local/share/Steam",
            home / ".steam/steam",
            home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        ]
    libraries = list(roots)
    for steam in roots:
        try:
            text = (steam / "steamapps/libraryfolders.vdf").read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            continue
        for value in re.findall(r'"path"\s+"([^"]+)"', text):
            library = Path(value.replace("\\\\", "\\"))
            if library not in libraries:
                libraries.append(library)
    return libraries


def _steam_game_dirs() -> list[Path]:
    return [library / "steamapps/common/ASTRONEER"
            for library in _steam_libraries()]


def _game_pak_in(folder: Path) -> Path | None:
    for pak_name in GAME_PAK_NAMES:
        candidate = folder / "Astro/Content/Paks" / pak_name
        if candidate.is_file():
            return candidate.resolve()
    return None


def save_game_folder(folder: str | Path) -> Path:
    """Remember where Astroneer is installed."""
    path = Path(folder).expanduser().resolve()
    if _game_pak_in(path) is None:
        raise ValueError(
            "Astroneer was not found there. Pick the ASTRONEER folder, the "
            "one that contains the Astro folder.")
    _save_folder(GAME_FOLDER_FILE, path)
    return path


def find_game_pak() -> Path | None:
    override = os.environ.get("AOY_GAME_PAK")
    if override and Path(override).expanduser().is_file():
        return Path(override).expanduser().resolve()
    for folder in _game_roots():
        pak = _game_pak_in(folder)
        if pak is not None:
            return pak
    return None


def get_game_version() -> str | None:
    override = os.environ.get("AOY_GAME_VERSION")
    if override and re.fullmatch(r"[0-9]+\.[0-9]+(\.[0-9]+){0,2}", override.strip()):
        return override.strip()
    game_roots = _game_roots()
    game_pak = find_game_pak()
    if game_pak is not None:
        # Read the version next to the pak actually in use.
        game_roots.insert(0, game_pak.parent.parent.parent.parent)
    for game_root in game_roots:
        version_file = game_root / "build.version"
        if not version_file.is_file() or version_file.is_symlink():
            continue
        try:
            with version_file.open(encoding="utf-8", errors="replace") as handle:
                line = handle.readline()
        except OSError:
            continue
        if not line:
            continue
        for candidate in (line[:-10] if len(line) > 10 else "", line.strip()):
            candidate = candidate.strip()
            if re.fullmatch(r"[0-9]+\.[0-9]+(\.[0-9]+){0,2}", candidate):
                return candidate
    return None


def _game_roots() -> list[Path]:
    """Possible ASTRONEER install folders, best match first."""
    roots: list[Path] = []
    steam_env = os.environ.get("ASTRONEER_PATH")
    if steam_env:
        roots.append(Path(steam_env).expanduser())
    saved = _saved_folder(GAME_FOLDER_FILE)
    if saved is not None:
        roots.append(saved)
    roots += _steam_game_dirs()
    if sys.platform.startswith("win"):
        for drive in ("C:/", "D:/", "E:/", "F:/"):
            for steam in ("SteamLibrary", "Steam", "Program Files (x86)/Steam"):
                roots.append(
                    Path(drive) / steam / "steamapps/common/ASTRONEER")
    return roots


def _find_repak(custom_path: str | Path | None = None) -> Path | None:
    if custom_path:
        custom = Path(custom_path).expanduser().resolve()
        if custom.is_file():
            return custom
    local_dir = Path(__file__).resolve().parent / "local"
    candidates = [
        local_dir / "repak.exe",
        local_dir / "repak",
    ]
    which_repak = shutil.which("repak")
    if which_repak:
        candidates.append(Path(which_repak))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def get_extracted_game_path(root: str | Path | None = None) -> Path:
    base = Path(root).expanduser().resolve() if root else Path(__file__).resolve().parent
    return (base / "local" / "Astro-WindowsNoEditor").resolve()


def _pak_fingerprint(game_pak: Path) -> dict:
    """Identity of the installed game: the pak's size/mtime plus the build version."""
    try:
        stat = game_pak.stat()
    except OSError:
        return {}
    return {
        "mtime": stat.st_mtime,
        "size": stat.st_size,
        "version": get_game_version() or "",
    }


def _read_pak_stamp(stamp_file: Path) -> dict | None:
    try:
        data = json.loads(stamp_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _pak_stamp_matches(stamp: dict | None, fingerprint: dict) -> bool:
    """True when the extracted files still match the installed build.

    The build version is compared alongside the pak's size/mtime so an update
    is caught even if the launcher preserves the timestamp. The version check
    is skipped when either side is unknown, so a stamp written before versions
    were recorded does not force a needless re-extract.
    """
    if not stamp or not fingerprint:
        return False
    if (stamp.get("mtime") != fingerprint.get("mtime")
            or stamp.get("size") != fingerprint.get("size")):
        return False
    stamped = str(stamp.get("version") or "")
    current = str(fingerprint.get("version") or "")
    if stamped and current and stamped != current:
        return False
    return True


def _write_pak_stamp(stamp_file: Path, fingerprint: dict) -> None:
    stamp_file.write_text(json.dumps(fingerprint, indent=2) + "\n",
                          encoding="utf-8")


def game_extraction_pending() -> bool:
    """True when startup should extract or refresh the game files.

    Compares the stored stamp (pak size/mtime and build version) against the
    installed game every boot, so a game update triggers a fresh extraction.
    """
    target_dir = get_extracted_game_path()
    game_pak = find_game_pak()
    if not target_dir.is_dir() or not any(target_dir.iterdir()):
        return True
    if not game_pak:
        return False
    stamp = _read_pak_stamp(target_dir / ".pak_stamp.json")
    if stamp is None:
        # Extracted content with no stamp cannot be trusted against the
        # installed build, so refresh it and record a fresh stamp.
        return True
    return not _pak_stamp_matches(stamp, _pak_fingerprint(game_pak))


def ensure_game_extracted() -> Path | None:
    target_dir = get_extracted_game_path()
    game_pak = find_game_pak()
    stamp_file = target_dir / ".pak_stamp.json"

    if game_pak and target_dir.is_dir() and any(target_dir.iterdir()):
        stamp = _read_pak_stamp(stamp_file)
        fingerprint = _pak_fingerprint(game_pak)
        if _pak_stamp_matches(stamp, fingerprint):
            # Refresh an older stamp that predates version tracking so the next
            # boot can catch an update by build version as well as pak size.
            if (stamp or {}).get("version") != fingerprint.get("version"):
                try:
                    _write_pak_stamp(stamp_file, fingerprint)
                except OSError:
                    pass
            return target_dir
        print("Astroneer game update detected! Re-extracting game files...")

    elif not game_pak and target_dir.is_dir() and any(target_dir.iterdir()):
        return target_dir

    repak = _find_repak()
    if not repak or not game_pak:
        return target_dir if target_dir.is_dir() and any(target_dir.iterdir()) else None

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)

    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        print(f"Extracting Astroneer game files into {target_dir}...")
        result = subprocess.run(
            [str(repak), "unpack", str(game_pak), "--output", str(target_dir)],
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        # Leave no partial files or stamp behind, so the next start retries.
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()
        print(f"Game files extraction failed (repak exit code "
              f"{result.returncode}): {detail[-500:]}")
        shutil.rmtree(target_dir, ignore_errors=True)
        return None

    if target_dir.is_dir() and any(target_dir.iterdir()):
        print("Game files extraction complete.")
        try:
            _write_pak_stamp(stamp_file, _pak_fingerprint(game_pak))
        except OSError:
            pass
        return target_dir
    return None


def _workspace_path(root: str | Path | None = None) -> Path:
    project_root = Path(root).expanduser().resolve() if root else Path(__file__).resolve().parent
    return project_root / "Workspaces"


def _resolve_workspace(workspace_path: str | Path, root: str | Path | None = None) -> Path:
    raw_workspace = Path(workspace_path).expanduser()
    if raw_workspace.is_symlink():
        raise FileNotFoundError(f"Mod workspace not found: {raw_workspace}")
    workspace = raw_workspace.resolve()
    if not workspace.is_dir():
        raise FileNotFoundError(f"Mod workspace not found: {workspace}")
    return workspace


def _validate_mod_id(mod_id: str) -> str:
    if not isinstance(mod_id, str):
        raise ValueError("Mod name must be text.")
    mod_id = mod_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", mod_id) or not any(char.isalnum() for char in mod_id):
        raise ValueError("Mod name/ID may contain only ASCII letters, numbers, periods, underscores, and hyphens.")
    return mod_id


def _validate_priority(priority: int | str) -> int:
    try:
        value = int(priority)
    except (TypeError, ValueError) as exc:
        raise ValueError("Priority must be a whole number from 0 to 998.") from exc
    if isinstance(priority, bool) or not 0 <= value <= 998:
        raise ValueError("Priority must be from 0 to 998. Priority 999 is reserved for the mod integrator.")
    return value


def _validate_mod_version(version: str) -> str:
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version.strip()):
        raise ValueError("Version must have three number parts, such as 1.0.0.")
    return version.strip()


def _package_folder_name(priority: int, mod_id: str, version: str) -> str:
    return f"{priority:03d}-{mod_id}-{version}"


SELECT_MARKER = "SELECT.HERE"


def pak_filename(priority: int | str, mod_id: str, version: str) -> str:
    priority_value = _validate_priority(priority)
    mod_id = _validate_mod_id(mod_id)
    version = _validate_mod_version(version)
    return f"{_package_folder_name(priority_value, mod_id, version)}_P.pak"


def _write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(value, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def read_mod_metafile(workspace_path: str | Path, root: str | Path | None = None) -> dict:
    workspace = _resolve_workspace(workspace_path, root)

    legacy_metafile = workspace / "aoy.json"
    if legacy_metafile.is_file():
        try:
            legacy_metafile.unlink()
        except OSError:
            pass

    package_dir = None
    priority = 0
    mod_name = workspace.name
    version = "0.1.0"

    for item in workspace.iterdir():
        if item.is_dir() and not item.is_symlink():
            match = re.fullmatch(r"([0-9]{1,3})-(.+)-([0-9]+\.[0-9]+\.[0-9]+)", item.name)
            if match:
                package_dir = item
                priority = int(match.group(1))
                mod_name = match.group(2)
                version = match.group(3)
                break

    if package_dir is None:
        candidates = [item for item in workspace.iterdir() if item.is_dir() and not item.is_symlink()]
        if len(candidates) == 1:
            package_dir = candidates[0]

    if package_dir and (package_dir / "metadata.json").is_file():
        try:
            meta = json.loads((package_dir / "metadata.json").read_text(encoding="utf-8-sig"))
            if isinstance(meta, dict):
                mod_name = meta.get("mod_id") or meta.get("name") or mod_name
                version = meta.get("version") or version
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "priority": priority,
        "mod_name": mod_name,
        "version": version,
        "package_folder": package_dir.name if package_dir else None,
    }


def delete_mod_workspace(workspace_path: str | Path,
                         root: str | Path | None = None) -> Path:
    """Delete a mod workspace after checking that it is a real mod folder."""
    workspace = _resolve_workspace(workspace_path, root)
    if workspace == _workspace_path(root).resolve():
        raise ValueError("Refusing to delete the Workspaces folder itself.")
    if not (workspace / SELECT_MARKER).is_file():
        raise ValueError("Refusing to delete a folder without a mod select marker.")
    shutil.rmtree(workspace)
    return workspace


def create_mod_workspace(name: str, root: str | Path | None = None,
                         author: str = "") -> Path:
    mod_id = _validate_mod_id(name)
    priority = 0
    version = "0.1.0"
    workspaces = _workspace_path(root)
    workspaces.mkdir(parents=True, exist_ok=True)
    workspace = workspaces / mod_id
    workspace.mkdir(exist_ok=False)
    package_name = _package_folder_name(priority, mod_id, version)
    package = workspace / package_name
    package.mkdir()
    initial_metadata = {
        "schema_version": 2,
        "name": mod_id,
        "mod_id": mod_id,
        "author": author.strip() if isinstance(author, str) else "",
        "version": version,
    }
    _write_json(package / "metadata.json", initial_metadata)
    try:
        (workspace / SELECT_MARKER).touch(exist_ok=True)
    except OSError:
        pass
    return workspace.resolve()


def ensure_select_marker(workspace_path: str | Path, root: str | Path | None = None) -> Path:
    workspace = _resolve_workspace(workspace_path, root)
    marker = workspace / SELECT_MARKER
    try:
        marker.touch(exist_ok=True)
    except OSError as exc:
        raise OSError(f"Could not create {SELECT_MARKER} in workspace: {workspace}") from exc
    return marker.resolve()


def list_mod_workspaces(root: str | Path | None = None) -> list[str]:
    workspace = _workspace_path(root)
    if not workspace.is_dir():
        return []
    return sorted(
        (item.name for item in workspace.iterdir() if item.is_dir() and not item.is_symlink()),
        key=str.casefold,
    )


def get_mod_workspace(name: str, root: str | Path | None = None) -> Path:
    if not isinstance(name, str) or not name or name in (".", "..") or any(char in name for char in "/\\"):
        raise ValueError("Mod workspace name must be a single folder name.")
    workspace_root = _workspace_path(root).resolve()
    workspace = workspace_root / name
    if workspace.is_symlink() or not workspace.is_dir() or workspace.resolve().parent != workspace_root:
        raise FileNotFoundError(f"Mod workspace not found in Workspaces: {name}")
    return workspace.resolve()


def update_mod_metafile(workspace_path: str | Path,
                        priority: int | str,
                        mod_name: str,
                        version: str,
                        root: str | Path | None = None,
                        author: str | None = None) -> Path:
    workspace = _resolve_workspace(workspace_path, root)
    priority_value = _validate_priority(priority)
    mod_id = _validate_mod_id(mod_name)
    version_value = _validate_mod_version(version)
    metafile_data = read_mod_metafile(workspace, root)
    old_package_name = metafile_data.get("package_folder")
    old_package = None
    if old_package_name:
        old_package = workspace / old_package_name
        if old_package.is_symlink() or (old_package.exists() and not old_package.is_dir()):
            raise ValueError("The package folder is invalid.")
    else:
        candidates = [item for item in workspace.iterdir() if item.is_dir() and not item.is_symlink()]
        if len(candidates) == 1:
            old_package = candidates[0]
            old_package_name = old_package.name

    new_package_name = _package_folder_name(priority_value, mod_id, version_value)
    new_package = workspace / new_package_name
    if old_package and old_package.exists() and old_package != new_package and new_package.exists():
        raise FileExistsError(f"Package folder already exists: {new_package}")

    new_workspace = workspace.parent / mod_id
    if new_workspace != workspace and new_workspace.exists():
        raise FileExistsError(f"A workspace named '{mod_id}' already exists.")

    if old_package and old_package.exists() and old_package != new_package:
        old_package.rename(new_package)
    else:
        new_package.mkdir(parents=True, exist_ok=True)

    metadata_path = new_package / "metadata.json"
    metadata = {}
    if metadata_path.is_file():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read mod metadata: {metadata_path}") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Mod metadata must contain a JSON object: {metadata_path}")
    metadata.update({
        "schema_version": 2,
        "name": mod_id,
        "mod_id": mod_id,
        "version": version_value,
    })
    if author is not None:
        metadata["author"] = author.strip() if isinstance(author, str) else ""
    _write_json(metadata_path, metadata)

    legacy_metafile = workspace / "aoy.json"
    if legacy_metafile.is_file():
        try:
            legacy_metafile.unlink()
        except OSError:
            pass

    if new_workspace != workspace:
        workspace.rename(new_workspace)
        workspace = new_workspace
    return workspace.resolve()


def read_mod_metadata(workspace_path: str | Path, root: str | Path | None = None) -> dict:
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = workspace / package_name
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")
    metadata_path = package / "metadata.json"
    metadata: dict = {}
    if metadata_path.is_file():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read mod metadata: {metadata_path}") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Mod metadata must contain a JSON object: {metadata_path}")
    return {
        "package_folder": package_name,
        "metadata": metadata,
        "controlled": {
            "name": metafile.get("mod_name"),
            "mod_id": metafile.get("mod_name"),
            "version": metafile.get("version"),
        },
    }


def _version_parts(version) -> tuple[int, ...]:
    """A version like 1.2.3 as numbers, so 1.10.0 is newer than 1.9.0."""
    return tuple(int(part) for part in re.findall(r"[0-9]+", str(version or "")))


def _dependency_map(raw) -> dict[str, str]:
    """A metadata "dependencies" object as mod id -> oldest version needed."""
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in raw.items():
        mod_id = str(key or "").strip()
        if not mod_id:
            continue
        if isinstance(value, dict):
            value = value.get("version")
        result[mod_id] = str(value or "").strip()
    return result


def read_mod_dependencies(workspace_path: str | Path,
                          root: str | Path | None = None) -> dict[str, str]:
    """The other mods this mod says it needs, as mod id -> version."""
    metadata = read_mod_metadata(workspace_path, root).get("metadata") or {}
    return _dependency_map(metadata.get("dependencies"))


def set_mod_dependencies(workspace_path: str | Path, dependencies: dict,
                         root: str | Path | None = None) -> dict[str, str]:
    """Save the mods this mod needs into its metadata.json.

    The mod loader reads "dependencies" as mod id -> version string, such as
    {"OtherMod": "1.2.0"}. An empty selection removes the field again.
    """
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    own_id = str(metafile.get("mod_name") or workspace.name).strip()
    clean: dict[str, str] = {}
    for key, value in (dependencies or {}).items():
        mod_id = _validate_mod_id(str(key))
        if mod_id.casefold() == own_id.casefold():
            raise ValueError("A mod can't need itself.")
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"{mod_id} needs a version, like 1.0.0.")
        clean[mod_id] = _validate_mod_version(text)
    metadata_path = _mod_metadata_path(workspace, root)
    metadata = _load_package_metadata(metadata_path)
    if clean:
        metadata["dependencies"] = clean
    else:
        metadata.pop("dependencies", None)
    _write_json(metadata_path, metadata)
    return clean


def check_mod_dependencies(workspace_path: str | Path, mods_dir=None,
                           root: str | Path | None = None) -> list[dict]:
    """Warnings for needed mods that aren't installed or are too old."""
    deps = read_mod_dependencies(workspace_path, root)
    if not deps:
        return []
    workspace = _resolve_workspace(workspace_path, root)
    own_id = str(read_mod_metafile(workspace, root).get("mod_name")
                 or workspace.name).casefold()
    installed = {str(mod["mod_id"]).casefold(): mod
                 for mod in installed_game_mods(mods_dir)}
    issues: list[dict] = []
    for mod_id, needed in deps.items():
        key = mod_id.casefold()
        if key == own_id:
            continue
        have = installed.get(key)
        if have is None:
            _issue(issues, "warning",
                   f"{mod_id} isn't installed, but this mod needs it. "
                   "Install it with the mod loader.")
            continue
        if needed and _version_parts(have["version"]) < _version_parts(needed):
            _issue(issues, "warning",
                   f"{mod_id} {have['version']} is too old. This mod needs "
                   f"{needed} or newer.")
    return issues


NOTE_EXTENSIONS = (".txt", ".md")
NOTE_FOLDER = "notes"


def _mod_notes_dir(workspace_path, root=None) -> Path:
    """Where notes live: the pak folder, outside the game's content."""
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = workspace / package_name
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")
    return package / NOTE_FOLDER


def _note_name(name: str) -> str:
    text = str(name or "").strip()
    if not text or text in (".", "..") or Path(text).name != text \
            or "/" in text or "\\" in text:
        raise ValueError("A note needs a plain file name.")
    if Path(text).suffix.casefold() not in NOTE_EXTENSIONS:
        raise ValueError("Notes must be .txt or .md files.")
    return text


def list_mod_notes(workspace_path, root=None) -> list[dict]:
    """Notes kept inside the mod's pak folder, outside the game content."""
    try:
        folder = _mod_notes_dir(workspace_path, root)
    except (FileNotFoundError, ValueError):
        return []
    if not folder.is_dir():
        return []
    notes = []
    for file in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
        if file.is_symlink() or not file.is_file():
            continue
        if file.suffix.casefold() not in NOTE_EXTENSIONS:
            continue
        notes.append({"name": file.name,
                      "rel": f"{NOTE_FOLDER}/{file.name}",
                      "path": str(file)})
    return notes


def add_mod_note(workspace_path, source_path, root=None,
                 name: str | None = None, overwrite: bool = False) -> dict:
    """Copy a .txt or .md file into the mod so it travels inside the pak.

    Notes live in ``notes/`` at the pak root, outside ``Astro/Content``, so
    the game never reads them but anyone who opens the pak can find them.
    """
    folder = _mod_notes_dir(workspace_path, root)
    source = Path(str(source_path or "")).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Note file not found: {source}")
    if source.suffix.casefold() not in NOTE_EXTENSIONS:
        raise ValueError("Notes must be .txt or .md files.")
    filename = _note_name(name if name is not None else source.name)
    target = folder / filename
    if target.exists() and not overwrite:
        raise FileExistsError(f"A note named {filename} is already in the mod.")
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return {"name": filename, "rel": f"{NOTE_FOLDER}/{filename}",
            "path": str(target)}


def write_mod_note(workspace_path, name: str, text: str, root=None,
                   overwrite: bool = False) -> dict:
    """Save a note typed in AOY. A name without an ending becomes .txt."""
    name = str(name or "").strip()
    if Path(name).suffix.casefold() not in NOTE_EXTENSIONS:
        name = f"{name}.txt" if name else ""
    filename = _note_name(name)
    if any(mark in filename for mark in '<>:"|?*'):
        raise ValueError('A note\'s name can\'t have any of these: < > : " | ? *')
    folder = _mod_notes_dir(workspace_path, root)
    target = folder / filename
    if target.exists() and not overwrite:
        raise FileExistsError(f"A note named {filename} is already in the mod.")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return {"name": filename, "rel": f"{NOTE_FOLDER}/{filename}",
            "path": str(target)}


def remove_mod_note(workspace_path, name: str, root=None) -> bool:
    """Remove a note from the mod; True when a file was removed."""
    filename = _note_name(name)
    folder = _mod_notes_dir(workspace_path, root)
    target = folder / filename
    if target.is_symlink() or not target.is_file():
        return False
    target.unlink()
    try:
        folder.rmdir()
    except OSError:
        pass
    return True


MASTER_ITEM_LIST = "/Game/Items/ItemTypes/MasterItemList"
KNOWN_ITEM_LIST = "/Game/Items/ItemTypes/BaseGameInitialKnownItemList"
BACKPACK_RAIL = "/Game/Items/BackpackRail"
PRINTER_BACKPACK = "/Game/Items/BackpackRail"
PRINTER_T1_SMALL = "/Game/Components_Small/Printer_Breadboards_T1"
PRINTER_T2_MEDIUM = "/Game/Components_Medium/Printer_Breadboards_T2"
PRINTER_T3_LARGE = "/Game/Components_Large/Printer_Breadboards_T3"
INTEGRATOR_LIST_PROP = "PrinterComponent.Blueprints"


def _asset_ref_from_file(package_dir: Path, file: Path) -> str | None:
    if file.suffix.lower() != ".uasset":
        return None
    try:
        rel = file.resolve().relative_to(package_dir.resolve())
    except (ValueError, OSError):
        return None
    ref = rel.with_suffix("").as_posix()
    if re.fullmatch(r"Game/Mods/[A-Za-z0-9.]+/.+", ref):
        return "/" + ref
    if re.fullmatch(r"Astro/Content/.+", ref):
        return "/Game/" + ref[len("Astro/Content/"):]
    return None


def _iter_package_refs(package_dir: str | Path) -> list[str]:
    package = Path(package_dir).expanduser().resolve()
    if not package.is_dir():
        return []
    refs: set[str] = set()
    for file in sorted(package.rglob("*.uasset")):
        if file.is_symlink() or not file.is_file():
            continue
        ref = _asset_ref_from_file(package, file)
        if ref is not None:
            refs.add(ref)
    return sorted(refs)


def scan_mod_assets(package_dir: str | Path) -> tuple[list[str], list[str]]:
    item_types: set[str] = set()
    blueprints: set[str] = set()
    for ref in _iter_package_refs(package_dir):
        if ref.startswith(KIT_MOD_ROOT + "/"):
            # Custom item blueprints are registered from the item plan.
            continue
        if re.fullmatch(r"/Game/Mods/[A-Za-z0-9.]+/.+", ref):
            leaf = ref.rsplit("/", 1)[-1]
            if leaf.endswith("_IT"):
                item_types.add(ref)
            elif leaf.endswith("_BP"):
                blueprints.add(ref)
        elif ref.startswith("/Game/Items/ItemTypes/AOYCustom/"):
            # Custom items built by the item editor. They are added to the
            # game's master item list through the mod integrator rather than
            # by shipping a modified MasterItemList asset. Cloned actor
            # blueprints live under Actors/ and are not items.
            if "/AOYCustom/Actors/" in ref:
                continue
            item_types.add(ref)
    return sorted(item_types), sorted(blueprints)


def asset_kind(ref: str) -> str:
    leaf = ref.rsplit("/", 1)[-1]
    if leaf.endswith("_IT"):
        return "Item"
    if leaf.endswith("_BP"):
        return "Blueprint"
    return "Asset"


def asset_base(ref: str) -> str:
    leaf = ref.rsplit("/", 1)[-1]
    for suffix in ("_IT", "_BP"):
        if leaf.endswith(suffix):
            return leaf[: -len(suffix)]
    return leaf


def list_mod_parts(package_dir: str | Path) -> dict[str, list[tuple[str, str]]]:
    parts: dict[str, list[tuple[str, str]]] = {}
    for ref in _iter_package_refs(package_dir):
        parts.setdefault(asset_base(ref), []).append((ref, asset_kind(ref)))
    return {base: sorted(entries) for base, entries in sorted(parts.items())}


WORKSPACE_EDITORS_FILE = ".aoy_editors.json"
WORKSPACE_EDITORS = (
    "printers", "trade", "plants", "generators", "missions", "research",
    "power", "smelter", "chemistry", "centrifuge", "condenser", "canisters", "catalog", "items", "gamerules",
    "slots")


# Each crafting station has a window and a workspace tile of its own.
STATION_EDITORS = {
    "Smelting Furnace": "smelter",
    "Chemistry Lab": "chemistry",
    "Soil Centrifuge": "centrifuge",
    "Atmospheric Condenser": "condenser",
}


def _station_of(rel: str) -> str:
    """Whose file this is, for mods from when the stations were one editor."""
    if rel == SOIL_CONVERSION_TABLE:
        return "centrifuge"
    if rel in CONDENSER_PLANET_RELS:
        return "condenser"
    if (rel == STATION_OUTPUT_LISTS["Chemistry Lab"] or "/Composites/" in rel
            or Path(rel).stem in ("Plastic", "Fuel")):
        return "chemistry"
    return "smelter"


def _workspace_editors_path(workspace_path: str | Path,
                            root: str | Path | None = None) -> Path:
    workspace = _resolve_workspace(workspace_path, root)
    return workspace / WORKSPACE_EDITORS_FILE


def read_workspace_editors(workspace_path: str | Path,
                           root: str | Path | None = None) -> dict[str, list[str]]:
    """Return the game assets last written by each workspace editor."""
    path = _workspace_editors_path(workspace_path, root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, list[str]] = {}
    for editor in WORKSPACE_EDITORS:
        values = data.get(editor)
        if isinstance(values, list):
            result[editor] = [value for value in values if isinstance(value, str)]
    together = data.get("stations")
    for rel in together if isinstance(together, list) else ():
        if isinstance(rel, str):
            owned = result.setdefault(_station_of(rel), [])
            if rel not in owned:
                owned.append(rel)
    return result


def mark_workspace_editor(workspace_path: str | Path, editor: str, game_rels,
                          root: str | Path | None = None) -> None:
    """Remember which assets an editor owns so the workspace can group them."""
    if editor not in WORKSPACE_EDITORS:
        raise ValueError(f"Unknown workspace editor: {editor}")
    incoming = {str(rel).replace("\\", "/") for rel in game_rels if rel}
    if not incoming:
        return
    path = _workspace_editors_path(workspace_path, root)
    data = read_workspace_editors(workspace_path, root)
    current = set(data.get(editor) or [])
    current.update(incoming)
    data[editor] = sorted(current)
    _write_json(path, data)


COMPAT_FILE = ".aoy_compat.json"
SYNC_VALUES = ("client", "common", "server", "none")
# What the mod loader calls "common" in metadata.json.
SYNC_METADATA = {"common": "serverclient"}


def _read_compat(workspace: Path) -> dict:
    try:
        data = json.loads((workspace / COMPAT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return data


def _package_metadata(workspace: Path, root=None) -> tuple[Path, dict]:
    package = read_mod_metafile(workspace, root).get("package_folder") or ""
    path = workspace / package / "metadata.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    return path, data if isinstance(data, dict) else {}


def _metadata_sync(metadata: dict) -> str:
    value = metadata.get("sync")
    return value if value in ("client", "server", "none") else "common"


def combine_sync(values) -> str:
    """One compatibility value for a whole mod, from the values of its parts."""
    unique = {value for value in values if value != "none"}
    if not unique:
        return "none"
    return unique.pop() if len(unique) == 1 else "common"


# What the game calls files that only change how something looks or sounds,
# and the ones that can change how it works.
LOOKS = (b"Texture2D", b"Material", b"SoundWave", b"AkAudioEvent")
WORKS = (b"/Script/Astro", b"/Script/Terrain2", b"BlueprintGeneratedClass",
         b"StaticMesh", b"SkeletalMesh", b"DataTable", b"CurveTable")


def _only_looks(file: Path) -> bool:
    try:
        data = file.read_bytes()
    except OSError:
        return False
    return (any(name in data for name in LOOKS)
            and not any(name in data for name in WORKS))


def module_sync(workspace_path: str | Path, key: str,
                root: str | Path | None = None, refs=()) -> str:
    """Who needs one part of the mod: client, common, server or none.

    Everything AOY edits is needed by the host and by every player: recipes,
    trades, power and amounts are also read by each player's own game, for
    what it shows and predicts. For plain files, ``refs`` says which.
    """
    if key.partition(":")[0] != "files":
        return "common"
    workspace = _resolve_workspace(workspace_path, root)
    package, metadata = _package_metadata(workspace, root)
    # An imported mod's maker knows best what its files are for.
    made_for = _read_compat(workspace).get("base") or _metadata_sync(metadata)
    if made_for != "common":
        return made_for
    files = [package.parent / "Astro/Content"
             / f"{ref.removeprefix('/Game/')}.uasset" for ref in refs]
    return "client" if files and all(map(_only_looks, files)) else "common"


def apply_mod_sync(workspace_path: str | Path, sync: str,
                   root: str | Path | None = None) -> None:
    """Write the mod's overall compatibility into its metadata.json."""
    if sync not in SYNC_VALUES:
        raise ValueError(f"Unknown compatibility setting: {sync}")
    workspace = _resolve_workspace(workspace_path, root)
    path, metadata = _package_metadata(workspace, root)
    data = _read_compat(workspace)
    if "base" not in data:
        data["base"] = _metadata_sync(metadata)
        _write_json(workspace / COMPAT_FILE, data)
    value = SYNC_METADATA.get(sync, sync)
    if metadata and metadata.get("sync") != value:
        metadata["sync"] = value
        _write_json(path, metadata)


def workspace_game_rel(workspace_path: str | Path, asset_path: str | Path,
                       root: str | Path | None = None) -> str | None:
    """Return a mod asset's game-relative path, or None when it is outside."""
    workspace = _resolve_workspace(workspace_path, root)
    try:
        metafile = read_mod_metafile(workspace, root)
        package_name = metafile.get("package_folder") or ""
        package = (workspace / package_name).resolve()
        rel = Path(asset_path).expanduser().resolve().relative_to(package)
    except (ValueError, OSError):
        return None
    return rel.as_posix()


def revert_workspace_editor(workspace_path: str | Path, editor: str,
                            root: str | Path | None = None) -> list[str]:
    """Remove the mod assets a workspace editor saved.

    Only assets listed in the editor's marker are removed, including their
    ``.uexp``/``.ubulk`` siblings. The marker entry is cleared afterwards so
    the workspace tile disappears. Returns the removed game-relative paths.
    """
    if editor not in WORKSPACE_EDITORS:
        raise ValueError(f"Unknown workspace editor: {editor}")
    workspace = _resolve_workspace(workspace_path, root)
    data = read_workspace_editors(workspace, root)
    rels = data.get(editor) or []
    if not rels:
        return []
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = (workspace / package_name).resolve()
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")

    # A recipe asset can be staged by more than one editor (for example a
    # printer and a station editing the same item). Reverting one editor must
    # not delete a file the other editor still owns.
    other_owned: set[str] = set()
    for other_editor, other_rels in data.items():
        if other_editor == editor:
            continue
        other_owned.update(str(rel).replace("\\", "/") for rel in other_rels)

    # Custom items are also registered in the game's shared item lists.
    # Reverting the item editor must unregister them, or the lists keep
    # pointing at assets that are about to be deleted.
    if editor == "items":
        try:
            plan = read_item_plan(workspace, root)
        except (ValueError, OSError):
            plan = {"items": []}
        owned_rels = {str(rel).replace("\\", "/") for rel in rels}
        keep_entries = []
        changed_plan = False
        for entry in plan.get("items") or []:
            rel = str(entry.get("asset_rel") or "").replace("\\", "/")
            if rel in owned_rels and rel not in other_owned:
                changed_plan = True
                continue
            keep_entries.append(entry)
        if changed_plan:
            for entry in plan["items"]:
                if entry not in keep_entries:
                    move_item_trades(workspace, str(entry.get("it_ref") or ""),
                                     root=root)
            plan["items"] = keep_entries
            try:
                write_item_plan(workspace, plan, root)
            except (ValueError, OSError):
                pass

    removed: list[str] = []
    parents: set[Path] = set()
    for rel in rels:
        text = str(rel).replace("\\", "/")
        if text in other_owned:
            continue
        relative = Path(text)
        if relative.is_absolute() or ".." in relative.parts:
            continue
        target = (package / relative).resolve()
        if package not in target.parents or not target.parent.is_dir():
            continue
        parents.add(target.parent)
        for sibling in target.parent.glob(target.stem + ".*"):
            if sibling.is_symlink() or not sibling.is_file():
                continue
            removed.append(sibling.relative_to(package).as_posix())
            sibling.unlink()

    data.pop(editor, None)
    marker = _workspace_editors_path(workspace, root)
    if data:
        _write_json(marker, data)
    else:
        marker.unlink(missing_ok=True)

    # A compatible printer save writes only integrator additions, so clear
    # those too when the printer editor is reverted.
    if editor == "printers":
        for printer in PRINTER_TARGETS:
            try:
                set_printer_additions(workspace, printer, [], root)
            except (ValueError, OSError):
                pass
    if editor in ("printers", "catalog"):
        # Custom items go back to where they start: the backpack printer.
        plan = read_item_plan(workspace, root)
        if plan["items"]:
            for item in plan["items"]:
                was = catalog_spot(item)
                if editor == "printers":
                    item.pop("printers", None)
                elif item.pop("unlock_cost", 0):
                    apply_catalog_int_ops([{
                        "file": str(mod_game_asset(
                            workspace, item["asset_rel"], root)),
                        "export": "*", "prop": "UnlockCost", "value": 0}])
                if item.pop("spot", None) or catalog_spot(item) != was:
                    _write_spot(workspace, item, {
                        "base_item": None,
                        **catalog_spot({**item, "category_sequence": 0,
                                        "variation_sequence": 0})}, root)
            sync_custom_item_integrator(workspace, plan, root)
            write_item_plan(workspace, plan, root)
    # The mission plan lives beside the workspace, not in the package, so it
    # has to be cleared here as well or the reverted missions come back.
    if editor == "missions":
        (workspace / MISSION_PLAN_FILE).unlink(missing_ok=True)
    # Custom item entries live in metadata.json, so refresh the integrator
    # after the item assets have actually been deleted.
    if editor == "items":
        try:
            plan = read_item_plan(workspace, root)
        except (ValueError, OSError):
            plan = {"items": []}
        try:
            sync_custom_item_integrator(workspace, plan, root)
        except (ValueError, OSError):
            pass

    # Remove folders that became empty, but never the package root itself.
    for parent in sorted(parents, key=lambda path: len(path.parts), reverse=True):
        current = parent
        while current != package and package in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
    return sorted(set(removed))


LEGACY_UNDO_DIR = ".aoy_undo"

# Undo history lives outside the workspace and outside the exported mod. It is
# kept for the lifetime of this AOY process only, so closing the mod (or the
# app) erases every step.
_UNDO_ROOT: Path | None = None
_UNDO_SESSIONS: dict[str, list[dict]] = {}
_UNDO_CLEANUP_REGISTERED = False


def _undo_key(workspace_path: str | Path) -> str:
    return str(Path(workspace_path).expanduser().resolve())


def _undo_root() -> Path:
    global _UNDO_ROOT, _UNDO_CLEANUP_REGISTERED
    if _UNDO_ROOT is None:
        import tempfile
        _UNDO_ROOT = Path(tempfile.mkdtemp(prefix="aoy-undo-"))
        if not _UNDO_CLEANUP_REGISTERED:
            import atexit
            atexit.register(clear_all_undo)
            _UNDO_CLEANUP_REGISTERED = True
    return _UNDO_ROOT


def _remove_undo_snapshot(info: dict) -> None:
    snapshot = Path(str(info.get("_snapshot") or ""))
    if snapshot.is_dir():
        shutil.rmtree(snapshot, ignore_errors=True)


def _public_undo_info(info: dict) -> dict:
    return {key: value for key, value in info.items()
            if not str(key).startswith("_")}


def backup_workspace(workspace_path: str | Path, label: str,
                     root: str | Path | None = None) -> dict:
    """Snapshot the package folder and editor markers before a save.

    Every save adds a step to an in-session history. The snapshots are stored
    in a temporary folder outside the mod and are deleted when the mod is
    closed, the app exits, or the process ends.
    """
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = workspace / package_name
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")

    import tempfile
    snapshot = Path(tempfile.mkdtemp(prefix="step-", dir=_undo_root()))
    try:
        shutil.copytree(package, snapshot / "package")
        editors = _workspace_editors_path(workspace, root)
        if editors.is_file():
            shutil.copy2(editors, snapshot / "editors.json")
        plan = workspace / MISSION_PLAN_FILE
        if plan.is_file():
            shutil.copy2(plan, snapshot / "missions.json")
        items = workspace / ITEM_PLAN_FILE
        if items.is_file():
            shutil.copy2(items, snapshot / "items.json")
        slots = workspace / GAME_SLOTS_FILE
        if slots.is_file():
            shutil.copy2(slots, snapshot / "gameslots.json")
    except Exception:
        shutil.rmtree(snapshot, ignore_errors=True)
        raise
    info = {
        "label": str(label or "last save"),
        "package_folder": package_name,
        "created": time.time(),
        "_snapshot": str(snapshot),
    }
    _UNDO_SESSIONS.setdefault(_undo_key(workspace), []).append(info)
    return _public_undo_info(info)


def workspace_undo_info(workspace_path: str | Path,
                        root: str | Path | None = None) -> dict | None:
    """Return details about the most recent in-session Undo step."""
    workspace = _resolve_workspace(workspace_path, root)
    stack = _UNDO_SESSIONS.get(_undo_key(workspace)) or []
    while stack:
        info = stack[-1]
        snapshot = Path(str(info.get("_snapshot") or ""))
        if (snapshot / "package").is_dir():
            public = _public_undo_info(info)
            public["steps"] = len(stack)
            return public
        stack.pop()
        _remove_undo_snapshot(info)
    _UNDO_SESSIONS.pop(_undo_key(workspace), None)
    return None


def undo_depth(workspace_path: str | Path,
               root: str | Path | None = None) -> int:
    """Return how many in-session Undo steps are available."""
    info = workspace_undo_info(workspace_path, root)
    return int(info.get("steps") or 0) if info else 0


def discard_workspace_undo(workspace_path: str | Path,
                           root: str | Path | None = None) -> None:
    """Drop the newest Undo step without restoring it."""
    workspace = _resolve_workspace(workspace_path, root)
    stack = _UNDO_SESSIONS.get(_undo_key(workspace)) or []
    if stack:
        _remove_undo_snapshot(stack.pop())
    if not stack:
        _UNDO_SESSIONS.pop(_undo_key(workspace), None)


def restore_workspace_undo(workspace_path: str | Path,
                           root: str | Path | None = None) -> dict:
    """Restore the package folder and editor markers from the newest step."""
    workspace = _resolve_workspace(workspace_path, root)
    info = workspace_undo_info(workspace, root)
    if not info:
        raise FileNotFoundError("Nothing to undo.")
    stack = _UNDO_SESSIONS.get(_undo_key(workspace)) or []
    internal = stack[-1]
    snapshot = Path(str(internal.get("_snapshot") or ""))
    # Changing the version or priority renames the package folder after the
    # snapshot was taken. Restore into the folder in use now, or the workspace
    # ends up with two packages.
    metafile = read_mod_metafile(workspace, root)
    snapshot_name = str(info.get("package_folder") or "")
    package_name = str(metafile.get("package_folder") or snapshot_name)
    backup_package = snapshot / "package"
    package = workspace / package_name
    if not backup_package.is_dir():
        raise FileNotFoundError("The Undo backup is incomplete.")

    # Keep a rollback copy in the snapshot until the restore succeeds. If the
    # copy is interrupted, the user can retry without losing the undo step.
    rollback = snapshot / "rollback"
    shutil.rmtree(rollback, ignore_errors=True)
    try:
        if package.exists():
            shutil.copytree(package, rollback)
        if package.exists():
            shutil.rmtree(package)
        shutil.copytree(backup_package, package)
        if package_name != snapshot_name:
            # Keep the current identity in step with the folder name.
            metadata_path = package / "metadata.json"
            metadata = _load_package_metadata(metadata_path)
            metadata.update({
                "name": metafile["mod_name"],
                "mod_id": metafile["mod_name"],
                "version": metafile["version"],
            })
            _write_json(metadata_path, metadata)

        editors_backup = snapshot / "editors.json"
        editors = _workspace_editors_path(workspace, root)
        if editors_backup.is_file():
            shutil.copy2(editors_backup, editors)
        else:
            editors.unlink(missing_ok=True)
        plan_backup = snapshot / "missions.json"
        plan = workspace / MISSION_PLAN_FILE
        if plan_backup.is_file():
            shutil.copy2(plan_backup, plan)
        else:
            plan.unlink(missing_ok=True)
        items_backup = snapshot / "items.json"
        items = workspace / ITEM_PLAN_FILE
        if items_backup.is_file():
            shutil.copy2(items_backup, items)
        else:
            items.unlink(missing_ok=True)
        slots_backup = snapshot / "gameslots.json"
        slots = workspace / GAME_SLOTS_FILE
        if slots_backup.is_file():
            shutil.copy2(slots_backup, slots)
        else:
            slots.unlink(missing_ok=True)
    except Exception:
        if rollback.is_dir():
            shutil.rmtree(package, ignore_errors=True)
            try:
                shutil.copytree(rollback, package)
            except OSError:
                pass
        raise
    stack.pop()
    _remove_undo_snapshot(internal)
    if not stack:
        _UNDO_SESSIONS.pop(_undo_key(workspace), None)
    return info


def clear_workspace_undo(workspace_path: str | Path,
                         root: str | Path | None = None) -> None:
    """Erase every Undo step for one mod (called when the mod is closed)."""
    try:
        workspace = _resolve_workspace(workspace_path, root)
    except (ValueError, OSError):
        workspace = Path(workspace_path).expanduser().resolve()
    stack = _UNDO_SESSIONS.pop(_undo_key(workspace), [])
    for info in stack:
        _remove_undo_snapshot(info)


def clear_all_undo() -> None:
    """Erase all Undo history and the temporary snapshot folder."""
    global _UNDO_ROOT
    for stack in list(_UNDO_SESSIONS.values()):
        for info in stack:
            _remove_undo_snapshot(info)
    _UNDO_SESSIONS.clear()
    if _UNDO_ROOT is not None:
        shutil.rmtree(_UNDO_ROOT, ignore_errors=True)
        _UNDO_ROOT = None


JUNK_FILE_NAMES = {
    "thumbs.db", "desktop.ini", ".ds_store", "ehthumbs.db",
}
JUNK_FILE_SUFFIXES = (
    ".tmp", ".temp", ".bak", ".backup", ".orig", ".rej", ".log",
    ".pyc", ".pyo", ".swp", ".swo",
)


def _is_junk_file(name: str) -> bool:
    lowered = name.casefold()
    return (lowered in JUNK_FILE_NAMES
            or lowered.startswith("~$")
            or lowered.endswith(JUNK_FILE_SUFFIXES))


def cleanup_workspace(workspace_path: str | Path,
                      root: str | Path | None = None) -> list[str]:
    """Delete safe, regenerable clutter from a mod workspace.

    Only filesystem junk is removed here: temp files, orphaned sidecars,
    empty folders and the old persistent Undo folder. Mod content is never
    deleted.
    """
    workspace = _resolve_workspace(workspace_path, root)
    removed: list[str] = []

    legacy = workspace / LEGACY_UNDO_DIR
    if legacy.is_dir() and not legacy.is_symlink():
        shutil.rmtree(legacy, ignore_errors=True)
        removed.append(f"Removed old Undo folder {LEGACY_UNDO_DIR}/")

    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        return removed
    package = workspace / package_name
    if not package.is_dir():
        return removed

    for dirpath, dirnames, filenames in os.walk(package, topdown=False):
        current = Path(dirpath)
        for name in list(dirnames):
            child = current / name
            if child.name.casefold() == LEGACY_UNDO_DIR.casefold():
                shutil.rmtree(child, ignore_errors=True)
                removed.append(
                    f"Removed old Undo folder {child.relative_to(package).as_posix()}/")
                dirnames.remove(name)
        for name in filenames:
            file = current / name
            if file.is_symlink() or not file.is_file():
                continue
            rel = file.relative_to(package).as_posix()
            if _is_junk_file(name):
                try:
                    file.unlink()
                    removed.append(f"Deleted temp file {rel}")
                except OSError:
                    pass
                continue
            if file.suffix.casefold() in (".uexp", ".ubulk"):
                if not file.with_suffix(".uasset").is_file():
                    try:
                        file.unlink()
                        removed.append(f"Deleted orphaned {file.suffix[1:]} {rel}")
                    except OSError:
                        pass
        if current != package:
            try:
                current.rmdir()
                removed.append(
                    f"Deleted empty folder {current.relative_to(package).as_posix()}/")
            except OSError:
                pass
    return removed


def prune_workspace_editors(workspace_path: str | Path,
                            root: str | Path | None = None) -> list[str]:
    """Remove editor-marker entries whose asset is no longer in the mod."""
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        return []
    package = workspace / package_name
    data = read_workspace_editors(workspace, root)
    if not data:
        return []
    changed = False
    removed: list[str] = []
    pruned: dict[str, list[str]] = {}
    for editor, rels in data.items():
        kept = []
        for rel in rels:
            text = str(rel).replace("\\", "/")
            if text.startswith("__") or not text.casefold().endswith(".uasset"):
                # Non-asset markers (such as the printer compatibility flag)
                # carry no file, so they are never stale.
                kept.append(rel)
                continue
            target = package / Path(text)
            if target.is_file() and not target.is_symlink():
                kept.append(rel)
            else:
                changed = True
                removed.append(f"Removed stale editor entry: {editor} / {rel}")
        if kept:
            pruned[editor] = kept
    if not changed:
        return []
    marker = _workspace_editors_path(workspace, root)
    if pruned:
        _write_json(marker, pruned)
    else:
        marker.unlink(missing_ok=True)
    return removed


def _asset_exists_in_mod_or_game(ref: str, package: Path,
                                 extracted: Path) -> bool:
    text = str(ref or "").split(".")[0].strip()
    if not text.startswith("/Game/"):
        return False
    if text.startswith("/Game/Mods/"):
        legacy = package / "Game" / (text[len("/Game/"):] + ".uasset")
        if legacy.is_file():
            return True
        rel = _game_rel_from_object_path(text)
        return bool(rel) and (package / rel).is_file()
    rel = item_asset_rel(text)
    if not rel:
        return False
    return (package / rel).is_file() or (extracted / rel).is_file()


def _issue(issues: list[dict], severity: str, message: str,
           path: str = "") -> None:
    issues.append({"severity": severity, "message": message, "path": path})


def validate_mod(workspace_path: str | Path, root: str | Path | None = None,
                 fix: bool = True, progress=None) -> dict:
    """Check the whole workspace and optionally auto-fix safe junk.

    Returns a report with ``issues`` (error/warning), ``fixed`` (safe changes
    that were made) and a few counters for the summary dialog. ``progress`` is
    an optional callable that receives a short stage description.
    """
    def _progress(message: str) -> None:
        if progress is not None:
            try:
                progress(message)
            except Exception:
                pass

    issues: list[dict] = []
    fixed: list[str] = []
    checked_assets = 0
    _progress("Checking workspace...")
    try:
        workspace = _resolve_workspace(workspace_path, root)
    except (ValueError, OSError) as exc:
        _issue(issues, "error", f"Could not open the workspace: {exc}")
        return {"issues": issues, "fixed": fixed, "checked_assets": 0}

    if not (workspace / SELECT_MARKER).is_file():
        if fix:
            try:
                ensure_select_marker(workspace, root)
                fixed.append(f"Created missing {SELECT_MARKER}")
            except OSError as exc:
                _issue(issues, "error", f"Could not create {SELECT_MARKER}: {exc}")
        else:
            _issue(issues, "error", f"Missing {SELECT_MARKER} marker.")

    try:
        metafile = read_mod_metafile(workspace, root)
    except (ValueError, OSError) as exc:
        _issue(issues, "error", f"Could not read the mod metadata: {exc}")
        return {"issues": issues, "fixed": fixed, "checked_assets": 0}

    priority = int(metafile.get("priority") or 0)
    mod_name = str(metafile.get("mod_name") or workspace.name)
    version = str(metafile.get("version") or "")
    package_name = str(metafile.get("package_folder") or "")
    if priority > 998:
        _issue(issues, "error",
               f"Priority {priority} is above the allowed maximum of 998. "
               "999 is reserved for the mod integrator.")
    try:
        _validate_mod_version(version)
    except ValueError as exc:
        _issue(issues, "error", str(exc))
    if not package_name:
        _issue(issues, "error", "No package folder was found in this workspace.")
        return {"issues": issues, "fixed": fixed, "checked_assets": 0}
    package = workspace / package_name
    if not package.is_dir():
        _issue(issues, "error", f"Package folder is missing: {package_name}")
        return {"issues": issues, "fixed": fixed, "checked_assets": 0}

    expected_folder = _package_folder_name(priority, mod_name, version)
    if expected_folder != package_name:
        _issue(issues, "warning",
               f"Package folder is named {package_name}, but its metadata "
               f"implies {expected_folder}. This is safe but unusual.")

    if fix:
        _progress("Cleaning safe files...")
        try:
            fixed.extend(cleanup_workspace(workspace, root))
        except (ValueError, OSError) as exc:
            _issue(issues, "warning", f"Cleanup could not finish: {exc}")
        try:
            fixed.extend(prune_workspace_editors(workspace, root))
        except (ValueError, OSError) as exc:
            _issue(issues, "warning", f"Could not prune editor entries: {exc}")

    metadata_path = package / "metadata.json"
    metadata: dict = {}
    if not metadata_path.is_file():
        if fix:
            try:
                rebuild_integrator(workspace, root)
                fixed.append("Created missing package metadata.json")
            except (ValueError, OSError) as exc:
                _issue(issues, "error", f"Could not create metadata.json: {exc}")
        else:
            _issue(issues, "error", "Package metadata.json is missing.")
    else:
        try:
            loaded = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
            if not isinstance(loaded, dict):
                raise ValueError("metadata.json must contain a JSON object")
            metadata = loaded
        except (OSError, ValueError) as exc:
            _issue(issues, "error", f"Could not read metadata.json: {exc}")
    if metadata:
        if metadata.get("mod_id") and metadata["mod_id"] != mod_name:
            _issue(issues, "warning",
                   f"metadata.json mod_id is {metadata['mod_id']}, but the "
                   f"workspace is {mod_name}.")
        if metadata.get("version") and metadata["version"] != version:
            _issue(issues, "warning",
                   f"metadata.json version is {metadata['version']}, but the "
                   f"folder version is {version}.")
        sync = metadata.get("sync")
        if sync not in (None, "none", "server", "client", "serverclient", "both"):
            _issue(issues, "warning", f"Unknown compatibility setting: {sync}")
        issues.extend(check_mod_dependencies(workspace, root=root))

    integrator = metadata.get("integrator") if metadata else None
    if integrator is not None and not isinstance(integrator, dict):
        _issue(issues, "error", "integrator in metadata.json must be an object.")
    elif isinstance(integrator, dict):
        entries = integrator.get("item_list_entries")
        if entries is not None and not isinstance(entries, dict):
            _issue(issues, "error",
                   "integrator.item_list_entries must be an object.")
        elif isinstance(entries, dict):
            extracted = get_extracted_game_path(root)
            for target, props in entries.items():
                if not str(target).startswith("/Game/"):
                    _issue(issues, "warning",
                           f"Integrator target is not a game path: {target}")
                if not isinstance(props, dict):
                    _issue(issues, "error",
                           f"Integrator target has invalid properties: {target}")
                    continue
                for prop, refs in props.items():
                    if not isinstance(refs, list):
                        _issue(issues, "error",
                               f"Integrator {target}.{prop} must be a list.")
                        continue
                    for ref in refs:
                        if not isinstance(ref, str) or not ref.startswith("/Game/"):
                            _issue(issues, "error",
                                   f"Integrator {target}.{prop} contains a bad "
                                   f"reference: {ref}")
                        elif not _asset_exists_in_mod_or_game(ref, package, extracted):
                            _issue(issues, "warning",
                                   f"Integrator reference was not found in the "
                                   f"game or this mod: {ref}")

    _progress("Scanning package assets...")
    assets = sorted(package.rglob("*.uasset"))
    for asset in assets:
        if asset.is_symlink() or not asset.is_file():
            continue
        rel = asset.relative_to(package).as_posix()
        if not asset.with_suffix(".uexp").is_file():
            _issue(issues, "error",
                   f"Asset is missing its .uexp sidecar: {rel}", rel)
    for sidecar in list(package.rglob("*.uexp")) + list(package.rglob("*.ubulk")):
        if not sidecar.with_suffix(".uasset").is_file():
            _issue(issues, "warning",
                   f"Orphaned {sidecar.suffix[1:]} file: "
                   f"{sidecar.relative_to(package).as_posix()}")

    if assets:
        try:
            audit = _aoytrade_json("audit-assets", package, timeout=1800)
        except (ValueError, OSError) as exc:
            _issue(issues, "warning",
                   f"Could not parse every asset with AOYTrade: {exc}")
        else:
            checked_assets = int(audit.get("assets") or len(assets))
            for failure in audit.get("failures", []):
                _issue(issues, "error",
                       f"Unreadable asset: {failure.get('rel')} "
                       f"({failure.get('error')})",
                       str(failure.get("rel") or ""))
            for finding in audit.get("value_issues", []):
                _issue(issues, "error",
                       f"{finding.get('message')} "
                       f"[{finding.get('rel')}]",
                       str(finding.get("rel") or ""))

    editors = read_workspace_editors(workspace, root)
    if not editors and not assets and not list_mod_notes(workspace, root):
        _issue(issues, "warning",
               "Nothing has been added to this mod yet.")

    _progress("Checking the Trade Platform...")
    if "trade" in editors or (package / "Astro/Content/Globals"
                              / f"{TRADE_VALUE_TABLE_LEAF}.uasset").is_file():
        table = package / "Astro/Content/Globals" / f"{TRADE_VALUE_TABLE_LEAF}.uasset"
        if table.is_file():
            try:
                sections = read_trade_sections(table)
            except (ValueError, OSError) as exc:
                _issue(issues, "error", f"Could not read the Trade Platform table: {exc}")
            else:
                if not sections:
                    _issue(issues, "warning",
                           "The Trade Platform table has no categories.")
                for section in sections:
                    seen_rows: set[str] = set()
                    for row in section.get("rows") or []:
                        path = normalize_item_path(row.get("path"))
                        if path in seen_rows:
                            _issue(issues, "warning",
                                   f"Duplicate trade row: {path}")
                        seen_rows.add(path)
                        try:
                            value = float(row.get("value"))
                        except (TypeError, ValueError):
                            _issue(issues, "error",
                                   f"Trade value is not a number: {path}")
                        else:
                            if value < 0:
                                _issue(issues, "error",
                                       f"Negative trade value: {path}")

    _progress("Checking printer ingredients...")
    for printer in PRINTER_TARGETS:
        rel = PRINTER_TARGETS[printer]["asset"]
        if not (package / rel).is_file():
            continue
        try:
            printer_recipes = effective_printer_recipes(
                printer, workspace, root)
        except (ValueError, OSError) as exc:
            _issue(issues, "warning",
                   f"Could not read {printer} recipes: {exc}")
            continue
        for item in printer_recipes:
            label = (item.get("display_name") or item.get("item_name")
                     or item.get("item_path") or "recipe")
            for ingredient in item.get("ingredients") or []:
                if _is_custom_item_path(ingredient.get("item_path")):
                    _issue(issues, "error",
                           f"{printer} recipe for {label} uses a modded item "
                           "as an ingredient.", rel)

    staged_stations = [station for station, rel in STATION_OUTPUT_LISTS.items()
                       if (package / rel).is_file()]
    if staged_stations:
        usage = recipe_usage_index(workspace, root)
        shared: list[str] = []
        station_outputs: dict[str, list[dict]] = {}
        batch_entries: list[dict] = []
        for station in staged_stations:
            try:
                outputs = list_station_outputs(station, workspace, root)
            except (ValueError, OSError) as exc:
                _issue(issues, "error",
                       f"Could not read {station} outputs: {exc}")
                continue
            station_outputs[station] = outputs
            for item in outputs:
                rel = str(item.get("asset_rel") or "")
                export = str(item.get("export") or "*")
                if not rel:
                    continue
                source = _staged_or_game(workspace, rel, root)
                batch_entries.append({
                    "key": f"{station}|{rel}|{export}",
                    "file": str(source),
                    "export": export,
                })
        _progress("Reading station recipes...")
        try:
            batch_recipes = read_recipes_batch(batch_entries)
        except (ValueError, OSError):
            batch_recipes = {}
        for station in staged_stations:
            outputs = station_outputs.get(station)
            if outputs is None:
                continue
            if not outputs:
                _issue(issues, "warning",
                       f"{station} has no output items.")
            seen_outputs: set[str] = set()
            for item in outputs:
                path = normalize_item_path(item.get("item_path"))
                name = item.get("display_name") or item.get("item_name") or path
                if path in seen_outputs:
                    _issue(issues, "error",
                           f"{station} lists the same output twice: {name}")
                seen_outputs.add(path)
                rel = str(item.get("asset_rel") or "")
                export = str(item.get("export") or "*")
                recipe = batch_recipes.get(f"{station}|{rel}|{export}")
                if recipe is None:
                    try:
                        recipe = read_station_recipe(
                            workspace, rel, export, root)
                    except (ValueError, OSError) as exc:
                        _issue(issues, "error",
                               f"Could not read the {name} recipe: {exc}")
                        continue
                if not recipe:
                    _issue(issues, "warning",
                           f"{name} is a {station} output but has no ingredients.")
                for ingredient in recipe:
                    if _is_custom_item_path(ingredient.get("item_path")):
                        _issue(issues, "error",
                               f"{name} uses a modded item as an ingredient.")
                    try:
                        count = float(ingredient.get("count") or 0)
                    except (TypeError, ValueError):
                        count = 0
                    if count <= 0:
                        _issue(issues, "error",
                               f"{name} has an ingredient with a non-positive count.")
                labels = [label for label in usage.get(path, [])
                          if label != station]
                if labels:
                    shared.append(f"{name} ({', '.join(labels)})")
        if shared:
            preview = "; ".join(shared[:8])
            if len(shared) > 8:
                preview += f"; and {len(shared) - 8} more"
            _issue(issues, "warning",
                   "These station outputs reuse a recipe that another printer or "
                   f"station also shows, so editing that recipe changes both: {preview}")

    station_lists = {*STATION_OUTPUT_LISTS.values(), *CONDENSER_PLANET_RELS,
                     SOIL_CONVERSION_TABLE}
    for rel in sorted({rel for editor in STATION_EDITORS.values()
                       for rel in editors.get(editor) or []}):
        text = str(rel).replace("\\", "/")
        if not text.casefold().endswith(".uasset") or text in station_lists:
            continue
        target = package / text
        if not target.is_file():
            _issue(issues, "warning",
                   f"Station recipe file is missing: {text}", text)
            continue
        try:
            recipe = read_asset_recipe(target, "*")
        except (ValueError, OSError) as exc:
            _issue(issues, "warning",
                   f"Could not read the station recipe asset {text}: {exc}", text)
            continue
        if not recipe:
            _issue(issues, "warning",
                   f"Station recipe asset has no ingredients: {text}", text)
        for ingredient in recipe:
            if _is_custom_item_path(ingredient.get("item_path")):
                _issue(issues, "error",
                       f"Station recipe asset uses a modded item as an "
                       f"ingredient: {text}", text)
            try:
                count = float(ingredient.get("count") or 0)
            except (TypeError, ValueError):
                count = 0
            if count <= 0:
                _issue(issues, "error",
                       f"Station recipe asset has a non-positive ingredient "
                       f"count: {text}", text)

    

    if "canisters" in editors:
        try:
            canisters = list_canister_capacities(workspace, root)
        except (ValueError, OSError) as exc:
            _issue(issues, "error", f"Could not read canister capacities: {exc}")
        else:
            for canister in canisters:
                if float(canister.get("capacity") or 0) <= 0:
                    _issue(issues, "error",
                           f"Canister capacity must be positive: {canister.get('name')}")

    for planet, rel in CONDENSER_PLANETS:
        target = package / rel
        if not target.is_file():
            continue
        try:
            air = _aoytrade_json("atmosphere-get", target)
        except (ValueError, OSError) as exc:
            _issue(issues, "error",
                   f"Could not read {planet}'s air: {exc}", rel)
            continue
        resources = air.get("resources") or []
        if not resources:
            _issue(issues, "error",
                   f"{planet} has no gases for the Atmospheric Condenser.",
                   rel)
        for item in resources:
            try:
                ppu = float(item.get("density") or 0.0) * 100.0
            except (TypeError, ValueError):
                ppu = -1.0
            if not math.isfinite(ppu) or ppu < 0 or ppu > CONDENSER_PPU_MAX:
                name = str(item.get("item_name") or "gas")
                _issue(issues, "error",
                       f"{planet}'s {name} amount must be between 0 and "
                       f"{CONDENSER_PPU_MAX} PPU.", rel)

    condenser = package / CONDENSER_ASSET
    if condenser.is_file():
        try:
            places = _space_gas_ppu(condenser)
        except (ValueError, OSError) as exc:
            places = {}
            _issue(issues, "error",
                   f"Could not read the condenser's gases: {exc}",
                   CONDENSER_ASSET)
        for place, gases in places.items():
            for gas, ppu in gases.items():
                if ppu < 0 or ppu > CONDENSER_PPU_MAX:
                    _issue(issues, "error",
                           f"{place}'s {gas} amount must be between 0 and "
                           f"{CONDENSER_PPU_MAX} PPU.", CONDENSER_ASSET)
        if (any(any(gases.values()) for gases in places.values())
                and not (package / CONDENSER_SCREEN_ASSET).is_file()):
            _issue(issues, "warning",
                   "The condenser's screen file is missing, so it will say "
                   "there is no gas on the Orbital Platform, Sun Room and "
                   "Unidentified Satellite.", CONDENSER_SCREEN_ASSET)

    if "catalog" in editors:
        for rel in editors.get("catalog") or []:
            target = package / rel
            if not target.is_file():
                continue
            value = _first_number_prop(target, "UnlockCost")
            if value is not None and value < 0:
                _issue(issues, "error",
                       f"Catalog cost is negative: {rel}")

    if "research" in editors:
        for rel in editors.get("research") or []:
            target = package / rel
            if not target.is_file():
                continue
            points = _first_number_prop(target, "TotalPointsPerInstance")
            seconds = _first_number_prop(target, "TotalResearchSecondsPerInstance")
            if points is not None and points < 0:
                _issue(issues, "error", f"Research bytes are negative: {rel}")
            if seconds is not None and seconds < 0:
                _issue(issues, "error", f"Research time is negative: {rel}")

    if "items" in editors:
        owned_items = {str(rel).replace("\\", "/")
                       for rel in (editors.get("items") or [])}
        _progress("Checking item edits...")
        try:
            item_data = item_editor_data(workspace, root)
        except (ValueError, OSError) as exc:
            _issue(issues, "error", f"Could not read item edits: {exc}")
        else:
            game_content = (get_extracted_game_path(root)
                            / "Astro" / "Content").resolve()
            for item in item_data.get("items", []):
                rel = str(item.get("asset_rel") or "")
                if rel not in owned_items:
                    continue
                label = (item.get("display_name")
                         or item.get("internal_name") or rel)
                if item.get("has_name") \
                        and not str(item.get("name_text") or "").strip():
                    _issue(issues, "warning",
                           f"Item display name is empty: {label}", rel)
                for key, text in (("category_sequence", "Category order"),
                                  ("variation_sequence", "Variant order")):
                    try:
                        value = int(item.get(key) or 0)
                    except (TypeError, ValueError):
                        value = 0
                    if value < 0:
                        _issue(issues, "error",
                               f"{text} is negative: {label}", rel)
                for key, text in (("icon_path", "menu icon"),
                                  ("category", "catalog category"),
                                  ("catalog_mesh", "catalog mesh")):
                    path = str(item.get(key) or "")
                    if not path:
                        continue
                    target = _object_path_content_file(path, game_content)
                    exists = target is not None and target.is_file()
                    if not exists and target is not None:
                        # Uploaded icons and other mod-owned assets live in
                        # the package, not the extracted game tree.
                        try:
                            rel_asset = target.relative_to(game_content)
                        except ValueError:
                            rel_asset = None
                        if rel_asset is not None:
                            exists = (package / "Astro" / "Content"
                                      / rel_asset).is_file()
                    if not exists:
                        _issue(issues, "warning",
                               f"Item {text} asset is missing: {label} "
                               f"({path})", rel)

    item_plan_path = workspace / ITEM_PLAN_FILE
    if item_plan_path.is_file():
        _progress("Checking custom items...")
        try:
            item_plan = json.loads(item_plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            _issue(issues, "error", f"Could not read the item plan: {exc}")
        else:
            entries = item_plan.get("items") if isinstance(item_plan, dict) else None
            if not isinstance(entries, list):
                _issue(issues, "error",
                       "The item plan does not contain an items list.")
            else:
                seen_ids: set[str] = set()
                seen_assets: set[str] = set()
                for entry in entries:
                    if not isinstance(entry, dict):
                        _issue(issues, "warning",
                               "Ignored a malformed custom item entry.")
                        continue
                    item_id = str(entry.get("id") or "").strip()
                    asset_rel = str(entry.get("asset_rel") or "").replace(
                        "\\", "/")
                    if not item_id:
                        _issue(issues, "error",
                               "A custom item has no id.")
                    elif item_id in seen_ids:
                        _issue(issues, "error",
                               f"Duplicate custom item id: {item_id}")
                    else:
                        seen_ids.add(item_id)
                    if asset_rel in seen_assets:
                        _issue(issues, "error",
                               f"Duplicate custom item asset: {asset_rel}")
                    elif asset_rel:
                        seen_assets.add(asset_rel)
                        target = package / asset_rel
                        if not target.is_file():
                            _issue(issues, "error",
                                   f"Custom item asset is missing: {asset_rel}")
                    template_rel = str(entry.get("template_rel") or "").replace(
                        "\\", "/")
                    if template_rel and not _game_content_file(
                            template_rel, root).is_file():
                        _issue(issues, "warning",
                               f"Custom item template is missing: {template_rel}")

    plan_path = workspace / ".aoy_missions.json"
    if plan_path.is_file():
        try:
            plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
            if isinstance(plan_data, dict):
                missions = plan_data.get("missions")
            else:
                missions = plan_data
            if not isinstance(missions, list):
                raise ValueError("mission plan must contain a list of missions")
            ids: set[str] = set()
            for mission in missions:
                if not isinstance(mission, dict):
                    continue
                mission_id = str(mission.get("id") or "").strip()
                if mission_id:
                    if mission_id in ids:
                        _issue(issues, "warning",
                               f"Duplicate mission ID: {mission_id}")
                    ids.add(mission_id)
            for mission in missions:
                if not isinstance(mission, dict):
                    _issue(issues, "error", "Mission plan contains a non-object entry.")
                    continue
                mission_id = str(mission.get("id") or "").strip()
                if not mission_id:
                    _issue(issues, "error", "A mission has no ID.")
                if not str(mission.get("title") or "").strip():
                    _issue(issues, "warning",
                           f"Mission {mission_id or '(no ID)'} has no title.")
                for task in mission.get("tasks") or []:
                    try:
                        value = float(task.get("value") or 0)
                    except (TypeError, ValueError):
                        value = 0
                    if value <= 0:
                        _issue(issues, "warning",
                               f"Mission {mission_id or '(no ID)'} has a task "
                               "with a non-positive value.")
                for reward in mission.get("rewards") or []:
                    try:
                        count = float(reward.get("count") or 0)
                    except (TypeError, ValueError):
                        count = 0
                    if count <= 0:
                        _issue(issues, "warning",
                               f"Mission {mission_id or '(no ID)'} has a reward "
                               "with a non-positive count.")
                for dependency in mission.get("dependencies") or []:
                    if str(dependency) not in ids:
                        _issue(issues, "warning",
                               f"Mission {mission_id or '(no ID)'} depends on "
                               f"an unknown or later mission: {dependency}")
        except (OSError, ValueError) as exc:
            _issue(issues, "error", f"Could not read the mission plan: {exc}")

    root_known = {SELECT_MARKER, LEGACY_UNDO_DIR, WORKSPACE_EDITORS_FILE,
                  COMPAT_FILE,
                  ".aoy_missions.json", "versions", package_name,
                  "local"}              # Pictures painted onto custom items.
    try:
        for entry in workspace.iterdir():
            if entry.name not in root_known and not entry.name.startswith("."):
                _issue(issues, "warning",
                       f"Unexpected file or folder at the workspace root: {entry.name}")
    except OSError:
        pass

    if _find_repak() is None:
        _issue(issues, "warning",
               "repak was not found; Export needs it to build the .pak file.")
    return {
        "issues": issues,
        "fixed": fixed,
        "checked_assets": checked_assets,
        "priority": priority,
        "package": package_name,
    }


def index_game_assets(root: str | Path | None = None) -> list[str]:
    extracted = get_extracted_game_path(root)
    if not extracted.is_dir():
        return []
    found: set[str] = set()
    for file in sorted(extracted.rglob("*.uasset")):
        if file.is_symlink() or not file.is_file():
            continue
        try:
            found.add(file.resolve().relative_to(extracted).as_posix())
        except (ValueError, OSError):
            continue
    return sorted(found)


def override_asset_from_game(workspace_path: str | Path, game_rel: str | Path,
                             root: str | Path | None = None,
                             mirror: bool = False) -> list[str]:
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = workspace / package_name
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")
    extracted = get_extracted_game_path(root)
    src = (extracted / Path(game_rel)).resolve()
    try:
        src.relative_to(extracted)
    except (ValueError, OSError) as exc:
        raise ValueError(f"Game asset is outside the extracted game files: {game_rel}") from exc
    if src.is_symlink() or not src.is_file() or src.suffix.lower() != ".uasset":
        raise FileNotFoundError(f"Game asset not found: {game_rel}")
    rel_parts = src.relative_to(extracted).parts
    if mirror and len(rel_parts) >= 3 and rel_parts[0] == "Astro" and rel_parts[1] == "Content":
        dest_dir = package / Path(*rel_parts[:-1])
    elif mirror and rel_parts and rel_parts[0] == "Game":
        dest_dir = package / "Astro" / "Content" / Path(*rel_parts[1:-1])
    elif mirror:
        dest_dir = package / "Astro" / "Content" / Path(*rel_parts[:-1])
    elif rel_parts and rel_parts[0] == "Game":
        dest_dir = package / "Game" / "Mods" / metafile.get("mod_name") / Path(*rel_parts[1:-1])
    else:
        dest_dir = package / "Game" / "Mods" / metafile.get("mod_name") / Path(*rel_parts[:-1])
    dest_dir.mkdir(parents=True, exist_ok=True)
    for sibling in src.parent.glob(src.stem + ".*"):
        if sibling.is_symlink() or not sibling.is_file():
            continue
        shutil.copy2(sibling, dest_dir / sibling.name)
    dest_uasset = dest_dir / (src.stem + ".uasset")
    ref = _asset_ref_from_file(package, dest_uasset)
    return [ref] if ref else []


def build_integrator_entries(item_types: Sequence[str],
                             blueprints: Sequence[str]) -> dict:
    entries: dict = {}
    clean_it = sorted({ref for ref in item_types if isinstance(ref, str) and ref.startswith("/Game/")})
    if clean_it:
        entries[MASTER_ITEM_LIST] = {"ItemTypes": clean_it}
        # Registering the item as known at game start keeps it visible in the
        # printer drum instead of waiting for a research unlock that cannot exist.
        entries[KNOWN_ITEM_LIST] = {"ItemTypes": clean_it}
    small: list[str] = []
    medium: list[str] = []
    large: list[str] = []
    for ref in sorted({ref for ref in blueprints if isinstance(ref, str) and ref.startswith("/Game/")}):
        leaf = ref.rsplit("/", 1)[-1]
        match = re.search(r"_T(\d+)(?:_|$)", leaf)
        tier = int(match.group(1)) if match else 1
        if tier <= 1:
            small.append(ref)
        elif tier == 2:
            medium.append(ref)
        else:
            large.append(ref)
    if small:
        entries[PRINTER_T1_SMALL] = {"PrinterComponent.Blueprints": small}
    if medium:
        entries[PRINTER_T2_MEDIUM] = {"PrinterComponent.Blueprints": medium}
    if large:
        entries[PRINTER_T3_LARGE] = {"PrinterComponent.Blueprints": large}
    return entries


def rebuild_integrator(workspace_path: str | Path,
                       root: str | Path | None = None) -> dict:
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    package = workspace / package_name
    if not package.is_dir():
        raise FileNotFoundError(f"Package folder not found: {package}")
    item_types, blueprints = scan_mod_assets(package)
    managed = build_integrator_entries(item_types, blueprints)

    metadata_path = package / "metadata.json"
    metadata: dict = {}
    if metadata_path.is_file():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read mod metadata: {metadata_path}") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"Mod metadata must contain a JSON object: {metadata_path}")
    metadata.setdefault("sync", "serverclient")
    metadata.pop("astro_build", None)
    integrator = metadata.get("integrator")
    if not isinstance(integrator, dict):
        integrator = {}
    item_entries = integrator.get("item_list_entries")
    if not isinstance(item_entries, dict):
        item_entries = {}
    # Union the auto-scanned entries with anything the user set by hand (e.g. the
    # printer editor's additions), so neither overwrites the other.
    for target, props in managed.items():
        existing = item_entries.get(target)
        if not isinstance(existing, dict):
            existing = {}
        for prop, refs in props.items():
            current = existing.get(prop)
            if not isinstance(current, list):
                current = []
            existing[prop] = sorted(
                {ref for ref in current if isinstance(ref, str)} | set(refs))
        item_entries[target] = existing
    integrator["item_list_entries"] = item_entries
    metadata["integrator"] = integrator
    metadata.update({
        "schema_version": 2,
        "name": metafile.get("mod_name"),
        "mod_id": metafile.get("mod_name"),
        "version": metafile.get("version"),
    })
    _write_json(metadata_path, metadata)
    return integrator


TRADE_VALUE_TABLE_LEAF = "ItemTradeValueTable"
SCRAP_CONVERSION_TABLE = "Astro/Content/Globals/ScrapConversionTable.uasset"


def pretty_item_name(leaf: str) -> str:
    text = leaf.strip()
    if text in ITEM_NAME_OVERRIDES:
        return ITEM_NAME_OVERRIDES[text]
    if text in ASSET_NAME_OVERRIDES:
        return ASSET_NAME_OVERRIDES[text]
    text = re.sub(r"^(ItemType)[_ ]?", "", text)
    text = re.sub(r"[_\s]+IT$", "", text)
    text = text.replace("_", " ")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return ITEM_NAME_OVERRIDES.get(text, text) or leaf


ASSET_NAME_OVERRIDES = {
    "BreadboardPrinter_T1": "Small Printer",
    "BreadboardPrinter_T2": "Medium Printer",
    "BreadboardPrinter_T3": "Large Printer",
    "BreadboardPrinter_T2_Starter": "Starting Medium Printer",
    "Printer_Breadboards_T1": "Small Printer",
    "Printer_Breadboards_T2": "Medium Printer",
    "Printer_Breadboards_T3": "Large Printer",
    "Printer_Breadboards_T2_Starter": "Starting Medium Printer",
    "Oxygenator_T1": "Portable Oxygenator",
    "Oxygenator_T2": "Oxygenator",
    "Oxygenator_T2_Starter": "Oxygenator",
    "Oxygenator_T2_Starter_IT": "Oxygenator",
    "Breadboard_Tier2": "Medium Platform B",
    "Breadboard_Tier2_Starter": "Starting Platform",
    "Breadboard_T2_Starter": "Starting Platform",
    "Breadboard_Tier3": "Large Platform B",
    "Generator_Small": "Small Generator",
    "Generator_Medium": "Medium Generator",
    "Solar_Small": "Small Solar Panel",
    "Solar_Medium": "Medium Solar Panel",
    "Solar_Large_BP": "Large Solar Panel",
    "Solar_Array_T4": "Solar Array",
    "Small_Wind": "Small Wind Turbine",
    "Wind_Medium": "Medium Wind Turbine",
    "Wind_Large_BP": "Large Wind Turbine",
    "Wind_XL_BP": "XL Wind Turbine",
    "RTG_Base": "RTG",
    "RTG_T1_BP": "Portable RTG",
    "Battery": "Small Battery",
    "Battery_Medium": "Medium Battery",
    "Battery_Large_BP": "Large Battery",
    "BackpackRail": "Backpack",
}

TAPPABLE_NAME_OVERRIDES = {
    "TappablePOI_Arid_Round_a": "Cactile Plant",
    "TappablePOI_Exotic_Rolling_a": "Stretchpetal Plant",
    "TappablePOI_Radiated_Dunes_a": "Honeypot Plant",
    "TappablePOI_Terran_Forests_a": "Plumefir Plant",
    "TappablePOI_Tundra_Thawed_a": "Pricklepod Plant",
    "Seed_Tappable_Arid_Cactus_a": "Cactile Seed",
    "Seed_Tappable_Exotic_Tree_a": "Stretchpetal Seed",
    "Seed_Tappable_Radiated_Tree_a": "Honeypot Seed",
    "Seed_Tappable_Terran_Tree_a": "Plumefir Seed",
    "Seed_Tappable_Tundra_Plant_a": "Pricklepod Seed",
    "Seed_Tappable_Tundra_a": "Pricklepod Seed",
}


def friendly_asset_name(base: str) -> str:
    """Readable name for a staged workspace asset base."""
    name = str(base or "")
    return ASSET_NAME_OVERRIDES.get(name) or pretty_item_name(name)


def tappable_display_name(stem: str) -> str:
    """Readable plant name such as 'Terran Tree Seed'."""
    name = str(stem or "")
    if name in TAPPABLE_NAME_OVERRIDES:
        return TAPPABLE_NAME_OVERRIDES[name]
    if name.startswith("Seed_Tappable_"):
        body = name[len("Seed_Tappable_"):]
        if body.endswith("_a"):
            body = body[:-2]
        return f"{pretty_item_name(body)} Seed"
    if name.startswith("TappablePOI_"):
        body = name[len("TappablePOI_"):]
        if body.endswith("_a"):
            body = body[:-2]
        return f"{pretty_item_name(body)} Plant"
    return pretty_item_name(name)


def tappable_item_display_name(item_name: str) -> str:
    name = str(item_name or "")
    if name.startswith("ItemType_"):
        name = name[len("ItemType_"):]
    return tappable_display_name(name)


ITEM_NAME_OVERRIDES = {
    "Nano Carbon Alloy": "Nanocarbon Alloy",
    "NanoCarbonAlloy": "Nanocarbon Alloy",
    "RTG_T1_IT": "RTG",
    "Object_Ball_Beach_LargeB_IT": "Beach Ball",
    "ItemType_Seed_SuperRose": "Hybrid Rose Seed",
    "ItemType_Firework_Rocket_Base_Red": "Red Firework",
    "ItemType_Firework_Rocket_Base_Orange": "Orange Firework",
    "ItemType_Firework_Rocket_Base_Yellow": "Yellow Firework",
    "ItemType_Firework_Rocket_Base_Green": "Green Firework",
    "ItemType_Firework_Rocket_Base_Blue": "Blue Firework",
    "ItemType_Firework_Rocket_Base_Teal": "Teal Firework",
    "ItemType_Firework_Rocket_Base_Violet": "Violet Firework",
    "Repackager_T1": "Packager",
    "ConsumableJumpjet_IT": "Solid-Fuel Jumpjet",
    "Fuel": "Hydrazine",
    "SmelterSmall": "Portable Smelting Furnace",
    "GravitySphere_Large_IT": "Gravity Globe",
    "Shelter_T2_GW_FinalEncounter_IT": "Shelter",
    "ItemType_Wrecked_T2_Printer": "Wrecked Medium Printer",
    "ItemType_Wrecked_RoverT3": "Wrecked Large Rover",
}


def _dotnet() -> str:
    """The dotnet command, including the copy the Linux installer adds."""
    windows = sys.platform.startswith("win")
    local = Path.home() / ".dotnet" / ("dotnet.exe" if windows else "dotnet")
    if not windows and local.is_file():
        return str(local)
    found = shutil.which("dotnet")
    if found:
        return found
    return str(local) if local.is_file() else "dotnet"


def _find_aoytrade() -> Path | None:
    """Locate the optional AOYTrade UAssetAPI helper (built via dotnet)."""
    base = Path(__file__).resolve().parent
    for candidate in (
        base / "local" / "AOYTrade" / "AOYTrade.dll",
        base / "tools" / "AOYTrade" / "bin" / "Release" / "net8.0" / "AOYTrade.dll",
    ):
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def _uassetapi_mutate(op: str, uasset_path: str | Path, *op_args: str | int | float) -> None:
    """Apply a trade mutation through the AOYTrade UAssetAPI helper.

    Raises ValueError on domain errors (unknown section/item, bad value)
    and OSError when the helper is unavailable or fails.
    """
    tool = _find_aoytrade()
    if tool is None:
        raise OSError(
            "AOYTrade helper not available - install dotnet and rerun the installer "
            "to build local/AOYTrade."
        )
    asset = Path(uasset_path).expanduser().resolve()
    cmd = [_dotnet(), str(tool), op, str(asset), *(str(a) for a in op_args)]
    try:
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"AOYTrade helper failed: {exc}") from exc
    if result.returncode == 0:
        return
    if result.returncode == 4:
        detail = result.stderr.strip().splitlines()
        raise ValueError(detail[-1] if detail else f"AOYTrade {op} failed")
    raise OSError(f"AOYTrade {op} failed: {result.stderr.strip()[-500:]}")


def read_trade_sections(uasset_path: str | Path) -> list[dict]:
    """Read trade sections through the AOYTrade UAssetAPI helper."""
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    api_sections = _uassetapi_sections(asset)
    if api_sections is None:
        raise OSError(
            "AOYTrade helper not available - install dotnet and rerun the installer "
            "to build local/AOYTrade."
        )
    try:
        sections = [_section_from_api(entry) for entry in api_sections]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Could not read trade sections: {exc}") from exc
    if not sections:
        raise ValueError(f"No trade value map found in: {asset.name}")
    return sections


def trade_section_label(names=None, imports=None, key_ref=None, text=None) -> str:
    if text is None and names is not None and imports is not None and key_ref is not None:
        if -len(imports) <= key_ref <= 1 and key_ref < 0:
            _, oname, _ = imports[-key_ref - 1]
            if 0 <= oname < len(names) and names[oname]:
                text = names[oname]
                if text.endswith("_C"):
                    text = text[:-2]
    if text:
        for keyword, label in (("Scrap", "Scrap"), ("Astronium", "Astronium"),
                               ("FaultFinder", "Fault Finder")):
            if keyword.lower() in text.lower():
                return label
        return pretty_item_name(text)
    return "Section"


def _uassetapi_sections(uasset_path: str | Path) -> list | None:
    """Read trade sections through the AOYTrade UAssetAPI helper.

    Returns the tool's section list, or None when the helper is not
    built/available so callers fall back to the built-in reader.
    """
    asset = Path(uasset_path).expanduser().resolve()
    try:
        data = _aoytrade_json("sections", asset, timeout=180)
    except (OSError, ValueError):
        return None
    sections = data.get("sections")
    return sections if isinstance(sections, list) else None


def _section_from_api(entry: dict) -> dict:
    key_ref = int(entry["key_ref"])
    rows = []
    for row in entry.get("rows", []):
        ref = int(row["item_ref"])
        name = str(row["item_name"])
        rows.append({
            "display": pretty_item_name(name),
            "leaf": name,
            "ref": ref,
            "path": str(row.get("item_path") or ""),
            "value": float(row["value"]),
            "key": (key_ref, ref),
        })
    return {
        "key_ref": key_ref,
        "label": trade_section_label(text=str(entry.get("key_name") or "")),
        "key_path": str(entry.get("key_path") or ""),
        "key_name": str(entry.get("key_name") or ""),
        "count": len(rows),
        "rows": rows,
    }


def _resolve_item_ref(item: str | int, uasset_path: str | Path) -> int:
    if isinstance(item, bool):
        raise ValueError(f"Unknown item: {item!r}")
    if isinstance(item, int):
        if item != 0:
            return item
        raise ValueError(f"Unknown item reference: {item!r}")
    asset = Path(uasset_path).expanduser().resolve()
    tool = _find_aoytrade()
    if tool is None:
        raise OSError(
            "AOYTrade helper not available - install dotnet and rerun the installer "
            "to build local/AOYTrade."
        )
    try:
        result = subprocess.run([_dotnet(), str(tool), "resolve", str(asset), item],
                                capture_output=True, encoding="utf-8",
                                errors="replace", timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"AOYTrade helper failed: {exc}") from exc
    if result.returncode == 0:
        try:
            return int(json.loads(result.stdout)["item_ref"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            pass
    detail = result.stderr.strip().splitlines()
    raise ValueError(detail[-1] if detail else f"Item is not referenced by this file: {item!r}")


def add_trade_row(uasset_path: str | Path, section_index: int,
                  item: str | int, value: float) -> list[dict]:
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    if not 0 <= section_index < len(sections):
        raise ValueError(f"No such trade section: {section_index}")
    section = sections[section_index]
    ref = _resolve_item_ref(item, asset)
    if not isinstance(value, (int, float)) or not 0 <= float(value) <= 1000000:
        raise ValueError(f"Bad trade value: {value!r}")
    if any(row["ref"] == ref for row in section["rows"]):
        raise ValueError("That item is already in this section.")
    _uassetapi_mutate("add-row", asset, section["key_ref"], ref, float(value))
    before = {(row["ref"], row["value"]) for sec in sections for row in sec["rows"]}
    return _verify_trade_write(asset, [s["count"] for s in sections[:section_index]]
                               + [sections[section_index]["count"] + 1]
                               + [s["count"] for s in sections[section_index + 1:]],
                               before)


def add_trade_section(uasset_path: str | Path, key_item: str | int,
                      value: float = 0.0) -> list[dict]:
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    try:
        key_ref = _resolve_item_ref(key_item, asset)
    except ValueError:
        if not isinstance(key_item, str) or not key_item.startswith("/Game/"):
            raise
        imported = _aoytrade_json("add-import", asset, key_item)
        key_ref = int(imported.get("item_ref", 0))
        if key_ref == 0:
            raise ValueError(f"Could not import trade category item: {key_item}")
    if any(sec["key_ref"] == key_ref for sec in sections):
        raise ValueError("That section already exists.")
    if not isinstance(value, (int, float)) or not 0 <= float(value) <= 1000000:
        raise ValueError(f"Bad trade value: {value!r}")
    _uassetapi_mutate("add-section", asset, key_ref)
    before = {(row["ref"], row["value"]) for sec in sections for row in sec["rows"]}
    return _verify_trade_write(asset, [s["count"] for s in sections] + [0], before)


def remove_trade_row(uasset_path: str | Path, section_index: int,
                     item: str | int) -> list[dict]:
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    if not 0 <= section_index < len(sections):
        raise ValueError(f"No such trade section: {section_index}")
    section = sections[section_index]
    ref = _resolve_item_ref(item, asset)
    matches = [row for row in section["rows"] if row["ref"] == ref]
    if not matches:
        raise ValueError("That item is not in this section.")
    victim = matches[0]
    _uassetapi_mutate("remove-row", asset, section["key_ref"], ref)
    before = {(row["ref"], row["value"]) for sec in sections for row in sec["rows"]}
    before.discard((victim["ref"], victim["value"]))
    return _verify_trade_write(asset, [s["count"] - (1 if s is section else 0) for s in sections],
                               before)


def remove_trade_section(uasset_path: str | Path, section_index: int) -> list[dict]:
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    if not 0 <= section_index < len(sections):
        raise ValueError(f"No such trade section: {section_index}")
    if len(sections) <= 1:
        raise ValueError("Cannot remove the last remaining section.")
    victim = sections[section_index]
    _uassetapi_mutate("remove-section", asset, victim["key_ref"])
    before = {(row["ref"], row["value"]) for sec in sections for row in sec["rows"]}
    before -= {(row["ref"], row["value"]) for row in victim["rows"]}
    return _verify_trade_write(asset, [s["count"] for i, s in enumerate(sections) if i != section_index],
                               before)


def add_trade_rows_bulk(uasset_path: str | Path, section_index: int,
                        rows: Sequence[dict]) -> list[dict]:
    """Append many trades at once (one load+save), importing missing items.

    Each row is {"name": ..., "path": "/Game/.../Name/Name", "value": float}.
    Rows already present in the section are skipped.
    """
    import tempfile
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    if not 0 <= section_index < len(sections):
        raise ValueError(f"No such trade section: {section_index}")
    section = sections[section_index]
    existing = {row["leaf"] for row in section["rows"]}
    prepared: list[dict] = []
    for row in rows:
        name = str(row.get("name") or "")
        path = str(row.get("path") or "")
        value = row.get("value", 0.5)
        if not name or not path or name in existing:
            continue
        if not isinstance(value, (int, float)) or not 0 <= float(value) <= 1000000:
            continue
        existing.add(name)
        prepared.append({"path": path, "value": float(value)})
    if not prepared:
        return sections
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(prepared, fh)
        rows_file = Path(fh.name)
    try:
        result = _aoytrade_json("add-rows", asset, section["key_ref"], rows_file)
    finally:
        rows_file.unlink(missing_ok=True)
    added = int(result.get("added_count", 0))
    expected = [s["count"] + (added if i == section_index else 0)
                for i, s in enumerate(sections)]
    return _verify_trade_write(asset, expected)


def _verify_trade_write(asset: Path, expected_counts: list[int],
                        must_keep: set[tuple[int, float]] | None = None) -> list[dict]:
    check = read_trade_sections(asset)
    if [s["count"] for s in check] != expected_counts:
        raise ValueError("Write verification failed, file may be damaged.")
    if must_keep is not None:
        after = {(row["ref"], row["value"]) for sec in check for row in sec["rows"]}
        if not must_keep <= after:
            raise ValueError("Write verification failed, file may be damaged.")
    return check


def write_trade_values(uasset_path: str | Path, changes: dict) -> list[dict]:
    """Write trade values.

    changes maps (section_key_ref, item_ref) tuples to new float values.
    """
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    sections = read_trade_sections(asset)
    by_key: dict = {}
    for section in sections:
        for row in section["rows"]:
            by_key[row["key"]] = row
    norm: dict = {}
    for key, value in changes.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ValueError(f"Trade keys must be (section_key_ref, item_ref) tuples, got: {key!r}")
        row = by_key.get(key)
        if row is None:
            raise ValueError(f"Unknown trade value key: {key!r}")
        if not isinstance(value, (int, float)) or not 0 <= float(value) <= 1000000:
            raise ValueError(f"Bad trade value for {key!r}: {value!r}")
        norm[row["key"]] = float(value)
    triplets = [(sec, item, val) for (sec, item), val in norm.items()]
    if triplets:
        _uassetapi_mutate("set-values", asset, *[v for t in triplets for v in t])
    try:
        after_rows = []
        for section in read_trade_sections(asset):
            after_rows.extend(section["rows"])
    except ValueError as exc:
        raise ValueError(f"Write verification failed, file may be damaged: {exc}") from exc
    after = {row["key"]: row["value"] for row in after_rows}
    if len(after_rows) != sum(len(s["rows"]) for s in sections) or any(
            abs(after[row["key"]] - norm.get(row["key"], row["value"])) > 1e-6
            for sec in sections for row in sec["rows"]):
        raise ValueError("Write verification failed, file may be damaged.")
    return after_rows


def set_trade_order(uasset_path: str | Path,
                    ordered_sections: Sequence[dict]) -> list[dict]:
    """Reorder a trade table's sections and rows to match the given order.

    UE's TMap iterates its element array in insertion order, so rewriting the
    map entries in this order changes the order the game walks them. The input
    is a list of {"key_ref": int, "rows": [{"ref": int}, ...]}.
    """
    asset = Path(uasset_path).expanduser().resolve()
    uexp_path = asset.with_suffix(".uexp")
    if asset.suffix.lower() != ".uasset" or not uexp_path.is_file():
        raise ValueError(f"Trade table needs its .uasset + .uexp pair: {asset}")
    payload = []
    for section in ordered_sections:
        key_ref = section.get("key_ref")
        if not isinstance(key_ref, int):
            continue
        items = [row["ref"] for row in section.get("rows", [])
                 if isinstance(row.get("ref"), int)]
        payload.append({"key_ref": key_ref, "items": items})
    if not payload:
        return read_trade_sections(asset)
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(payload, fh)
        order_file = Path(fh.name)
    try:
        _aoytrade_json("trade-set-order", asset, order_file)
    finally:
        order_file.unlink(missing_ok=True)
    return read_trade_sections(asset)


def export_trade_preset(uasset_path: str | Path, name: str = "Preset") -> dict:
    """Dump a trade table as a portable, name-based preset dict.

    Presets store section/item names (not raw import refs) so they can be
    applied to any mod. Returns {"name":..., "sections": {label: {leaf: value}}}.
    """
    sections = read_trade_sections(uasset_path)
    out: dict = {"name": name.strip() or "Preset", "sections": {}}
    for section in sections:
        row_map: dict[str, float] = {}
        for row in section["rows"]:
            row_map[row["leaf"]] = row["value"]
        out["sections"][section["label"]] = row_map
    return out


def import_trade_preset(uasset_path: str | Path, preset: dict) -> list[dict]:
    """Apply a name-based preset dict to a trade table.

    Only matches sections/items the target table already has (by display
    label and item leaf/display name); unknown ones are skipped, not added.
    Returns the resulting rows.
    """
    asset = Path(uasset_path).expanduser().resolve()
    sections = read_trade_sections(asset)
    wanted = preset.get("sections") or {}
    changes: dict = {}
    for section in sections:
        spec = wanted.get(section["label"])
        if not isinstance(spec, dict):
            continue
        for row in section["rows"]:
            if row["leaf"] in spec:
                val = spec[row["leaf"]]
            elif row["display"] in spec:
                val = spec[row["display"]]
            else:
                continue
            if not isinstance(val, (int, float)) or not 0 <= float(val) <= 1000000:
                continue
            changes[row["key"]] = float(val)
    if not changes:
        raise ValueError("Preset matched no existing trade values in the current mod.")
    return write_trade_values(asset, changes)


def find_trade_value_table(root: str | Path | None = None) -> str | None:
    extracted = get_extracted_game_path(root)
    direct = extracted / "Astro" / "Content" / "Globals" / (TRADE_VALUE_TABLE_LEAF + ".uasset")
    try:
        if direct.is_file() and not direct.is_symlink():
            return direct.resolve().relative_to(extracted).as_posix()
    except (ValueError, OSError):
        pass
    for rel in index_game_assets(root):
        if Path(rel).stem == TRADE_VALUE_TABLE_LEAF:
            return rel
    return None


RESOURCE_TRADE_CATEGORIES = ("Minables", "Intermediates", "Composites", "Gases")


def _scrap_conversion_values(root: str | Path | None = None) -> dict[str, tuple[str, float]]:
    """Map item path -> (item name, scrap value) from ScrapConversionTable."""
    extracted = get_extracted_game_path(root)
    asset = extracted / SCRAP_CONVERSION_TABLE
    if not asset.is_file():
        return {}
    values: dict[str, tuple[str, float]] = {}
    for item in _aoytrade_json("scrap-table", asset).get("items", []):
        if not isinstance(item, dict):
            continue
        name = str(item.get("item_name") or "").removeprefix("Default__")
        path = normalize_item_path(item.get("item_path"))
        try:
            value = float(item.get("value"))
        except (TypeError, ValueError):
            continue
        if name and path.startswith("/Game/"):
            values[path] = (name, value)
    return values


def _t1_packaged_items(root: str | Path | None = None) -> list[dict]:
    """Items whose packaged form is a T1 package (from the package catalog).

    Uses the catalog's own imports, so each item's object path is exactly the
    one the game references.
    """
    extracted = get_extracted_game_path(root)
    asset = (extracted / "Astro" / "Content" / "Items" / "Packages"
             / "DeployableItemPackageCatalog.uasset")
    if not asset.is_file():
        return []
    imports = _aoytrade_json("imports", asset).get("imports", [])

    def resolve(ref):
        try:
            index = -int(ref) - 1
        except (TypeError, ValueError):
            return {}
        return imports[index] if 0 <= index < len(imports) else {}

    found: list[dict] = []
    seen: set[str] = set()
    for row in _aoytrade_json("dump", asset).get("rows", []):
        prop = row.get("prop") or {}
        if prop.get("name") != "OverrideCustomPackagesForItems":
            continue
        for entry in prop.get("entries", []):
            item = resolve(entry.get("key", {}).get("value"))
            package = resolve(entry.get("value", {}).get("value"))
            name = item.get("item_name") or ""
            path = item.get("object_path") or ""
            package_name = package.get("item_name") or ""
            if (name and path and not name.startswith("Default__")
                    and package_name.startswith("PackagedItem_T1")
                    and path not in seen):
                seen.add(path)
                found.append({"name": name, "path": path})
    return found


PSEUDO_RESOURCE_BOOL_PROPS = ("IsPower", "IsOxygen")


def _pseudo_resource_items(root: str | Path | None = None) -> set[str]:
    """Item names that are resource *types* rather than physical items.

    The game marks these with an IsPower/IsOxygen bool on their item-type asset
    (Power, Oxygen, Stored_Oxygen). They are not tradeable objects, so the bulk
    add skips them to avoid blank/useless trade rows.
    """
    extracted = get_extracted_game_path(root)
    base = extracted / "Astro" / "Content" / "Items" / "ItemTypes"
    if not base.is_dir():
        return set()
    try:
        data = _aoytrade_json("scan-bools", base, *PSEUDO_RESOURCE_BOOL_PROPS)
    except (ValueError, OSError):
        return set()
    names: set[str] = set()
    for hit in data.get("hits", []):
        file = str(hit.get("file") or "")
        if file:
            names.add(Path(file).stem.casefold())
    return names


def resource_trade_items(root: str | Path | None = None) -> list[dict]:
    """Resource/craftable items plus items whose packaged form is a T1 package.

    Trade values mirror the game's Scrap section: 2x the item's
    ScrapConversionTable value. Items without a scrap value default to 0.5.
    """
    extracted = get_extracted_game_path(root)
    pseudo, scrap, packaged = _all_at_once(
        lambda read: read(root),
        (_pseudo_resource_items, _scrap_conversion_values, _t1_packaged_items))
    scrap_by_name: dict[str, tuple[str, float]] = {}
    for _path, (scrap_name, scrap_value) in scrap.items():
        scrap_by_name.setdefault(scrap_name.casefold(), (scrap_name, scrap_value))
    items: dict[str, dict] = {}

    def add(name: str, path: str) -> None:
        key = name.casefold()
        if not name or not path or key in items or name.startswith("Default__"):
            return
        if key in pseudo:
            return
        hit = scrap.get(path) or scrap_by_name.get(key)
        value = round(hit[1] * 2.0, 6) if hit else 0.5
        items[key] = {"name": name, "path": path, "value": value,
                      "scrap": hit[1] if hit else None}

    base = extracted / "Astro" / "Content" / "Items" / "ItemTypes"
    for category in RESOURCE_TRADE_CATEGORIES:
        folder = base / category
        if not folder.is_dir():
            continue
        for file in sorted(folder.glob("*.uasset")):
            if file.is_symlink() or not file.is_file():
                continue
            add(file.stem,
                f"/Game/Items/ItemTypes/{category}/{file.stem}/{file.stem}")

    for path, (name, _scrap_value) in scrap.items():
        if "/Game/Items/ItemTypes/" in path:
            add(name, path)

    for entry in packaged:
        add(entry["name"], entry["path"])

    result = sorted(items.values(), key=lambda entry: entry["name"].casefold())
    names = item_display_names(result, root)
    for entry in result:
        package = entry["path"].rsplit("/", 1)[0]
        entry["display_name"] = (names.get(package)
                                 or pretty_item_name(entry["name"]))
    return result


PRINTER_TARGETS: dict[str, dict[str, str]] = {
    "Backpack Printer": {
        "metadata_key": PRINTER_BACKPACK,
        "asset": "Astro/Content/Items/BackpackRail.uasset",
        "prop": "Printer_GEN_VARIABLE.Blueprints",
    },
    "Small Printer (T1)": {
        "metadata_key": PRINTER_T1_SMALL,
        "asset": "Astro/Content/Components_Small/Printer_Breadboards_T1.uasset",
        "prop": "Printer_GEN_VARIABLE.Blueprints",
    },
    "Medium Printer (T2)": {
        "metadata_key": PRINTER_T2_MEDIUM,
        "asset": "Astro/Content/Components_Medium/Printer_Breadboards_T2.uasset",
        "prop": "Printer_GEN_VARIABLE.Blueprints",
    },
    "Large Printer (T3)": {
        "metadata_key": PRINTER_T3_LARGE,
        "asset": "Astro/Content/Components_Large/Printer_Breadboards_T3.uasset",
        "prop": "Printer_GEN_VARIABLE.Blueprints",
    },
}

PRINTER_INGREDIENT_SKIP = ("ItemCatalogData", "ResearchSubjectDefinition")


# Helper commands that only read, so the same question has the same answer
# until one of the files behind it changes.
HELPER_READS = frozenset((
    "atmosphere-get", "audit-assets", "catalog", "catalog-scan",
    "category-scan", "display-names", "dump", "generators", "imports",
    "item-scan", "plants", "power-scan", "printer", "recipe", "recipe-batch",
    "research-scan", "scan-bools", "scrap-table", "sections", "soil-table",
    "station-outputs"))
HELPER_MEMORY_LIMIT = 600       # Remembered answers kept per game version.
_helper_locks: dict[str, threading.Lock] = {}
_helper_guard = threading.Lock()


def _file_mark(path: Path) -> list:
    """What changes about a file (and its .uexp half) when it is edited."""
    marks = []
    for part in (path, path.with_suffix(".uexp")):
        try:
            stat = part.stat()
            marks.append([stat.st_mtime_ns, stat.st_size])
        except OSError:
            marks.append(None)
    return marks


def _game_memory_dir(tool: Path | None = None) -> Path | None:
    """Where facts about this game version are kept, or None if unsure.

    The extracted game files are only rewritten when Astroneer updates, which
    also rewrites their stamp. A new stamp or helper gets a new folder.
    """
    extracted = get_extracted_game_path()
    try:
        stamp = (extracted / ".pak_stamp.json").read_bytes()
    except OSError:
        return None
    tool = tool or _find_aoytrade()
    seen = json.dumps([str(extracted), stamp.decode("utf-8", "replace"),
                       str(tool), _file_mark(tool) if tool else None])
    base = extracted.parent / "helper_cache"
    folder = base / hashlib.sha256(seen.encode()).hexdigest()[:20]
    if not folder.is_dir():
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for old in base.iterdir():
                if old != folder:
                    shutil.rmtree(old, ignore_errors=True)
        except OSError:
            return None
    return folder


def _read_memory(file: Path):
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_memory(file: Path, data) -> None:
    """Save atomically, so a reader never sees half a file."""
    temp = file.with_name(f"{file.stem}.{os.getpid()}.{threading.get_ident()}")
    try:
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(file)
        kept = [(entry.stat().st_mtime, entry.path)
                for entry in os.scandir(file.parent)]
        for _time, path in sorted(kept)[:-HELPER_MEMORY_LIMIT]:
            os.unlink(path)
    except OSError:
        temp.unlink(missing_ok=True)


def _helper_memory_file(tool: Path, op: str, op_args) -> Path | None:
    """The file that remembers this question, or None if it can't be one."""
    if op not in HELPER_READS:
        return None
    folder = _game_memory_dir(tool)
    if folder is None:
        return None
    game = os.path.normcase(str(get_extracted_game_path())) + os.sep
    question: list = [op]

    def note_files(value) -> None:
        """Mark every file named in a list file that isn't a game file."""
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            for entry in value:
                note_files(entry)
        elif isinstance(value, str) and os.path.isabs(value) \
                and not os.path.normcase(value).startswith(game):
            question.append(_file_mark(Path(value)))

    for arg in op_args:
        text = str(arg)
        path = Path(text)
        if os.path.isabs(text) and path.is_dir():
            if not os.path.normcase(text + os.sep).startswith(game):
                return None
            question.append(text)
        elif os.path.isabs(text) and path.suffix.lower() == ".json":
            listed = _read_memory(path)
            if listed is None:
                return None
            question.append(listed)
            note_files(listed)
        elif os.path.isabs(text):
            question.append([text, _file_mark(path)])
        else:
            question.append(text)
    key = hashlib.sha256(json.dumps(question).encode()).hexdigest()[:32]
    return folder / f"{key}.json"


def _aoytrade_json(op: str, *op_args: str | int | float | Path,
                   timeout: int = 300) -> dict:
    """Run an AOYTrade command and return its JSON output.

    Answers to read-only commands are remembered in ``local/helper_cache``.
    """
    tool = _find_aoytrade()
    file = _helper_memory_file(tool, op, op_args) if tool else None
    if file is None:
        return _run_aoytrade_json(op, *op_args, timeout=timeout)
    with _helper_guard:
        lock = _helper_locks.setdefault(file.name, threading.Lock())
    with lock:                  # A second asker waits for the first answer.
        known = _read_memory(file)
        if not isinstance(known, dict):
            known = _run_aoytrade_json(op, *op_args, timeout=timeout)
            _write_memory(file, known)
        return known


def _all_at_once(work, values) -> list:
    """Run ``work`` on every value side by side; results keep their order."""
    values = list(values)
    if len(values) < 2:
        return [work(value) for value in values]
    with ThreadPoolExecutor(min(6, len(values))) as pool:
        return list(pool.map(work, values))


def _run_aoytrade_json(op: str, *op_args: str | int | float | Path,
                       timeout: int = 300) -> dict:
    tool = _find_aoytrade()
    if tool is None:
        raise OSError(
            "AOYTrade helper not available - install dotnet and rerun the installer "
            "to build local/AOYTrade."
        )
    cmd = [_dotnet(), str(tool), op, *(str(a) for a in op_args)]
    try:
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"AOYTrade helper failed: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        message = detail[-1] if detail else f"AOYTrade {op} failed"
        if result.returncode == 4:
            raise ValueError(message)
        raise OSError(f"AOYTrade {op} failed: {message}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise OSError(f"AOYTrade {op} returned invalid JSON.") from exc
    return data if isinstance(data, dict) else {}


def read_printer_recipes(printer: str, root: str | Path | None = None) -> list[dict]:
    """Read a printer's craftable blueprints and their ConstructionRecipe costs."""
    try:
        target = PRINTER_TARGETS[printer]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    extracted = get_extracted_game_path(root)
    asset = (extracted / Path(target["asset"])).resolve()
    content = (extracted / "Astro" / "Content").resolve()
    data = _aoytrade_json("printer", asset, target["prop"], content)
    return data.get("items", [])


def effective_printer_recipes(printer: str, workspace_path: str | Path | None = None,
                              root: str | Path | None = None) -> list[dict]:
    """Printer recipes as the mod will ship them.

    Prefers the mod's staged printer asset (which holds the saved blueprint
    order and membership), then overlays any staged recipe asset so ingredient
    edits saved earlier show up again on reopen.
    """
    try:
        target = PRINTER_TARGETS[printer]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    extracted = get_extracted_game_path(root)
    content = (extracted / "Astro" / "Content").resolve()
    asset = (extracted / Path(target["asset"])).resolve()
    if workspace_path is not None:
        try:
            staged_printer = mod_game_asset(workspace_path, target["asset"], root)
        except (FileNotFoundError, OSError, ValueError):
            staged_printer = None
        if staged_printer is not None and staged_printer.is_file() \
                and not staged_printer.is_symlink():
            asset = staged_printer
    data = _aoytrade_json("printer", asset, target["prop"], content)
    items = data.get("items", [])
    if workspace_path is None:
        return items
    for item in items:
        game_rel = item.get("recipe_file") or ""
        export = item.get("recipe_export") or ""
        if not game_rel or not export:
            continue
        try:
            staged = mod_game_asset(workspace_path, game_rel, root)
        except (FileNotFoundError, OSError, ValueError):
            continue
        if not staged.is_file() or staged.is_symlink():
            continue
        try:
            ingredients = read_asset_recipe(staged, export)
        except (ValueError, OSError):
            continue
        # An intentionally emptied ingredient list must survive a reopen too.
        item["ingredients"] = ingredients
    return items


def printer_editor_prep(workspace_path: str | Path | None, printers: Sequence[str],
                        compat_mode: bool) -> dict:
    """Everything the printer editor needs, computed off the UI thread.

    Reading a printer spawns the AOYTrade helper once per printer (mod + vanilla),
    which is a few seconds of work; running it here keeps the window responsive.
    """
    # Vanilla first: printers the mod hasn't changed then reuse those answers.
    vanilla_items = dict(zip(printers, _all_at_once(
        lambda name: effective_printer_recipes(name, None), printers)))
    all_items = dict(zip(printers, _all_at_once(
        lambda name: effective_printer_recipes(name, workspace_path),
        printers)))
    vanilla_refs = {
        name: [entry.get("blueprint_path") for entry in vanilla_items[name]
               if entry.get("blueprint_path")]
        for name in printers
    }

    # Union of every craftable blueprint the game printers know about.
    catalog: dict[str, dict] = {}
    for name in printers:
        for entry in all_items[name]:
            path = entry.get("blueprint_path") or ""
            if path and path not in catalog:
                catalog[path] = entry

    # Printers can make this mod's own items as well.
    custom_refs: set[str] = set()
    for item in custom_item_outputs(workspace_path):
        custom_refs.add(item["bp_ref"])
        catalog[item["bp_ref"]] = {
            "item_name": item["name"],
            "blueprint_name": item["bp_ref"].rsplit("/", 1)[-1],
            "display_name": item["display_name"],
            "blueprint_path": item["bp_ref"],
            "item_path": item["path"],
            "recipe_file": item["asset_rel"],
            "recipe_export": item["recipe_export"],
            "ingredients": [{
                "item_path": str(part.get("item_path") or ""),
                "item_name": str(part.get("item_path") or "").rsplit("/", 1)[-1],
                "count": part.get("count") or 1,
            } for part in item["recipe"] if isinstance(part, dict)],
            "mod": True,
            "custom": True,
        }

    additions = {name: read_printer_additions(workspace_path, name)
                 for name in printers}

    # Blueprints the stock game printer ships (drives the "added" flag).
    game_refs = {name: set(vanilla_refs[name]) for name in printers}

    def build_items(printer: str) -> list[dict]:
        items = [dict(entry, mod=entry.get("blueprint_path") not in game_refs[printer])
                 for entry in all_items[printer]]
        present = {entry.get("blueprint_path") for entry in items}
        for ref in additions[printer]:
            if ref in present:
                continue
            source = catalog.get(ref)
            leaf = ref.rsplit("/", 1)[-1]
            entry = dict(source) if source else {
                "item_name": leaf,
                "blueprint_name": leaf,
                "display_name": pretty_item_name(leaf),
                "recipe_file": "",
                "recipe_export": "",
                "ingredients": [],
            }
            entry["blueprint_path"] = ref
            entry["mod"] = True
            items.append(entry)
        return items

    open_state = {name: build_items(name) for name in printers}

    try:
        catalog_rows = printer_catalog_rows(open_state, workspace_path=workspace_path)
    except (ValueError, OSError):
        catalog_rows = {}

    def apply_catalog_info(entry: dict) -> None:
        info = catalog_rows.get(entry.get("item_path") or "")
        if info:
            entry["catalog_row"] = info.get("row_key")
            entry["catalog_label"] = info.get("row_label") or "Other"
            entry["catalog_category"] = info.get("category") or ""
            entry["catalog_sequence"] = int(info.get("sequence") or 0)
            entry["catalog_variation"] = int(info.get("variation") or 0)
            entry["catalog_base_package"] = info.get("base_package") or ""
            entry["catalog_export"] = info.get("catalog_export") or "ItemCatalogData_0"
            if not entry.get("custom"):
                entry["display_name"] = info.get("display_name") or ""
            elif (entry["catalog_base_package"]
                  == str(entry.get("item_path") or "").rsplit("/", 1)[0]):
                # An item with a row of its own names that row.
                entry["catalog_label"] = entry["display_name"]
        else:
            entry["catalog_row"] = None
            entry["catalog_label"] = "Other"
            entry["catalog_category"] = ""
            entry["catalog_sequence"] = 10 ** 9
            entry["catalog_variation"] = 0
            entry["catalog_base_package"] = ""
            entry["catalog_export"] = "ItemCatalogData_0"
            if not entry.get("custom"):
                entry["display_name"] = ""

    for name in printers:
        for entry in open_state[name]:
            apply_catalog_info(entry)
    for entry in catalog.values():
        apply_catalog_info(entry)

    ingredient_entries = [g for entries in open_state.values()
                          for entry in entries
                          for g in entry.get("ingredients", [])]
    try:
        ingredient_names = item_display_names(
            [{"item_path": g.get("item_path")} for g in ingredient_entries
             if g.get("item_path")])
    except (ValueError, OSError):
        ingredient_names = {}

    # Display the printer in the same order the game uses: the printer's
    # own catalog category first, then other categories, each by catalog
    # sequence and variation.
    for name in printers:
        entries = open_state[name]
        counts: dict[str, int] = {}
        for entry in entries:
            category = entry.get("catalog_category") or ""
            counts[category] = counts.get(category, 0) + 1
        own = max(counts, key=counts.get) if counts else ""

        def sort_key(pair, own=own):
            idx, entry = pair
            category = entry.get("catalog_category") or ""
            return (category != own, category,
                    entry.get("catalog_sequence"), entry.get("catalog_variation"),
                    idx)

        open_state[name] = [entry for _idx, entry
                            in sorted(enumerate(entries), key=sort_key)]

    initial_refs = {
        name: [entry.get("blueprint_path") for entry in open_state[name]
               if entry.get("blueprint_path")]
        for name in printers
    }

    return {
        "vanilla_refs": vanilla_refs,
        "catalog": catalog,
        "additions": {name: [ref for ref in refs if ref not in custom_refs]
                      for name, refs in additions.items()},
        "custom_refs": custom_refs,
        "compat_mode": compat_mode,
        "open_state": open_state,
        "initial_refs": initial_refs,
        "ingredient_names": ingredient_names,
        "catalog_rows": catalog_rows,
    }


def _printer_catalog_cache_file(root: str | Path | None = None) -> Path:
    return get_extracted_game_path(root).parent / "printer_catalog_cache.json"


def _catalog_file_for_package(package: str, extracted: Path,
                              workspace_path: str | Path | None = None) -> Path | None:
    if not package.startswith("/Game/"):
        return None
    rel = "Astro/Content/" + package[len("/Game/"):] + ".uasset"
    # A staged (mod) copy overrides the vanilla asset, so item edits made in the
    # editor (for example moving an item into another category row) show up.
    if workspace_path is not None:
        try:
            staged = mod_game_asset(workspace_path, rel)
        except (FileNotFoundError, OSError, ValueError):
            staged = None
        if staged is not None and staged.is_file() and not staged.is_symlink():
            return staged.resolve()
    path = (extracted / rel).resolve()
    return path if path.is_file() else None


def _catalog_file_for_item(item_path: str, extracted: Path,
                           workspace_path: str | Path | None = None) -> Path | None:
    if not item_path.startswith("/Game/"):
        return None
    return _catalog_file_for_package(item_path.rsplit("/", 1)[0], extracted,
                                     workspace_path)


def _load_printer_catalog_cache(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("version") != 3:
        return {}
    files = data.get("files")
    return files if isinstance(files, dict) else {}


def _save_printer_catalog_cache(path: Path, files: dict[str, dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps({"version": 3, "files": files}, indent=1),
                        encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def _catalog_scan(files: Sequence[Path], cache: dict[str, dict]) -> None:
    """Refresh catalog metadata for *files* whose cache entry is stale."""
    wanted: dict[str, Path] = {}
    for path in files:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.is_file():
            wanted[str(resolved)] = resolved

    stale: list[Path] = []
    for name, path in wanted.items():
        try:
            stat = path.stat()
        except OSError:
            continue
        cached = cache.get(name)
        if isinstance(cached, dict) \
                and cached.get("mtime") == stat.st_mtime \
                and cached.get("size") == stat.st_size:
            continue
        stale.append(path)
    if not stale:
        return

    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump({"files": [str(path) for path in stale]}, fh)
        list_file = Path(fh.name)
    try:
        data = _aoytrade_json("catalog", list_file)
    finally:
        list_file.unlink(missing_ok=True)

    found = {str(entry.get("file")): entry
             for entry in data.get("entries", [])
             if isinstance(entry, dict) and entry.get("file")}
    for path in stale:
        name = str(path)
        try:
            stat = path.stat()
        except OSError:
            continue
        cache[name] = {
            "mtime": stat.st_mtime,
            "size": stat.st_size,
            "entry": found.get(name),
        }


def printer_catalog_rows(entries, root: str | Path | None = None,
                         workspace_path: str | Path | None = None) -> dict[str, dict]:
    """Map printer items to the catalog row/column the game groups them in.

    The printer groups items exactly like the research catalog: each base item
    starts a row, and its variants are the columns. Returns metadata keyed by
    ``item_path`` with ``row_key``, ``row_label``, ``category`` and ``sequence``.
    Items without catalog data land in the trailing "Other" row.
    """
    if isinstance(entries, dict):
        flat = [item for items in entries.values() for item in items]
    else:
        flat = list(entries)
    display_names = item_display_names(flat, root)
    extracted = get_extracted_game_path(root)
    cache_file = _printer_catalog_cache_file(root)
    cache = _load_printer_catalog_cache(cache_file)

    item_files: dict[str, Path] = {}
    for item in flat:
        item_path = str(item.get("item_path") or "")
        if not item_path or item_path in item_files:
            continue
        path = _catalog_file_for_item(item_path, extracted, workspace_path)
        if path is not None:
            item_files[item_path] = path
    _catalog_scan(list(item_files.values()), cache)

    # Variants point at a base item; that base may not be printable by this
    # printer, so pull its catalog data in too.
    # The cache also remembers other mods' files, so only these count.
    wanted = {str(path.resolve()) for path in item_files.values()}
    for _ in range(4):
        missing: list[Path] = []
        for name in list(wanted):
            entry = (cache.get(name) or {}).get("entry")
            if not isinstance(entry, dict):
                continue
            base = entry.get("base_item") or ""
            if not base:
                continue
            path = _catalog_file_for_package(base, extracted, workspace_path)
            if path is not None and str(path) not in wanted:
                wanted.add(str(path))
                missing.append(path)
        if not missing:
            break
        _catalog_scan(missing, cache)

    by_package: dict[str, dict] = {}
    for name in wanted:
        entry = (cache.get(name) or {}).get("entry")
        if isinstance(entry, dict) and entry.get("package"):
            by_package[entry["package"]] = entry

    def resolve(package: str, depth: int = 0,
                seen: set[str] | None = None) -> dict | None:
        if depth > 8:
            return None
        entry = by_package.get(package)
        if entry is None:
            return None
        seen = seen if seen is not None else set()
        if package in seen:
            return None
        seen.add(package)
        base = entry.get("base_item") or ""
        if base:
            row = resolve(base, depth + 1, seen)
            if row is not None:
                return row
        category = entry.get("category") or ""
        if not category:
            return None
        sequence = int(entry.get("category_sequence") or 0)
        label = (display_names.get(package)
                 or entry.get("display_name")
                 or pretty_item_name(package.rsplit("/", 1)[-1]))
        return {
            "row_key": f"{category}#{sequence}",
            "row_label": label,
            "category": category,
            "sequence": sequence,
            "base_package": package,
        }

    result: dict[str, dict] = {}
    for item_path in item_files:
        package = item_path.rsplit("/", 1)[0]
        info = resolve(package)
        if info is None:
            info = {"row_key": None, "row_label": "Other", "category": "",
                    "sequence": 10 ** 9, "base_package": ""}
        else:
            info = dict(info)
        entry = by_package.get(package) or {}
        info["display_name"] = (display_names.get(package)
                                or entry.get("display_name")
                                or pretty_item_name(package.rsplit("/", 1)[-1]))
        info["variation"] = int(entry.get("variation_sequence") or 0)
        info["is_base"] = bool(entry.get("is_base"))
        info["catalog_export"] = entry.get("catalog_export") or "ItemCatalogData_0"
        result[item_path] = info
    _save_printer_catalog_cache(cache_file, cache)
    return result


def _catalog_packages(workspace_path, root: str | Path | None = None,
                      item_paths: Sequence = ()) -> dict[str, dict]:
    """Catalog data of every item, as this mod has it, by package."""
    extracted = get_extracted_game_path(root)
    base = extracted / "Astro" / "Content" / "Items" / "ItemTypes"
    packages = {_package_for_asset(path, extracted)
                for path in base.rglob("*.uasset")}
    packages.update(str(path).rsplit("/", 1)[0] for path in item_paths if path)
    packages.update(item["it_ref"] for item
                    in custom_item_outputs(workspace_path, root))
    files = {package: _catalog_file_for_package(package, extracted,
                                                workspace_path)
             for package in packages if package}
    cache_file = _printer_catalog_cache_file(root)
    cache = _load_printer_catalog_cache(cache_file)
    _catalog_scan([path for path in files.values() if path], cache)
    _save_printer_catalog_cache(cache_file, cache)
    found = {}
    for package, path in files.items():
        entry = (cache.get(str(path)) or {}).get("entry") if path else None
        if isinstance(entry, dict):
            found[package] = entry
    return found


def _game_rel_for_package(package: str) -> str | None:
    if not package.startswith("/Game/"):
        return None
    return "Astro/Content/" + package[len("/Game/"):] + ".uasset"


def _item_name_cache_file(root: str | Path | None = None) -> Path:
    return get_extracted_game_path(root).parent / "item_name_cache.json"


def _load_item_name_cache(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("version") != 2:
        return {}
    files = data.get("files")
    return files if isinstance(files, dict) else {}


def _save_item_name_cache(path: Path, files: dict[str, dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps({"version": 2, "files": files}, indent=1),
                        encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def _display_name_scan(files: Sequence[Path], cache: dict[str, dict]) -> None:
    wanted: dict[str, Path] = {}
    for path in files:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.is_file():
            wanted[str(resolved)] = resolved

    stale: list[Path] = []
    for name, path in wanted.items():
        try:
            stat = path.stat()
        except OSError:
            continue
        cached = cache.get(name)
        if isinstance(cached, dict) \
                and cached.get("mtime") == stat.st_mtime \
                and cached.get("size") == stat.st_size \
                and cached.get("display_name"):
            continue
        stale.append(path)
    if not stale:
        return

    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump({"files": [str(path) for path in stale]}, fh)
        list_file = Path(fh.name)
    try:
        data = _aoytrade_json("display-names", list_file)
    finally:
        list_file.unlink(missing_ok=True)

    found = {str(entry.get("file")): entry
             for entry in data.get("entries", [])
             if isinstance(entry, dict) and entry.get("file")}
    for path in stale:
        name = str(path)
        try:
            stat = path.stat()
        except OSError:
            continue
        entry = found.get(name) or {}
        cache[name] = {
            "mtime": stat.st_mtime,
            "size": stat.st_size,
            "package": str(entry.get("package") or ""),
            "display_name": str(entry.get("display_name") or ""),
        }


_ITEM_TYPE_INDEX: dict[str, dict[str, Path]] = {}


def _item_type_index(extracted: Path) -> dict[str, Path]:
    key = str(extracted)
    index = _ITEM_TYPE_INDEX.get(key)
    if index is None:
        index = {}
        base = extracted / "Astro" / "Content" / "Items" / "ItemTypes"
        if base.is_dir():
            for candidate in base.rglob("*.uasset"):
                index.setdefault(candidate.name.casefold(), candidate)
        _ITEM_TYPE_INDEX[key] = index
    return index


def _package_for_asset(path: Path, extracted: Path) -> str:
    try:
        rel = path.resolve().relative_to(extracted.resolve())
    except (OSError, ValueError):
        return ""
    text = rel.as_posix()
    prefix = "Astro/Content/"
    if not text.startswith(prefix):
        return ""
    text = text[len(prefix):]
    if text.lower().endswith(".uasset"):
        text = text[:-7]
    return "/Game/" + text


def item_display_names(entries, root: str | Path | None = None) -> dict[str, str]:
    """Map item package paths to their in-game display names.

    ``entries`` is any iterable of dicts carrying ``path`` or ``item_path``.
    """
    extracted = get_extracted_game_path(root)
    cache_file = _item_name_cache_file(root)
    cache = _load_item_name_cache(cache_file)
    files: dict[str, Path] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item_path = str(entry.get("item_path") or "")
        package = str(entry.get("path") or "")
        if item_path and not package:
            package = item_path.rsplit("/", 1)[0]
        elif package and _catalog_file_for_package(package, extracted) is None:
            parts = package.rsplit("/", 2)
            if len(parts) >= 2 and parts[-1] == parts[-2]:
                package = package.rsplit("/", 1)[0]
        if not package:
            continue
        path = _catalog_file_for_package(package, extracted)
        if path is not None:
            files.setdefault(str(path), path)
    _display_name_scan(list(files.values()), cache)
    result: dict[str, str] = {}
    unresolved: list[tuple[str, Path]] = []
    for path in files.values():
        cached = cache.get(str(path)) or {}
        package = str(cached.get("package") or "")
        name = str(cached.get("display_name") or "")
        if package and name:
            result[package] = name
        elif package:
            unresolved.append((package, path))

    # Components such as Seat_Medium carry no Name; the matching item-type
    # asset under Items/ItemTypes does. Reuse it so the editor shows the
    # same label the game does.
    if unresolved:
        index = _item_type_index(extracted)
        fallback: dict[str, Path] = {}
        for package, _path in unresolved:
            leaf = package.rsplit("/", 1)[-1]
            candidate = index.get((leaf + ".uasset").casefold())
            if candidate is None:
                continue
            candidate_package = _package_for_asset(candidate, extracted)
            if candidate_package and candidate_package != package:
                fallback[candidate_package] = candidate
        _display_name_scan(list(fallback.values()), cache)
        for package, _path in unresolved:
            leaf = package.rsplit("/", 1)[-1]
            candidate = index.get((leaf + ".uasset").casefold())
            if candidate is None:
                continue
            cached = cache.get(str(candidate.resolve())) or {}
            name = str(cached.get("display_name") or "")
            if name:
                result[package] = name
                original = cache.get(str(_path)) or {}
                if original:
                    original["display_name"] = name

    _save_item_name_cache(cache_file, cache)
    return result


def trade_display_names(uasset_path: str | Path,
                        root: str | Path | None = None) -> dict[str, str]:
    try:
        sections = read_trade_sections(uasset_path)
    except (ValueError, OSError):
        return {}
    entries = []
    for section in sections:
        if section.get("key_path"):
            entries.append({"path": section["key_path"]})
        for row in section.get("rows", []):
            if row.get("path"):
                entries.append({"path": row["path"]})
    return item_display_names(entries, root)


def apply_printer_catalog_order(workspace_path: str | Path, printer: str,
                                groups, root: str | Path | None = None,
                                current_categories=None) -> list[str]:
    """Write catalog row/column numbers so the game shows the editor's order.

    The printer panel sorts rows by ``CategorySequenceNumber`` and items by
    ``VariationSequenceNumber``; the ``Blueprints`` array alone does not change
    the on-screen order. Which row an item is in comes from its
    ``BaseItemType``. ``groups`` is the editor's row list, each with
    ``category``, ``base_package``, ``base_sequence`` and ``entries``
    (``(flat_index, item)`` pairs). Returns the staged game-relative assets.
    """
    try:
        PRINTER_TARGETS[printer]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    groups = [dict(group) for group in groups]
    # Everything that has to change rows: the editor's moves, plus items that
    # were added to a row of another catalog category.
    moved: set[str] = set()
    for group in groups:
        for _flat, entry in group.get("entries") or []:
            item_path = str(entry.get("item_path") or "")
            category = group.get("category") or ""
            if item_path and (entry.get("catalog_moved") or (
                    current_categories is not None and category
                    and current_categories.get(item_path) != category)):
                moved.add(item_path.rsplit("/", 1)[0])
    known = _catalog_packages(
        workspace_path, root,
        [entry.get("item_path") for group in groups
         for _flat, entry in group.get("entries") or []]) if moved else {}

    settings: dict[str, dict] = {}      # package -> item settings
    ops: list[tuple[str, str, str, int]] = []

    def object_path(package: str) -> str:
        return f"{package}/{package.rsplit('/', 1)[-1]}"

    def real_base(package: str) -> str:
        entry = known.get(package) or {}
        return entry.get("base_item") or (
            package if entry.get("category") else "")

    # A category made with + New Category becomes a real row after the others.
    used = [group["category"] for group in groups if group.get("category")]
    for group in groups:
        if not str(group.get("key") or "").startswith("__blank") \
                or group.get("category") or not group.get("entries") \
                or not used:
            continue
        category = max(used, key=used.count)
        highest = max(
            [int(e.get("category_sequence") or 0) for e in known.values()
             if e.get("category") == category]
            + [int(g.get("sequence") or 0) for g in groups
               if g.get("category") == category])
        group.update(category=category, sequence=highest + 1)

    counters: dict[str, int] = {}
    pools: dict[str, list[int]] = {}
    for group in groups:
        category = group.get("category") or ""
        pools.setdefault(category, []).append(
            int(group.get("base_sequence", group.get("sequence")) or 0))
    for category, pool in pools.items():
        unique = sorted(set(pool))
        if len(unique) < len(pool):
            # Tied category numbers let the game order rows arbitrarily, so give
            # the extra rows fresh numbers after the highest original one.
            next_value = (unique[-1] + 1) if unique else 0
            while len(unique) < len(pool):
                unique.append(next_value)
                next_value += 1
        pools[category] = unique

    new_base: dict[str, str] = {}       # old row base -> the one after it
    row_bases: set[str] = set()
    for group in groups:
        category = group.get("category") or ""
        if not category:
            continue
        index = counters.get(category, 0)
        counters[category] = index + 1
        pool = pools.get(category) or [0]
        sequence = pool[min(index, len(pool) - 1)]
        entries = [entry for _flat, entry in group.get("entries") or []
                   if entry.get("item_path")]
        members = [str(entry["item_path"]).rsplit("/", 1)[0]
                   for entry in entries]
        # The row's base is the item every other one points at.
        old = str(group.get("base_package") or "")
        base = next((real_base(p) for p in members
                     if p not in moved and real_base(p)), old)
        own = [p for p in members if not _is_custom_item_path(p)]
        changed = members and (
            not base or (base in moved and base not in members)
            # Deleting your own item must not strand the game's items.
            or (_is_custom_item_path(base) and bool(own)))
        if changed:
            old = base or old
            base = next((p for p in own if p not in moved),
                        own[0] if own else members[0])
            if old:
                new_base[old] = base
        row_bases.add(base)

        variations = sorted(int(entry.get("catalog_variation") or 0)
                            for entry in entries)
        if len(set(variations)) != len(variations):
            # Duplicate variation numbers make the game's tie-break arbitrary;
            # give the row unique numbers in the editor's order.
            variations = list(range(len(variations)))
        for entry, package, variation in zip(entries, members, variations):
            if known and package not in known:
                continue                # Not in the game's catalog at all.
            if package in moved or changed:
                settings[package] = {
                    "base_item": (None if package == base
                                  else object_path(base)),
                    "category": (object_path(category) if package == base
                                 else None),
                    "category_sequence": int(sequence),
                    "variation_sequence": int(variation),
                    **({} if package == base else {"side": "right"}),
                }
            elif variation != entry.get("catalog_variation"):
                ops.append((package, entry.get("catalog_export") or "*",
                            "VariationSequenceNumber", variation))
        if base and base not in settings \
                and sequence != group.get("base_sequence",
                                          group.get("sequence")):
            ops.append((base, "*", "CategorySequenceNumber", sequence))

    # Items other printers (or no printer) show in a row whose base left.
    for package in moved:
        left = [p for p, entry in known.items()
                if entry.get("base_item") == package
                and p not in moved and p not in settings]
        if package in row_bases or not left:
            continue
        base = new_base.get(package)
        if base is None:
            base = min(left, key=lambda p: (
                _is_custom_item_path(p),
                int(known[p].get("variation_sequence") or 0)))
            settings[base] = {
                "base_item": None,
                "category": object_path(known[package]["category"]),
                "category_sequence": int(
                    known[package].get("category_sequence") or 0),
            }
        for other in left:
            if other != base:
                settings[other] = {"base_item": object_path(base),
                                   "category": None}
    for package, base in new_base.items():
        if package in moved:
            continue
        for other, entry in known.items():
            if entry.get("base_item") == package and other not in settings:
                settings[other] = {"base_item": object_path(base),
                                   "category": None}

    touched: list[str] = []
    spots: dict[str, dict] = {}         # your own items: settings to keep
    batch: list[dict] = []

    def stage(package: str) -> Path | None:
        rel = _game_rel_for_package(package)
        if rel is None:
            return None
        if _is_custom_item_path(package):
            # Listing it would make Revert Changes delete the item's file.
            spots.setdefault(package, {})
        elif rel not in touched:
            stage_game_asset(workspace_path, rel, root)
            touched.append(rel)
        return mod_game_asset(workspace_path, rel, root)

    for package, export, prop, value in ops:
        staged = stage(package)
        if staged is None:
            continue
        batch.append({"file": str(staged), "export": export, "prop": prop,
                      "value": int(value)})
        if package in spots:
            spots[package]["category_sequence" if prop.startswith("Category")
                           else "variation_sequence"] = int(value)
    if batch:
        apply_catalog_int_ops(batch)
    for package, payload in settings.items():
        staged = stage(package)
        if staged is None:
            continue
        _write_item_settings(staged, payload)
        if package in spots:
            spots[package].update(payload)
    if spots:
        plan = read_item_plan(workspace_path, root)
        for item in plan["items"]:
            if item.get("it_ref") in spots:
                item["spot"] = {**(item.get("spot") or {}),
                                **spots[item["it_ref"]]}
        write_item_plan(workspace_path, plan, root)
    return touched


def set_printer_blueprints(workspace_path: str | Path, printer: str, ordered_refs,
                           root: str | Path | None = None,
                           exact: bool = True) -> Path:
    """Override a printer asset with an exact, ordered blueprint list.

    With ``exact=True`` (the default) refs the caller omits are removed;
    pass ``exact=False`` to keep them after the listed ones.
    """
    try:
        target = PRINTER_TARGETS[printer]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    staged = stage_game_asset(workspace_path, target["asset"], root)
    refs = [ref for ref in ordered_refs
            if isinstance(ref, str) and ref.startswith("/Game/")]
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(refs, fh)
        refs_file = Path(fh.name)
    try:
        args = ["printer-set", staged, target["prop"], refs_file]
        if exact:
            args.append("exact")
        _aoytrade_json(*args)
    finally:
        refs_file.unlink(missing_ok=True)
    return staged


def _mod_metadata_path(workspace_path: str | Path,
                       root: str | Path | None = None) -> Path:
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    return workspace / package_name / "metadata.json"


def _load_package_metadata(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read mod metadata: {path}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Mod metadata must contain a JSON object: {path}")
    return data


def read_printer_additions(workspace_path: str | Path, printer: str,
                           root: str | Path | None = None) -> list[str]:
    """Object refs this mod injects into a printer via the integrator."""
    try:
        target = PRINTER_TARGETS[printer]["metadata_key"]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    data = _load_package_metadata(_mod_metadata_path(workspace_path, root))
    integrator = data.get("integrator")
    entries = integrator.get("item_list_entries") if isinstance(integrator, dict) else None
    prop = entries.get(target) if isinstance(entries, dict) else None
    refs = prop.get(INTEGRATOR_LIST_PROP) if isinstance(prop, dict) else None
    if not isinstance(refs, list):
        return []
    return [ref for ref in refs if isinstance(ref, str) and ref.startswith("/Game/")]


def set_printer_additions(workspace_path: str | Path, printer: str, refs,
                          root: str | Path | None = None) -> list[str]:
    """Replace this mod's integrator additions for a printer; returns what was stored."""
    try:
        target = PRINTER_TARGETS[printer]["metadata_key"]
    except KeyError as exc:
        raise ValueError(f"Unknown printer: {printer}") from exc
    path = _mod_metadata_path(workspace_path, root)
    data = _load_package_metadata(path)
    if not data:
        metafile = read_mod_metafile(workspace_path, root)
        data = {
            "schema_version": 2,
            "name": metafile.get("mod_name"),
            "mod_id": metafile.get("mod_name"),
            "version": metafile.get("version"),
            "sync": "serverclient",
        }
    integrator = data.get("integrator")
    if not isinstance(integrator, dict):
        integrator = {}
    entries = integrator.get("item_list_entries")
    if not isinstance(entries, dict):
        entries = {}
    prop = entries.get(target)
    if not isinstance(prop, dict):
        prop = {}
    cleaned = sorted({ref for ref in refs
                      if isinstance(ref, str) and ref.startswith("/Game/")})
    if cleaned:
        prop[INTEGRATOR_LIST_PROP] = cleaned
    else:
        prop.pop(INTEGRATOR_LIST_PROP, None)
    if prop:
        entries[target] = prop
    else:
        entries.pop(target, None)
    if entries:
        integrator["item_list_entries"] = entries
    else:
        integrator.pop("item_list_entries", None)
    if integrator:
        data["integrator"] = integrator
    else:
        data.pop("integrator", None)
    _write_json(path, data)
    return cleaned


def read_recipe_imports(asset_path: str | Path) -> list[dict]:
    """List the item-type imports available to a recipe file."""
    asset = Path(asset_path).expanduser().resolve()
    data = _aoytrade_json("imports", asset)
    own_name = asset.stem
    seen: set[str] = set()
    imports: list[dict] = []
    for entry in data.get("imports", []):
        name = str(entry.get("item_name") or "")
        path = str(entry.get("object_path") or "")
        if not name or name.startswith("/") or not path.startswith("/Game/Items/"):
            continue
        if name == own_name or name == own_name + "_IT":
            continue
        if name.startswith("Default__") or name.endswith("_0") or name.endswith("_BP"):
            continue
        if any(skip in name for skip in PRINTER_INGREDIENT_SKIP):
            continue
        parts = path.split("/")
        if len(parts) != 7:
            continue
        if parts[1] != "Game" or parts[2] != "Items" or parts[3] != "ItemTypes":
            continue
        if parts[4] in ("CatalogCategories", "Components"):
            continue
        if not (parts[5] == parts[6] == name):
            continue
        if name in seen:
            continue
        seen.add(name)
        imports.append(entry)
    return imports


def read_asset_recipe(asset_path: str | Path, export: str) -> list[dict]:
    """Read the current ConstructionRecipe ingredients from an asset."""
    return _aoytrade_json("recipe", Path(asset_path).expanduser().resolve(),
                          export, "get").get("ingredients", [])


MISSION_PLAN_FILE = ".aoy_missions.json"


def read_mission_plan(workspace_path: str | Path,
                      root: str | Path | None = None) -> dict:
    """Read this mod's mission definitions, creating an empty plan if absent."""
    workspace = _resolve_workspace(workspace_path, root)
    path = workspace / MISSION_PLAN_FILE
    if not path.is_file():
        return {"missions": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read mission plan: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("missions"), list):
        raise ValueError("Mission plan must contain a missions list.")
    return data


def write_mission_plan(workspace_path: str | Path, data: dict,
                       root: str | Path | None = None) -> None:
    """Save this mod's mission definitions."""
    workspace = _resolve_workspace(workspace_path, root)
    if not isinstance(data, dict) or not isinstance(data.get("missions"), list):
        raise ValueError("Mission plan must contain a missions list.")
    _write_json(workspace / MISSION_PLAN_FILE, data)


def _is_texture_asset(path: Path) -> bool:
    """True when a cooked package holds a Texture2D, not a material."""
    try:
        return b"Default__Texture2D" in path.read_bytes()
    except OSError:
        return False


def list_mission_icons(root: str | Path | None = None) -> list[dict]:
    """List existing game icon textures as importable object paths."""
    content = (get_extracted_game_path(root) / "Astro" / "Content").resolve()
    icon_root = content / "UI" / "Textures" / "Icons"
    if not icon_root.is_dir():
        return []
    icons = []
    for path in sorted(icon_root.rglob("*.uasset"), key=lambda p: str(p).casefold()):
        if not _is_texture_asset(path):
            continue
        rel = path.relative_to(content).with_suffix("")
        obj = rel.name
        icons.append({
            "name": pretty_item_name(obj),
            "path": "/Game/" + rel.as_posix() + "/" + obj,
        })
    return icons


MISSION_PLANETS = [
    ("EPlanetIdentifier::Terran", "Sylva"),
    ("EPlanetIdentifier::TerranMoon", "Desolo"),
    ("EPlanetIdentifier::Arid", "Calidor"),
    ("EPlanetIdentifier::Exotic", "Vesania"),
    ("EPlanetIdentifier::ExoticMoon", "Novus"),
    ("EPlanetIdentifier::Tundra", "Glacio"),
    ("EPlanetIdentifier::Radiated", "Atrox"),
]


def list_mission_planets() -> list[dict]:
    """Return the planets a mission objective can target."""
    return [{"id": planet_id, "name": name}
            for planet_id, name in MISSION_PLANETS]


def list_item_types(workspace_path=None,
                    root: str | Path | None = None) -> list[dict]:
    """List every game item type, plus this mod's custom items.

    The custom items are appended when a workspace is given so the recipe,
    trade and mission pickers can offer them.
    """
    extracted = get_extracted_game_path(root)
    base = extracted / "Astro" / "Content" / "Items" / "ItemTypes"
    entries = []
    if base.is_dir():
        for path in sorted(base.rglob("*.uasset"), key=lambda p: str(p).casefold()):
            package = _package_for_asset(path, extracted)
            if package:
                entries.append({
                    "name": path.stem,
                    "package": package,
                    "path": package + "/" + path.stem,
                })
    names = item_display_names(entries, root)
    for entry in entries:
        entry["display_name"] = (names.get(entry["package"])
                                 or pretty_item_name(entry["name"]))
        entry["custom"] = False

    for item in custom_item_outputs(workspace_path, root):
        entries.append({
            "name": item["name"],
            "package": item["it_ref"],
            "path": item["path"],
            "display_name": item["display_name"],
            "custom": True,
            "recipe_export": item["recipe_export"],
            "asset_rel": item["asset_rel"],
        })

    entries.sort(key=lambda entry: entry["display_name"].casefold())
    return entries


def custom_item_outputs(workspace_path,
                        root: str | Path | None = None) -> list[dict]:
    """This mod's own items, as things a printer or a trade can give."""
    if workspace_path is None:
        return []
    try:
        plan = read_item_plan(workspace_path, root)
    except (ValueError, OSError):
        return []
    result = []
    for item in plan["items"]:
        it_ref = str(item.get("it_ref") or "").strip()
        bp_ref = str(item.get("bp_ref") or "").strip()
        if not it_ref or not bp_ref:
            continue
        name = it_ref.rsplit("/", 1)[-1]
        result.append({
            "name": name,
            "display_name": (str(item.get("display_name") or "").strip()
                             or pretty_item_name(name.removesuffix("_IT"))),
            "path": f"{it_ref}/{name}",
            "it_ref": it_ref,
            "bp_ref": bp_ref,
            "asset_rel": str(item.get("asset_rel") or ""),
            "recipe_export": str(item.get("recipe_export")
                                 or f"Default__{name}_C"),
            "recipe": item.get("recipe") or [],
        })
    return result


def set_custom_item_recipe(workspace_path, asset_rel: str, desired: list,
                           root: str | Path | None = None) -> None:
    """Change what one of the mod's own items costs, without rebuilding it."""
    workspace = _resolve_workspace(workspace_path, root)
    plan = read_item_plan(workspace, root)
    entry = next((item for item in plan["items"]
                  if item.get("asset_rel") == asset_rel), None)
    if entry is None:
        raise ValueError("That item is no longer in this mod.")
    set_recipe_ingredients(mod_game_asset(workspace, asset_rel, root), "*",
                           desired)
    entry["recipe"] = _saved_recipe(workspace, entry, root)
    write_item_plan(workspace, plan, root)


def set_custom_item_printers(workspace_path, printers: dict,
                             root: str | Path | None = None) -> None:
    """Choose which printers make this mod's items: {printer: [refs]}.

    Refs that aren't this mod's own items are ignored. The choice is kept with
    each item, so later item saves don't put it back in the backpack.
    """
    plan = read_item_plan(workspace_path, root)
    moved = []
    for item in plan["items"]:
        was = catalog_spot(item)
        item["printers"] = [name for name in PRINTER_TARGETS
                            if item.get("bp_ref") in (printers.get(name) or ())]
        spot = catalog_spot(item)
        if spot != was and not item.get("spot"):
            moved.append((item, spot))
    sync_custom_item_integrator(workspace_path, plan, root)
    write_item_plan(workspace_path, plan, root)
    for item, spot in moved:
        _write_spot(workspace_path, item, spot, root)


def move_item_trades(workspace_path, old_ref: str, new_ref: str = "",
                     root: str | Path | None = None) -> None:
    """Point trades for a custom item at its new place, or remove them."""
    table = mod_game_asset(
        workspace_path,
        f"Astro/Content/Globals/{TRADE_VALUE_TABLE_LEAF}.uasset", root)
    if not old_ref or not table.is_file():
        return
    sections = read_trade_sections(table)
    # Last section first: emptying one can't shift those still to do.
    for index in reversed(range(len(sections))):
        for row in sections[index]["rows"]:
            if row.get("path") != old_ref:
                continue
            if new_ref:
                name = new_ref.rsplit("/", 1)[-1]
                add_trade_rows_bulk(table, index, [{
                    "name": name, "path": f"{new_ref}/{name}",
                    "value": row["value"]}])
            remove_trade_row(table, index, row["ref"])


def _repoint_spots(workspace_path, plan: dict, old_ref: str, new_ref: str,
                   fallback: dict, root: str | Path | None = None) -> None:
    """Fix your own items that share a printer row led by a changed item."""
    for item in plan["items"]:
        spot = item.get("spot") or {}
        if not old_ref or str(spot.get("base_item") or "").rsplit(
                "/", 1)[0] != old_ref:
            continue
        if new_ref:
            spot["base_item"] = f"{new_ref}/{new_ref.rsplit('/', 1)[-1]}"
        else:
            spot.update(base_item=None, category=fallback.get("category"))
        _write_spot(workspace_path, item, spot, root)


def _write_spot(workspace_path, item: dict, spot: dict,
                root: str | Path | None = None) -> None:
    """Put one of your own items at its place in the printers' categories."""
    if spot.get("base_item"):
        # Without a side the catalog puts it left of the row's first item.
        spot = {"side": "right", **spot}
    _write_item_settings(
        mod_game_asset(workspace_path, item["asset_rel"], root), spot)


ITEM_EDITOR_FIELDS = (
    "name",
    "description",
    "icon",
    "square_icon_background",
    "category",
    "category_sequence",
    "variation_sequence",
    "catalog_mesh",
)


def _staged_package_dir(workspace_path, root=None) -> Path | None:
    """Return the mod's package folder so staged assets can override game ones."""
    if workspace_path is None:
        return None
    try:
        workspace = _resolve_workspace(workspace_path, root)
        metafile = read_mod_metafile(workspace, root)
        package_name = metafile.get("package_folder")
        if package_name:
            return (workspace / package_name).resolve()
    except (OSError, ValueError, FileNotFoundError):
        pass
    return None


def _object_path_content_file(object_path: str, content: Path) -> Path | None:
    """Map a /Game object path to the .uasset that contains it."""
    text = str(object_path or "").strip()
    if not text.startswith("/Game/"):
        return None
    parts = text[len("/Game/"):].split("/")
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        parts = parts[:-1]
    return content.joinpath(*parts).with_suffix(".uasset")


_ITEM_PATH_CACHE: dict[tuple[str, str], list[Path]] = {}


def _item_type_asset_paths(content: Path) -> list[Path]:
    """List every item-type asset, not just the ones under Items/ItemTypes.

    Item types also live in expansion, vehicle, scenario and megastructure
    folders (for example ``U36_Expansion/MegaStructures/Museum/IT_Museum``).
    Some of those avoid the ``IT_`` naming convention, so a cheap property
    signature scan fills in the gaps.
    """
    try:
        cache_key = (str(content), str(get_game_version() or ""))
    except OSError:
        cache_key = (str(content), "")
    cached = _ITEM_PATH_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # The game's files only change with an update, so remember the answer.
    memory = (_game_memory_dir()
              if content == (get_extracted_game_path() / "Astro" / "Content")
              else None)
    known = _read_memory(memory / "item_types.json") if memory else None
    if isinstance(known, list):
        result = [content / rel for rel in known]
        _ITEM_PATH_CACHE[cache_key] = result
        return result

    # Some item types avoid the naming convention (for example legacy
    # research items). Their CDO always carries a WidgetIcon property, so a
    # cheap byte scan over the likely folders fills in the gaps.
    scan_roots = (
        "Items",
        "U32_Expansion",
        "U36_Expansion",
        "U38_Update",
        "U39_Update",
        "U40_Update",
        "U41_Update",
        "Update_2026",
        "Vehicles",
        "Scenarios",
        "Planets",
        "Worlds",
        "Components_Large",
        "Components_Medium",
        "Components_Small",
        "Components_XL",
        "Components_Terrain",
        "Chassis_Blocks",
        "Platforms",
        "Exploration",
        "Missions",
        "Story",
        "Tutorial",
        "Decorators",
        "Rewards",
        "ControlPanels",
        "Symbols",
    )
    found: list[str] = []
    unsure: list[str] = []
    for folder, _folders, names in os.walk(content):
        rel = os.path.relpath(folder, content).replace("\\", "/")
        top = rel.split("/", 1)[0]
        if top == "Developers":     # Developer scratch assets.
            continue
        is_type = (rel + "/").startswith("Items/ItemTypes/")
        # Root-level item assets sit outside every folder above.
        likely = rel == "." or top in scan_roots
        for name in names:
            if not name.lower().endswith(".uasset"):
                continue
            path, stem = os.path.join(folder, name), name[:-len(".uasset")]
            if (is_type or stem.startswith(("IT_", "ItemType_"))
                    or stem.endswith("_IT")):
                found.append(path)
            elif likely:
                unsure.append(path)

    def has_widget_icon(path: str) -> bool:
        try:
            with open(path, "rb") as handle:
                return b"WidgetIcon" in handle.read()
        except OSError:
            return False

    with ThreadPoolExecutor(12) as pool:
        found += [path for path, hit in zip(
            unsure, pool.map(has_widget_icon, unsure, chunksize=64)) if hit]
    result = [Path(path) for path in found]
    result.sort(key=lambda p: str(p).casefold())
    _ITEM_PATH_CACHE[cache_key] = result
    if memory:
        _write_memory(memory / "item_types.json",
                      [path.relative_to(content).as_posix() for path in result])
    return result


def item_editor_data(workspace_path=None,
                     root: str | Path | None = None) -> dict:
    """Return everything the item editor needs in one pass.

    Items prefer the mod's staged copy so saved name, icon, catalog and mesh
    changes show up again when the editor is reopened.
    """
    extracted = get_extracted_game_path(root)
    content = (extracted / "Astro" / "Content").resolve()
    if not content.is_dir():
        return {"items": [], "categories": [], "meshes": [], "icons": []}

    package = _staged_package_dir(workspace_path, root)
    files: list[str] = []
    entries: list[tuple[str, Path]] = []
    for path in _item_type_asset_paths(content):
        rel = path.relative_to(extracted).as_posix()
        source = path.resolve()
        if package is not None:
            candidate = package / rel
            if candidate.is_file():
                source = candidate.resolve()
        files.append(str(source))
        entries.append((rel, source))

    # Custom items live in the mod, not in the game tree, so add them here.
    custom_by_rel: dict[str, dict] = {}
    if workspace_path is not None:
        try:
            plan = read_item_plan(workspace_path, root)
        except (ValueError, OSError, FileNotFoundError):
            plan = {"items": []}
        known_rels = {rel for rel, _source in entries}
        for plan_entry in plan.get("items") or []:
            rel = str(plan_entry.get("asset_rel") or "").replace("\\", "/")
            if not rel or rel in known_rels:
                continue
            try:
                staged = mod_game_asset(workspace_path, rel, root)
            except (FileNotFoundError, ValueError, OSError):
                continue
            if not staged.is_file():
                continue
            files.append(str(staged.resolve()))
            entries.append((rel, staged.resolve()))
            custom_by_rel[rel] = plan_entry

    scanned: dict[str, dict] = {}
    if files:
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump(files, fh)
            list_file = Path(fh.name)
        try:
            data = _aoytrade_json("item-scan", content, list_file, timeout=900)
        finally:
            list_file.unlink(missing_ok=True)
        for scan in data.get("items", []):
            if not isinstance(scan, dict):
                continue
            file_key = str(Path(str(scan.get("file") or "")).resolve()).casefold()
            if file_key:
                scanned[file_key] = scan

    items = []
    for rel, source in entries:
        item = scanned.get(str(source).casefold())
        if not item:
            continue
        item["asset_rel"] = rel
        item["item_path"] = _item_path_for_asset_rel(rel)
        item["internal_name"] = Path(rel).stem
        item["display_name"] = (str(item.get("display_name") or "").strip()
                                or pretty_item_name(item["internal_name"]))
        plan_entry = custom_by_rel.get(rel)
        if plan_entry is not None:
            item["custom"] = True
            item["custom_id"] = plan_entry.get("id")
            item["template_rel"] = plan_entry.get("template_rel")
        else:
            item["custom"] = False
        items.append(item)

    try:
        category_data = _aoytrade_json("category-scan", content, timeout=300)
        categories = [entry for entry in category_data.get("categories", [])
                      if isinstance(entry, dict)]
    except (OSError, ValueError):
        categories = []
    if not categories:
        category_dir = content / "Items" / "ItemTypes" / "CatalogCategories"
        for path in sorted(category_dir.glob("*.uasset"),
                           key=lambda p: str(p).casefold()):
            stem = path.stem
            categories.append({
                "name": stem,
                "label": pretty_item_name(stem),
                "path": (f"/Game/Items/ItemTypes/CatalogCategories/"
                         f"{stem}/{stem}"),
            })
    categories_by_path = {entry.get("path"): entry for entry in categories}

    mesh_dir = content / "TestContent" / "Content"
    meshes = []
    if mesh_dir.is_dir():
        for path in sorted(mesh_dir.rglob("*.uasset"),
                           key=lambda p: str(p).casefold()):
            stem = path.stem
            if not stem.casefold().startswith(("catalog_icon", "catalogue_icon")):
                continue
            rel = path.relative_to(content).with_suffix("").as_posix()
            label = pretty_item_name(stem)
            for prefix in ("Catalog Icon ", "Catalogue Icon "):
                if label.casefold().startswith(prefix.casefold()):
                    label = label[len(prefix):]
                    break
            meshes.append({
                "name": stem,
                "label": label or stem,
                "path": "/Game/" + rel + "/" + stem,
            })

    for item in items:
        item["icon_label"] = pretty_item_name(item.get("icon_name") or "")
        item["category_label"] = str(
            (categories_by_path.get(item.get("category")) or {}).get("label")
            or pretty_item_name(item.get("category_name") or ""))
        item["catalog_mesh_label"] = pretty_item_name(
            item.get("catalog_mesh_name") or "")

    items.sort(key=lambda entry: (entry["display_name"].casefold(),
                                  entry["internal_name"].casefold()))
    try:
        icons = list_mission_icons(root)
    except (OSError, ValueError):
        icons = []
    return {
        "items": items,
        "categories": categories,
        "meshes": meshes,
        "icons": icons,
    }


def set_item_details(workspace_path, game_rel: str, changes: dict,
                     root: str | Path | None = None) -> dict:
    """Stage an item asset and write its display, icon, catalog and mesh fields."""
    rel = str(game_rel or "").replace("\\", "/")
    if not rel:
        raise ValueError("No item asset was selected.")
    payload = {key: changes[key] for key in ITEM_EDITOR_FIELDS if key in changes}
    if not payload:
        raise ValueError("Nothing to change.")
    stage_game_asset(workspace_path, rel, root)
    staged = mod_game_asset(workspace_path, rel, root)
    return _write_item_settings(staged, payload)


def _write_item_settings(staged: str | Path, payload: dict) -> dict:
    """Write a settings payload onto an already-staged item asset."""
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(payload, fh)
        settings_file = Path(fh.name)
    try:
        return _aoytrade_json("item-set", staged, settings_file, timeout=300)
    finally:
        settings_file.unlink(missing_ok=True)


ITEM_PLAN_FILE = ".aoy_items.json"
def read_item_plan(workspace_path: str | Path,
                   root: str | Path | None = None) -> dict:
    """Read this mod's custom item list, creating an empty plan if absent."""
    workspace = _resolve_workspace(workspace_path, root)
    path = workspace / ITEM_PLAN_FILE
    if not path.is_file():
        return {"items": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read item plan: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("Item plan must contain an items list.")
    return data


def write_item_plan(workspace_path: str | Path, data: dict,
                    root: str | Path | None = None) -> None:
    """Save this mod's custom item list."""
    workspace = _resolve_workspace(workspace_path, root)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("Item plan must contain an items list.")
    _write_json(workspace / ITEM_PLAN_FILE, data)


def _validate_new_item_class(class_name: str) -> str:
    name = str(class_name or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,60}", name):
        raise ValueError(
            "Item name must be 3-61 letters, numbers or underscores and "
            "start with a letter.")
    if name.endswith("_C"):
        raise ValueError("Item name must not end with _C.")
    return name


def _game_rel_from_object_path(object_path: str) -> str:
    """Map a /Game object or package path to its game-relative asset path."""
    text = str(object_path or "").replace("\\", "/").strip()
    if not text.startswith("/Game/"):
        return ""
    parts = text[len("/Game/"):].split("/")
    # Object paths arrive as either Package/Object/Object or Package.Object.
    if parts and "." in parts[-1]:
        parts[-1] = parts[-1].split(".", 1)[0]
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        parts = parts[:-1]
    if not parts:
        return ""
    return "Astro/Content/" + "/".join(parts) + ".uasset"


def _game_content_file(game_rel: str, root: str | Path | None = None) -> Path:
    extracted = get_extracted_game_path(root)
    return extracted / str(game_rel).replace("\\", "/")


def _is_mod_object_path(object_path: str) -> bool:
    return str(object_path or "").replace("\\", "/").startswith("/Game/Mods/")


def _game_object_exists(object_path: str, root=None) -> bool:
    """Whether a /Game/ asset is in the extracted game files.

    Mod-owned assets live in the workspace, not the extracted game files, so
    they are given the benefit of the doubt.
    """
    text = str(object_path or "").replace("\\", "/").strip()
    if _is_mod_object_path(text):
        return True
    rel = _game_rel_from_object_path(text)
    return bool(rel) and _game_content_file(rel, root).is_file()


def _package_parts(object_path: str) -> list[str]:
    """The package of a /Game/ object path as path pieces."""
    parts = [p for p in str(object_path or "").replace("\\", "/").split("/")
             if p]
    if not parts:
        return []
    if "." in parts[-1]:
        parts[-1] = parts[-1].split(".", 1)[0]
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        parts = parts[:-1]
    return parts


def _resolve_mesh_object_path(object_path: str, root=None) -> str:
    """The real mesh for a catalog entry, trying lettered variants.

    A few catalog entries point at an unnumbered mesh name (for example
    Catalog_Icon_Plant_Hazard) while the game ships the lettered versions
    (_A, _B, ...). Use the first one that exists so the preview still shows.
    """
    text = str(object_path or "").replace("\\", "/").strip()
    if _game_object_exists(text, root) or _is_mod_object_path(text) \
            or not text.startswith("/Game/"):
        return text
    parts = _package_parts(text)
    if not parts:
        return text
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        name = parts[-1] + "_" + letter
        candidate = "/" + "/".join(parts[:-1] + [name, name])
        if _game_object_exists(candidate, root):
            return candidate
    return text


def sync_custom_item_integrator(workspace_path, plan: dict,
                                root: str | Path | None = None) -> None:
    """Register the plan's custom items through the mod integrator.

    Custom items are real blueprint pairs under ``/Game/Mods/AOY/<mod>/``. The
    ItemType goes into the master + known item lists and the PhysicalItem
    blueprint goes into the printers picked for it (the backpack printer until
    the printer editor says otherwise). Refs that this plan no longer owns are
    pruned.
    """
    workspace = _resolve_workspace(workspace_path, root)
    rebuild_integrator(workspace, root)
    refresh_slot_lists(workspace, plan, root)
    path = _mod_metadata_path(workspace, root)
    data = _load_package_metadata(path)
    integrator = data.get("integrator")
    if not isinstance(integrator, dict):
        integrator = {}
    entries = integrator.get("item_list_entries")
    if not isinstance(entries, dict):
        entries = {}

    it_refs = sorted({str(item.get("it_ref") or "").strip()
                      for item in plan.get("items") or []
                      if str(item.get("it_ref") or "").strip()})
    bp_refs: dict[str, list[str]] = {name: [] for name in PRINTER_TARGETS}
    for item in plan.get("items") or []:
        ref = str(item.get("bp_ref") or "").strip()
        chosen = item.get("printers")
        if not isinstance(chosen, list):
            chosen = ["Backpack Printer"]
        for name in chosen:
            if ref and name in bp_refs:
                bp_refs[name].append(ref)

    def merge(target: str, prop: str, refs: list[str], prefix: str) -> None:
        current = entries.get(target)
        if not isinstance(current, dict):
            current = {}
        kept = [r for r in current.get(prop) or []
                if isinstance(r, str) and not r.startswith(prefix)]
        current[prop] = sorted(set(kept) | set(refs))
        entries[target] = current

    prefix = KIT_MOD_ROOT + "/"
    merge(MASTER_ITEM_LIST, "ItemTypes", it_refs, prefix)
    merge(KNOWN_ITEM_LIST, "ItemTypes", it_refs, prefix)
    for name, refs in bp_refs.items():
        target = PRINTER_TARGETS[name]["metadata_key"]
        merge(target, INTEGRATOR_LIST_PROP, refs, prefix)
        if not entries[target][INTEGRATOR_LIST_PROP]:
            entries.pop(target)
    if not entries[MASTER_ITEM_LIST].get("ItemTypes"):
        entries.pop(MASTER_ITEM_LIST, None)
    if not entries[KNOWN_ITEM_LIST].get("ItemTypes"):
        entries.pop(KNOWN_ITEM_LIST, None)
    integrator["item_list_entries"] = entries
    data["integrator"] = integrator
    _write_json(path, data)


# An item has two of these. Its "size" is the slot size it fits in and decides
# the base (the last value) the game puts under items like that. Its
# "model_size" is how big it looks (width and height in game units).
# No size: only the mod's own slots take the item. No model size: the model is
# as big as it is made.
NO_SIZE = -1
ITEM_SIZES = {
    # The base of the game's platforms: it settles on the ground.
    NO_SIZE: (0.0, 0.0, "/Game/Slots/ChassisSlots/Platform_BodySlot"),
    0: (55.0, 70.0, "/Game/Slots/ResourceSlotBody"),
    1: (100.0, 120.0, "/Game/Slots/ResourceSlotBody"),
    2: (275.0, 330.0, "/Game/Slots/ChassisSlots/Chassis_BodySlot"),
    3: (530.0, 640.0, "/Game/Slots/ChassisSlots/LargeChassis_BodySlot"),
    4: (1070.0, 1300.0, "/Game/Slots/ChassisSlots/XLChassis_BodySlot"),
}
ITEM_BASE = "BodySlot"


def _item_size(value) -> int:
    """The chosen size (T0 to T4, or NO_SIZE). Items from before the choice are T1."""
    try:
        size = int(value)
    except (TypeError, ValueError):
        return 1
    return size if size in ITEM_SIZES else 1


def model_size(item: dict) -> int:
    """How big an item looks, whatever slots it fits in."""
    if item.get("model_size") is not None:
        return _item_size(item["model_size"])
    # Items from before this choice: their slot size also sized the model.
    size = _item_size(item.get("size"))
    if size != NO_SIZE:
        return size
    # Models made for the catalog's pictures are huge; their name says the
    # size of the real thing.
    mesh = str(item.get("catalog_mesh") or item.get("mesh_object") or "")
    named = re.search(r"/catalog_icon[^/]*_T([1-4])$", mesh, re.IGNORECASE)
    return int(named[1]) if named and not item.get("mesh_source") else NO_SIZE


def fit_model(origin, extent, size) -> dict:
    """How to shrink or grow a model to its model size and put it on the ground.

    ``origin`` and ``extent`` are the middle and half size of the model. A point
    p of the model ends up at p * scale + offset.
    """
    width, height, _base = ITEM_SIZES[_item_size(size)]
    x, y, z = (max(abs(float(v)), 1e-3) for v in extent)
    scale = min(width / (2 * max(x, y)), height / (2 * z)) if width else 1.0
    middle = [float(v) * scale for v in origin]
    return {"scale": scale, "half": [x * scale, y * scale, z * scale],
            "offset": [-middle[0], -middle[1], z * scale - middle[2]]}


# The same two functions for the script Unreal runs. Read once, right away:
# AOY's own file can change while AOY is open.
_SIZE_CODE = inspect.getsource(_item_size) + inspect.getsource(fit_model)


def _blocked_slots(value) -> list[str]:
    """The custom slot types an item was told not to fit in."""
    return sorted({str(slot_id).strip() for slot_id in value or []} - {""})


def refused_slots(item: dict, slot_types) -> list[str]:
    """The custom slot types that have to refuse an item.

    An item without a size fits only the slots that were ticked for it. Ones
    saved before that have a list of slots they don't fit, like other items.
    """
    allowed = item.get("allowed_slots")
    if _item_size(item.get("size")) != NO_SIZE or allowed is None:
        return _blocked_slots(item.get("blocked_slots"))
    return [str(slot["id"]) for slot in slot_types or []
            if str(slot["id"]) not in allowed]


def _uses_on_use(logic) -> bool:
    """Whether anything is plugged into the logic's On Use node."""
    logic = logic if isinstance(logic, dict) else {}
    ids = {node.get("id") for node in logic.get("nodes") or []
           if node.get("kind") == "event"
           and (node.get("event") or "use") == "use"}
    return any(edge["from"][0] in ids or edge["to"][0] in ids
               for edge in logic.get("edges") or [])


def _kit_spec_from_changes(changes: dict, name: str) -> dict:
    """Normalise UI create/edit changes into a kit build spec."""
    recipe = changes.get("recipe")
    if not isinstance(recipe, list) or not recipe:
        recipe = [{"item_path": "/Game/Items/ItemTypes/Minables/Organic/Organic",
                   "count": 1}]
    return {
        "display_name": str(changes.get("name") or name),
        "description": str(changes.get("description") or ""),
        "tooltip_subtitle": str(changes.get("tooltip_subtitle") or "").strip(),
        "size": _item_size(changes.get("size")),
        "model_size": model_size(changes),
        "movable": changes.get("movable") is not False,
        "usable": _uses_on_use(changes.get("logic")),
        "blocked_slots": _blocked_slots(changes.get("blocked_slots")),
        "allowed_slots": None if changes.get("allowed_slots") is None
        else _blocked_slots(changes["allowed_slots"]),
        "icon_source": str(changes.get("icon_source") or "").strip(),
        "surface_source": str(changes.get("surface_source") or "").strip(),
        "surface_low_color": changes.get("surface_low_color"),
        "surface_high_color": changes.get("surface_high_color"),
        "surface_split": changes.get("surface_split"),
        "icon_object": str(changes.get("icon") or "").strip(),
        "mesh_source": str(changes.get("mesh_source") or "").strip(),
        "mesh_object": str(changes.get("catalog_mesh")
                           or changes.get("model") or "").strip(),
        "category": str(changes.get("category") or "").strip(),
        "square_icon_background": changes.get("square_icon_background"),
        "icon_color": changes.get("icon_color"),
        "icon_background": changes.get("icon_background"),
        "category_sequence": changes.get("category_sequence", 0),
        "variation_sequence": changes.get("variation_sequence", 0),
        "recipe": recipe,
        "connectors": list(changes.get("connectors") or []),
        "power_links": sorted(power_links(
            changes.get("logic"), _item_ios(changes.get("connectors")))),
        "creative_packaged": bool(changes.get("creative_packaged", False)),
        "unlock_cost": changes.get("unlock_cost", 0),
    }


# The catalog page the game keeps each size of item on, T0 to T4.
CATALOG_PAGES = ("Backpack", "Backpack", "SmFab", "MedFab", "LgFab")
CATALOG_END = 90            # Past every place the game uses itself.


def catalog_spot(item: dict) -> dict:
    """Where an item sits in the catalog; without a page it can't be found."""
    if item.get("category"):
        return {"category": item["category"],
                "category_sequence": item.get("category_sequence") or 0,
                "variation_sequence": item.get("variation_sequence") or 0}
    printers = [name for name in PRINTER_TARGETS
                if name in (item.get("printers") or ())]
    # The pages are the printers, so an item sits with the first one it's in.
    place = (list(PRINTER_TARGETS).index(printers[0]) + 1 if printers
             else max(0, _item_size(item.get("size"))))
    page = f"ItemCategory_{CATALOG_PAGES[place]}"
    return {"category": f"/Game/Items/ItemTypes/CatalogCategories/{page}/{page}",
            "category_sequence": CATALOG_END, "variation_sequence": 0}


# How the game itself shows most items: a blue icon on a white tile.
BADGE_BLUE = "#129af0"
WHITE_BADGE = "/Game/UI/Textures/Icons/Mouse-Kb/ui_kb_num_blank/ui_kb_num_blank"


def badge_colors(item: dict) -> tuple[str, str]:
    """An item's icon color and the color behind it ("" for nothing)."""
    square = item.get("square_icon_background")
    color, back = item.get("icon_color"), item.get("icon_background")
    return (color or (BADGE_BLUE if square else "#ffffff"),
            back if back is not None else ("#ffffff" if square else ""))


def _badge_look(spec: dict, blueprint: str) -> dict:
    """What the picture next to an item's name looks like in the game."""
    color, back = badge_colors(spec)

    def linear(part: str) -> float:
        value = int(part, 16) / 255
        return (value / 12.92 if value <= 0.04045
                else ((value + 0.055) / 1.055) ** 2.4)

    tile = blueprint.removesuffix("_BP") + "Badge"
    return {
        "color": [linear(color[i:i + 2]) for i in (1, 3, 5)] + [1.0],
        "background": ("" if not back else WHITE_BADGE if back == "#ffffff"
                       else f"{tile}/{tile.rsplit('/', 1)[-1]}"),
        # Only then does an item without logic need a tooltip of its own.
        "chosen": (spec.get("icon_color") is not None
                   and (color, back) != (BADGE_BLUE, "#ffffff")),
    }


def _badge_tile(target: Path, color: str) -> None:
    """Draw the rounded tile behind an icon; the game can't tint its own."""
    from PIL import Image, ImageDraw
    corners = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, 511, 511), 88, fill=255)
    tile = Image.new("RGB", (128, 128), color)
    tile.putalpha(corners.resize((128, 128), Image.Resampling.LANCZOS))
    tile.save(target)


def _io_slot_name(name: str, index: int) -> str:
    """Turn an IO ID into a valid blueprint component variable name."""
    clean = re.sub(r"[^A-Za-z0-9_]", "_", str(name or "")).strip("_")
    if clean.isdigit():
        return f"IO{clean}"
    if not clean or not clean[0].isalpha():
        return f"IO{index + 1}"
    return clean


IO_SLOT_TYPES = {
    "cable_plug": {
        "label": "Cable Plug",
        "slot_class": "/Game/Slots/PowerSlot_StreamingCable",
        "storage": False,
    },
    "t1": {
        "label": "T1 Slot",
        "slot_class": "/Game/Slots/ChassisSlots/ChassisSlot_T1",
        "storage": True,
    },
    "t2": {
        "label": "T2 Slot",
        "slot_class": "/Game/Slots/ChassisSlots/ChassisSlot",
        "storage": True,
    },
    "t3": {
        "label": "T3 Slot",
        "slot_class": "/Game/Slots/ChassisSlots/LargeChassisSlot",
        "storage": True,
    },
    "t4": {
        "label": "T4 Slot",
        "slot_class": "/Game/Slots/ChassisSlots/XLChassisSlot_Extended",
        "storage": True,
    },
}


SLOT_TYPES_FILE = ".aoy_slottypes.json"
SLOT_GRID = 8
SLOT_PAD_TOP = 3.0
SLOT_FIT_TIERS = (1, 2, 3, 4)
SLOT_FIT_NAMES = {1: "Small (T1)", 2: "Medium (T2)", 3: "Large (T3)",
                  4: "Extra Large (T4)"}
SLOT_FIT_COLORS = {1: "#6ee7a8", 2: "#ffc857", 3: "#c79bff", 4: "#ff8fa3"}
SLOT_FIT_SLOTLETS = {1: 1, 2: 2, 3: 4, 4: 8}


def _slot_types_path(workspace_path, root=None) -> Path:
    return _resolve_workspace(workspace_path, root) / SLOT_TYPES_FILE


def _slot_point(value):
    """One whole-number grid point from saved design data, or None.

    The design grid has no edge: larger slots (like two XL shapes side by
    side) simply use points past the old 8 x 8 starter square.
    """
    try:
        x, y = (int(round(float(value[0]))), int(round(float(value[1]))))
    except (TypeError, ValueError, IndexError):
        return None
    return [x, y]


def _clean_slot_fits(raw, slotlets) -> dict:
    """Tidy which slotlets each item size fits on.

    Every size has spots made of 1, 2, 4 or 8 drawn slotlets ("t1".."t4").
    Spots of one size don't share slotlets, and a spot of one size is either
    inside, around or apart from the spots of the other sizes.
    """
    pool = {tuple(point) for point in slotlets}
    cleaned = {f"t{tier}": [] for tier in SLOT_FIT_TIERS}
    if not isinstance(raw, dict):
        return cleaned
    accepted: list[frozenset] = []
    for tier in reversed(SLOT_FIT_TIERS):
        size = SLOT_FIT_SLOTLETS[tier]
        taken: set = set()
        for group in raw.get(f"t{tier}") or []:
            if not isinstance(group, (list, tuple)):
                continue
            points = []
            for item in group:
                xy = _slot_point(item)
                if xy is None or tuple(xy) not in pool:
                    continue
                if xy in points:
                    continue
                points.append(xy)
            if len(points) != size:
                continue
            here = frozenset(tuple(point) for point in points)
            if here & taken:
                continue
            if any(here != other and here & other
                   and not (here <= other or other <= here)
                   for other in accepted):
                continue
            taken |= here
            accepted.append(here)
            cleaned[f"t{tier}"].append(points)
    return cleaned


def _clean_slot_shape(data) -> dict:
    """Tidy a slot type's drawn strokes and slotlets onto whole grid points."""
    data = data if isinstance(data, dict) else {}
    strokes = []
    for raw in data.get("strokes") or []:
        points = []
        for point in raw or []:
            xy = _slot_point(point)
            if xy is not None and (not points or points[-1] != xy):
                points.append(xy)
        if len(points) >= 2:
            strokes.append(points)
    slotlets = []
    for point in data.get("slotlets") or []:
        xy = _slot_point(point)
        if xy is not None and xy not in slotlets:
            slotlets.append(xy)
    shape = {"strokes": strokes, "slotlets": slotlets}
    if "fits" in data:
        shape["fits"] = _clean_slot_fits(data.get("fits"), slotlets)
    return shape


def _builtin_slot_shapes() -> list[dict]:
    """The slot shapes that can be pasted, laid out like the real game.

    Small (T1) isn't here because it's just a single slotlet drawn with a
    right-click.  The others are only the lines and slotlets you see on the
    game's platforms, with nothing drawn around them.  Each one says where every smaller size fits inside it, the same nested way
    the game's own slot trees are built.
    """
    def make(shape_id, name, strokes, slotlets, fits):
        return {"id": shape_id, "name": name, "builtin": True,
                **_clean_slot_shape({"strokes": strokes,
                                     "slotlets": slotlets, "fits": fits})}

    shapes = []
    # Small (T1) is just one slotlet, so it isn't a paste shape.
    # The distances come from ChassisSlot, LargeChassisSlot and XLChassisSlot.
    # Medium (T2): two slotlets joined by a line.
    t2 = [[0, 0], [18, 0]]
    shapes.append(make("t2", "Medium (T2)", [t2], t2, {
        "t1": [[point] for point in t2], "t2": [t2]}))
    # Large (T3): an H, two Medium lines joined through their middles.
    left, right = [[0, 0], [0, 18]], [[34, 0], [34, 18]]
    t3 = left + right
    shapes.append(make("t3", "Large (T3)", [left, right, [[0, 9], [34, 9]]],
                       t3, {
        "t1": [[point] for point in t3],
        "t2": [left, right],
        "t3": [t3]}))
    # Extra Large (T4): two Large ones on their side, joined the same way.
    lines, pairs, blocks = [], [], []
    for x in (0, 47):
        top, bottom = [[x, 0], [x + 18, 0]], [[x, 34], [x + 18, 34]]
        pairs += [top, bottom]
        blocks.append(top + bottom)
        lines += [top, bottom, [[x + 9, 0], [x + 9, 34]]]
    t4 = blocks[0] + blocks[1]
    shapes.append(make("t4", "Extra Large (T4)",
                       lines + [[[9, 17], [56, 17]]], t4, {
        "t1": [[point] for point in t4],
        "t2": pairs, "t3": blocks, "t4": [t4]}))
    return shapes


def slot_shapes(slot_types=None) -> list[dict]:
    """Slot shapes that can be pasted into a slot design.

    Starts with the three built-in pastable sizes (Medium, Large and Extra
    Large; Small is just a single slotlet) and adds the mod's own saved slot
    types (``slot_types`` as returned by list_slot_types).
    """
    shapes = _builtin_slot_shapes()
    for entry in slot_types or ():
        if not isinstance(entry, dict):
            continue
        shape_id = str(entry.get("id") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not shape_id or not name:
            continue
        shapes.append({"id": shape_id, "name": name, "builtin": False,
                       **_clean_slot_shape(entry)})
    return shapes


def slot_shape_bounds(shape) -> tuple[int, int, int, int] | None:
    """Smallest and largest grid x/y a slot shape touches, or None."""
    cleaned = _clean_slot_shape(shape)
    xs, ys = [], []
    for stroke in cleaned["strokes"]:
        for point in stroke:
            xs.append(point[0])
            ys.append(point[1])
    for point in cleaned["slotlets"]:
        xs.append(point[0])
        ys.append(point[1])
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def slot_shape_at(shape, x, y) -> dict:
    """A copy of a slot shape whose top-left corner sits at grid point (x, y)."""
    cleaned = _clean_slot_shape(shape)
    bounds = slot_shape_bounds(cleaned)
    if bounds is None:
        return cleaned
    dx = int(round(float(x))) - bounds[0]
    dy = int(round(float(y))) - bounds[1]

    def move(point):
        return [point[0] + dx, point[1] + dy]

    moved = {
        "strokes": [[move(p) for p in stroke]
                    for stroke in cleaned["strokes"]],
        "slotlets": [move(p) for p in cleaned["slotlets"]],
    }
    if "fits" in cleaned:
        moved["fits"] = {
            f"t{tier}": [[move(p) for p in group]
                         for group in cleaned["fits"].get(f"t{tier}") or []]
            for tier in SLOT_FIT_TIERS}
    return moved


def merge_slot_shape(base, shape, at=None) -> dict:
    """Paste a slot shape's lines, slotlets and fit spots onto a drawing.

    ``at`` is the grid point where the pasted shape's top-left corner goes
    (None keeps the shape where it is).  The existing drawing stays and any
    fit spots that would clash are dropped the way the designer drops them.
    """
    base_clean = _clean_slot_shape(base)
    overlay = (slot_shape_at(shape, at[0], at[1]) if at is not None
               else _clean_slot_shape(shape))
    strokes = [[list(p) for p in stroke] for stroke in base_clean["strokes"]]
    strokes += [[list(p) for p in stroke] for stroke in overlay["strokes"]]
    slotlets = [list(p) for p in base_clean["slotlets"]]
    for point in overlay["slotlets"]:
        if point not in slotlets:
            slotlets.append(list(point))
    result = {"strokes": strokes, "slotlets": slotlets}
    if "fits" in base_clean or "fits" in overlay:
        combined = {}
        base_fits = base_clean.get("fits") or {}
        over_fits = overlay.get("fits") or {}
        for tier in SLOT_FIT_TIERS:
            key = f"t{tier}"
            combined[key] = (list(base_fits.get(key) or [])
                             + list(over_fits.get(key) or []))
        result["fits"] = _clean_slot_fits(combined, slotlets)
    return result


# The choices made for the game's own slots, as the spots that are left on.
GAME_SLOTS_FILE = ".aoy_gameslots.json"


def _game_slot(tier: int, files: tuple, tree: list) -> dict:
    shape = next(s for s in _builtin_slot_shapes() if s["id"] == f"t{tier}")
    return {"tier": tier, "shape": shape, "tree": tree, "files": tuple(
        f"Astro/Content/Slots/ChassisSlots/{name}.uasset" for name in files)}


def _game_slots() -> dict[str, dict]:
    """The game's slots that can be changed, with each spot's own component.

    The components were matched with the drawings by where they sit in the
    game. Platforms, rovers and some machines use different copies of the same
    slot, so every copy gets the same change. Small slots are a single spot,
    so there is nothing in them to choose.
    """
    def pair(name, one, two, split, first=1, second=2):
        return {"at": f"Subslot {name}", "spot": [one, two], "parts": [
            {"at": f"Subslot {name}{split}{first}", "spot": [one]},
            {"at": f"Subslot {name}{split}{second}", "spot": [two]}]}

    def block(name, *pairs):
        return {"at": f"Subslot {name}", "parts": list(pairs),
                "spot": [p for part in pairs for p in part["spot"]]}

    medium = [{"at": "Subslot 1", "spot": [[0, 0]]},
              {"at": "Subslot 2", "spot": [[18, 0]]}]
    large = [pair("1", [0, 0], [0, 18], "_"),
             pair("2", [34, 0], [34, 18], "_")]
    extra = [block("1", pair("1 1", [47, 0], [65, 0], " ", 2, 1),
                   pair("1 2", [47, 34], [65, 34], " ", 2, 1)),
             block("2", pair("2 1", [0, 0], [18, 0], " ", 2, 1),
                   pair("2 2", [0, 34], [18, 34], " "))]
    return {
        "t2": _game_slot(2, ("ChassisSlot", "ChassisSlot_Tier2"), medium),
        "t3": _game_slot(3, ("LargeChassisSlot",), large),
        "t4": _game_slot(4, ("XLChassisSlot", "XLChassisSlot_Extended"),
                         extra),
    }


GAME_SLOTS = _game_slots()


def _spot_key(points) -> frozenset:
    return frozenset(tuple(point) for point in points)


def _read_game_slots(workspace_path, root=None) -> dict[str, dict]:
    """The spots left on in each game slot this mod changes."""
    path = _resolve_workspace(workspace_path, root) / GAME_SLOTS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {slot_id: _game_slot_fits(slot_id, data[slot_id])
            for slot_id in GAME_SLOTS if isinstance(data.get(slot_id), dict)}


def _write_game_slots(workspace_path, choices: dict, root=None) -> None:
    path = _resolve_workspace(workspace_path, root) / GAME_SLOTS_FILE
    if choices:
        _write_json(path, choices)
    else:
        path.unlink(missing_ok=True)


def _game_slot_fits(slot_id: str, fits) -> dict:
    """The game's own spots that are in ``fits``, in the game's order."""
    wanted = fits if isinstance(fits, dict) else {}
    result = {}
    for key, spots in GAME_SLOTS[slot_id]["shape"]["fits"].items():
        on = {_spot_key(spot) for spot in wanted.get(key) or []}
        result[key] = [spot for spot in spots if _spot_key(spot) in on]
    return result


def list_game_slots(workspace_path, root=None) -> list[dict]:
    """The game's own slots, with the spots this mod leaves on."""
    choices = _read_game_slots(workspace_path, root)
    return [{"id": slot_id, "name": slot["shape"]["name"],
             "strokes": slot["shape"]["strokes"],
             "slotlets": slot["shape"]["slotlets"],
             "spots": slot["shape"]["fits"],
             "fits": choices.get(slot_id, slot["shape"]["fits"]),
             "changed": slot_id in choices}
            for slot_id, slot in GAME_SLOTS.items()]


def _game_slot_plan(slot_id: str, fits: dict) -> dict:
    """What the helper has to change in a game slot for these spots."""
    slot = GAME_SLOTS[slot_id]
    refused, off = [], set()
    for tier in SLOT_FIT_TIERS:
        spots = slot["shape"]["fits"][f"t{tier}"]
        left = {_spot_key(spot) for spot in fits[f"t{tier}"]}
        if spots and not left:
            # The slot turns the whole size away, so its places can stay.
            refused.append(tier)
        else:
            off |= {_spot_key(spot) for spot in spots} - left

    def build(parts) -> dict:
        return {"slots": [None if _spot_key(part["spot"]) in off
                          else part["at"] for part in parts],
                "subs": [build(part["parts"]) for part in parts
                         if part.get("parts")]}

    return {"slot_tier": slot["tier"], "refused": refused,
            "tree": build(slot["tree"]) if off else None}


def _unstage_game_slot(workspace_path, slot_id: str, root=None) -> None:
    """Take a game slot's files out of the mod."""
    workspace = _resolve_workspace(workspace_path, root)
    files = GAME_SLOTS[slot_id]["files"]
    for rel in files:
        target = mod_game_asset(workspace, rel, root)
        for sibling in target.parent.glob(target.stem + ".*"):
            if sibling.is_file() and not sibling.is_symlink():
                sibling.unlink()
        for folder in list(target.parents)[:4]:     # Up to Astro, if empty.
            try:
                folder.rmdir()
            except OSError:
                break
    editors = read_workspace_editors(workspace, root)
    left = [rel for rel in editors.pop("slots", []) if rel not in files]
    if left:
        editors["slots"] = left
    marker = _workspace_editors_path(workspace, root)
    if editors:
        _write_json(marker, editors)
    else:
        marker.unlink(missing_ok=True)


def _build_game_slot(workspace_path, slot_id: str, fits: dict,
                     root=None) -> None:
    """Make a changed game slot from the game's own files."""
    import tempfile
    files = GAME_SLOTS[slot_id]["files"]
    with tempfile.TemporaryDirectory() as folder:
        plan = Path(folder) / "slot.json"
        plan.write_text(json.dumps(_game_slot_plan(slot_id, fits)),
                        encoding="utf-8")
        for rel in files:
            override_asset_from_game(workspace_path, rel, root, mirror=True)
            _aoytrade_json("bp-slot-tree",
                           mod_game_asset(workspace_path, rel, root), plan,
                           timeout=300)
    mark_workspace_editor(workspace_path, "slots", files, root)


def save_game_slot(workspace_path, slot_id: str, fits: dict,
                   root=None) -> None:
    """Choose which spots of a game slot stay on, everywhere in the game."""
    if slot_id not in GAME_SLOTS:
        raise ValueError(f"Unknown game slot: {slot_id}")
    fits = _game_slot_fits(slot_id, fits)
    if fits == GAME_SLOTS[slot_id]["shape"]["fits"]:
        reset_game_slot(workspace_path, slot_id, root)
        return
    try:
        _build_game_slot(workspace_path, slot_id, fits, root)
    except Exception:
        # Never leave one half changed: the game's own slot is used instead.
        reset_game_slot(workspace_path, slot_id, root)
        raise
    _write_game_slots(workspace_path, {
        **_read_game_slots(workspace_path, root), slot_id: fits}, root)


def reset_game_slot(workspace_path, slot_id: str, root=None) -> None:
    """Use the game's own slot again."""
    choices = _read_game_slots(workspace_path, root)
    choices.pop(slot_id, None)
    _write_game_slots(workspace_path, choices, root)
    _unstage_game_slot(workspace_path, slot_id, root)


def rebuild_game_slots(workspace_path, root=None) -> None:
    """Make every changed game slot again."""
    for slot_id, fits in _read_game_slots(workspace_path, root).items():
        _build_game_slot(workspace_path, slot_id, fits, root)


def _read_slot_types(workspace_path, root=None) -> tuple[list[dict], int]:
    """The saved slots and the highest number a slot ever had."""
    try:
        data = json.loads(_slot_types_path(workspace_path, root)
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return [], 0
    if not isinstance(data, dict):
        return [], 0

    def number(value) -> int:
        text = str(value or "")
        return int(text) if text.isascii() and text.isdigit() else 0

    entries = [entry for entry in data.get("slots") or []
               if isinstance(entry, dict) and str(entry.get("id") or "").strip()]
    # Slots used to have names, and their ids came from those. Items point at
    # the ids, so such a slot keeps its id and gets a number to show.
    numbers = [number(entry.get("number")) or number(entry["id"])
               for entry in entries]
    last = max([number(data.get("last")), *numbers])
    result = []
    for entry, shown in zip(entries, numbers):
        if not shown:
            last += 1
            shown = last
        result.append({"id": str(entry["id"]).strip(), "number": shown,
                       "name": f"Slot {shown}", **_clean_slot_shape(entry)})
    return result, last


def list_slot_types(workspace_path, root=None) -> list[dict]:
    """The custom slot types this mod made, in the order they were made."""
    return _read_slot_types(workspace_path, root)[0]


def _write_slot_types(workspace_path, slots, last: int, root=None) -> None:
    _write_json(_slot_types_path(workspace_path, root),
                {"slots": slots, "last": last})


def save_slot_type(workspace_path, slot: dict, root=None) -> dict:
    """Create or update a custom slot type; returns the saved entry."""
    slots, last = _read_slot_types(workspace_path, root)
    shape = _clean_slot_shape(slot)
    slot_id = str(slot.get("id") or "").strip()
    for index, old in enumerate(slots):
        if old["id"] == slot_id:
            entry = {key: old[key] for key in ("id", "number", "name")} | shape
            slots[index] = entry
            break
    else:
        last += 1
        entry = {"id": str(last), "number": last, "name": f"Slot {last}",
                 **shape}
        slots.append(entry)
    _write_slot_types(workspace_path, slots, last, root)
    return entry


def delete_slot_type(workspace_path, slot_id, root=None) -> bool:
    slots, last = _read_slot_types(workspace_path, root)
    kept = [entry for entry in slots if entry["id"] != str(slot_id)]
    if len(kept) == len(slots):
        return False
    # The last number is kept: an item could still have the deleted slot on
    # it, and a new slot must not take its place.
    _write_slot_types(workspace_path, kept, last, root)
    _remove_staged_slot_visual(workspace_path, slot_id, root)
    return True


def _custom_slot_asset_name(slot_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9]+", "_", str(slot_id or "")).strip("_")
    return "AOYSlot_" + (safe or "Slot")


# On an item without a size, so the mod's own slots know it from the game's
# items that can't go in slots.
OWN_SLOTS_TAG = "AOYOwnSlots"


def slot_block_tag(slot_id: str) -> str:
    """The mark on an item that keeps it out of a custom slot type."""
    return "AOYNoFit_" + _custom_slot_asset_name(slot_id)


def slot_accepts_size(entry: dict, size) -> bool | None:
    """Whether a custom slot type takes items of a size.

    None when the slot has no sizes chosen: the game decides, so an item
    can't be kept out of it.
    """
    plan = slot_fit_plan(entry)
    if plan is None:
        return False if _item_size(size) == NO_SIZE else None
    if _item_size(size) == NO_SIZE:
        return bool(plan["allowed"])    # It takes the whole slot.
    return max(1, _item_size(size)) in plan["allowed"]


def _item_tier(spec: dict) -> int:
    """The size the game sees. An item without one is as big as the whole
    slot it goes in, so only one fits and nothing else fits beside it.

    When the slots it fits differ, the smallest counts, so it fits them all.
    """
    size = _item_size(spec.get("size"))
    if size != NO_SIZE:
        return max(1, size)
    slots = spec.get("slot_types") or []
    refused = refused_slots(spec, slots)
    return min((slot_fit_plan(slot)["slot_tier"]
                for slot in slots if str(slot.get("id")) not in refused
                and slot_accepts_size(slot, NO_SIZE)), default=1)


def custom_slot_class(workspace_path, slot_id: str, root=None) -> str:
    """The game slot blueprint a custom slot type uses in this mod."""
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    mod_name = str(metafile.get("mod_name") or "Mod")
    return f"{_kit_package_path(mod_name)}/{_custom_slot_asset_name(slot_id)}"


# A slot the game doesn't put on the power network is marked Unpowered. That is
# a setting of the slot's own file, so every slot that carries no power is a
# copy with that mark.
def _off_slot_class(package: str, slot_class: str, drawn: bool) -> str:
    """The version of a slot that carries no power."""
    name = slot_class.rsplit("/", 1)[-1]
    return f"{package}/{name}_Off" if drawn else f"{package}/AOYOff_{name}"


# The ModdingKit lacks this one, so a close one stands in until it's cooked.
KIT_STAND_INS = {"/Game/Slots/ChassisSlots/XLChassis_BodySlot":
                 "/Game/Slots/ChassisSlots/XLChassis_BodySlot_Extended"}


# How far a cable pulled from a plug reaches, in metres (100 Unreal units).
# It snaps a metre after that, as the game's own cable does.
CABLE_NORMAL = 12
CABLE_METERS = (2, 100)
CABLE_GAME = "/Game/Connectors/PowerCable_Streaming"
CABLE_STAND_IN = "AOYCableStandIn"


def cable_meters(value) -> int:
    """A cable length that can be used; the normal one when there is none."""
    try:
        meters = round(float(value))
    except (TypeError, ValueError, OverflowError):
        return CABLE_NORMAL
    return max(CABLE_METERS[0], min(CABLE_METERS[1], meters))


def _slot_list_name(slot_name: str) -> str:
    """The list of items that may not go in a custom slot type."""
    return slot_name + "List"


def _slot_stems(slot_id: str) -> set[str]:
    """The files a custom slot type is built into, with and without power."""
    name = _custom_slot_asset_name(slot_id)
    return {stem for made in (name, name + "_Off")
            for stem in (made, made + "Mesh", _slot_list_name(made))}


def slot_part_names(slot_types, names) -> set[str]:
    """Which of these files AOY made for slots, so they're no loose files."""
    known = {stem for slot in slot_types for stem in _slot_stems(slot["id"])}
    return {name for name in names
            if name in known
            or name.startswith(("AOYOff_", "AOYPlug_", "AOYCable_"))}


def refresh_slot_lists(workspace_path, plan: dict, root=None) -> None:
    """Write down for every built slot which of the mod's items it refuses.

    The game itself looks at this list. It never asks the slot's own
    AcceptsItem function.
    """
    import tempfile
    folder = _staged_slot_folder(workspace_path, root)
    if folder is None:
        return
    slots = list_slot_types(workspace_path, root)
    for slot, powered in itertools.product(slots, ("", "_Off")):
        listed = folder / (_slot_list_name(
            _custom_slot_asset_name(slot["id"]) + powered) + ".uasset")
        if not listed.is_file():
            continue
        refs = [str(item["it_ref"]) for item in plan.get("items") or []
                if item.get("it_ref")
                and str(slot["id"]) in refused_slots(item, slots)]
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "items.json"
            data.write_text(json.dumps(refs), encoding="utf-8")
            _aoytrade_json("item-list-set", listed, data)


def _slot_types_for_workspace(workspace_path, root=None) -> list[dict]:
    """Custom slot types with the slot blueprint each one builds into."""
    entries = list_slot_types(workspace_path, root)
    for entry in entries:
        entry["slot_class"] = custom_slot_class(workspace_path, entry["id"],
                                                root)
    return entries


def _staged_slot_folder(workspace_path, root=None) -> Path | None:
    try:
        workspace = _resolve_workspace(workspace_path, root)
        metafile = read_mod_metafile(workspace, root)
        package = str(metafile.get("package_folder") or "")
        if not package:
            return None
        mod_name = str(metafile.get("mod_name") or "Mod")
        rel = _kit_package_path(mod_name)[len("/Game/"):]
        return workspace / package / "Astro" / "Content" / rel
    except (OSError, ValueError):
        return None


def _remove_staged_slot_visual(workspace_path, slot_id, root=None) -> None:
    folder = _staged_slot_folder(workspace_path, root)
    if folder is None or not folder.is_dir():
        return
    stems = _slot_stems(slot_id)
    for path in sorted(folder.iterdir()):
        if (path.is_file() and path.stem in stems
                and not path.is_symlink()):
            try:
                path.unlink()
            except OSError:
                pass


def _slot_smooth_points(points, middle) -> list[tuple[float, float]]:
    """Grid points to a world-space polyline, rounded like the designer.

    Uses the same grid-to-world mapping as _slot_world so the pad mesh and
    the fit spot positions agree on where every slotlet is.
    """
    grid = [(float(point[0]), float(point[1])) for point in points]

    def world(point):
        return _slot_world(point, middle)

    if len(grid) <= 2:
        return [world(point) for point in grid]
    out = [world(grid[0])]
    previous = grid[0]
    for index in range(1, len(grid) - 1):
        current, following = grid[index], grid[index + 1]
        middle = ((current[0] + following[0]) / 2.0,
                  (current[1] + following[1]) / 2.0)
        for step in range(1, 6):
            t = step / 5.0
            out.append(world((
                (1 - t) ** 2 * previous[0] + 2 * (1 - t) * t * current[0]
                + t * t * middle[0],
                (1 - t) ** 2 * previous[1] + 2 * (1 - t) * t * current[1]
                + t * t * middle[1])))
        previous = middle
    out.append(world(grid[-1]))
    return out


SLOT_CELL = 8.5            # one design square in game units (8 squares = 68)


def slot_mesh_obj(slot: dict) -> str:
    """A small OBJ model of a drawn slot type.

    The drawing becomes a flat pad around everything drawn, with the drawn
    lines as raised bars and the slotlets as little socket rims.  The pad
    grows with the drawing, so a big slot gets a big pad.
    """
    shape = _clean_slot_shape(slot)
    points = [point for stroke in shape["strokes"] for point in stroke]
    points += shape["slotlets"]

    def span(values, fallback_low, fallback_high):
        if not values:
            return fallback_low, fallback_high
        return min(values) - 1, max(values) + 1

    low_x, high_x = span([int(point[0]) for point in points], 0, SLOT_GRID)
    low_y, high_y = span([int(point[1]) for point in points], 0, SLOT_GRID)
    middle = _slot_middle(shape)
    x0, y0 = _slot_world((low_x, low_y), middle)
    x1, y1 = _slot_world((high_x, high_y), middle)

    verts: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    faces: list[tuple[int, ...]] = []

    def vertex(x, y, z):
        verts.append((x, y, z))
        uvs.append((max(0.0, min(1.0, (x - x0) / (x1 - x0))),
                    max(0.0, min(1.0, (y - y0) / (y1 - y0)))))
        return len(verts)

    def face(points):
        images = [vertex(*point) for point in points]
        if len(images) >= 3:
            faces.append(tuple(images))

    def prism(corners, z0, z1):
        """A solid whose top is ``corners`` (counter-clockwise from above)."""
        if len(corners) < 3:
            return
        face([(x, y, z1) for x, y in corners])
        face([(x, y, z0) for x, y in reversed(corners)])
        for index, first in enumerate(corners):
            second = corners[(index + 1) % len(corners)]
            face([(first[0], first[1], z0), (second[0], second[1], z0),
                  (second[0], second[1], z1), (first[0], first[1], z1)])

    pad_top = SLOT_PAD_TOP
    prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], 0.0, pad_top)

    half_width = 1.2
    for stroke in shape["strokes"]:
        line = _slot_smooth_points(stroke, middle)
        for first, second in zip(line, line[1:]):
            dx, dy = second[0] - first[0], second[1] - first[1]
            length = math.hypot(dx, dy)
            if length < 1e-6:
                continue
            vx, vy = -dy / length * half_width, dx / length * half_width
            corners = [
                (first[0] - vx, first[1] - vy),
                (second[0] - vx, second[1] - vy),
                (second[0] + vx, second[1] + vy),
                (first[0] + vx, first[1] + vy),
            ]
            prism(corners, pad_top - 0.4, pad_top + 1.8)

    outer, inner, segments = 4.0, 2.2, 16
    for point in shape["slotlets"]:
        cx, cy = _slot_world(point, middle)
        z0, z1 = pad_top - 0.4, pad_top + 1.4
        for step in range(segments):
            a0 = 2.0 * math.pi * step / segments
            a1 = 2.0 * math.pi * (step + 1) / segments
            o0 = (cx + outer * math.cos(a0), cy + outer * math.sin(a0))
            o1 = (cx + outer * math.cos(a1), cy + outer * math.sin(a1))
            i0 = (cx + inner * math.cos(a0), cy + inner * math.sin(a0))
            i1 = (cx + inner * math.cos(a1), cy + inner * math.sin(a1))
            face([(i0[0], i0[1], z1), (o0[0], o0[1], z1),
                  (o1[0], o1[1], z1), (i1[0], i1[1], z1)])
            face([(o0[0], o0[1], z0), (o1[0], o1[1], z0),
                  (o1[0], o1[1], z1), (o0[0], o0[1], z1)])
            face([(i0[0], i0[1], z0), (i0[0], i0[1], z1),
                  (i1[0], i1[1], z1), (i1[0], i1[1], z0)])

    lines = ["# AOY custom slot mesh"]
    # Unreal mirrors .obj files, so mirror it first: the pad then sits right
    # under the places items snap to.
    lines += [f"v {x:.4f} {-y:.4f} {z:.4f}" for x, y, z in verts]
    lines += [f"vt {u:.5f} {v:.5f}" for u, v in uvs]
    lines += ["f " + " ".join(f"{index}/{index}" for index in polygon[::-1])
              for polygon in faces]
    return "\n".join(lines) + "\n"


class _FitGroup:
    """One place where an item of a size fits: a group of drawn slotlets."""

    __slots__ = ("tier", "points", "keys")

    def __init__(self, tier, points):
        self.tier = tier
        self.points = [tuple(point) for point in points]
        self.keys = frozenset(self.points)


class _FitNode:
    """A spot in the game's binary subslot tree.

    A node of tier ``cap`` splits into two children of tier ``cap - 1``;
    a tier-2 node's two leaves are the drawn slotlets.
    """

    __slots__ = ("cap", "slots", "subs", "group", "leaves", "point",
                 "comp")

    def __init__(self, cap):
        self.cap = cap
        self.slots = [None, None]
        self.subs = []
        self.group = None
        self.leaves = [None, None]
        self.point = None
        self.comp = None


def _slot_middle(shape) -> tuple[float, float]:
    """The middle of a drawing, which is where its slot is placed."""
    x0, y0, x1, y1 = slot_shape_bounds(shape) or (0, 0, SLOT_GRID, SLOT_GRID)
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def _slot_touch_scale(entry) -> tuple[float, float]:
    """How much wider than Unreal's 64 unit box a drawn slot's pad is."""
    x0, y0, x1, y1 = (slot_shape_bounds(entry or {})
                      or (-1, -1, SLOT_GRID + 1, SLOT_GRID + 1))
    return ((x1 - x0 + 2) * SLOT_CELL / 64, (y1 - y0 + 2) * SLOT_CELL / 64)


def _slot_world(point, middle) -> tuple[float, float]:
    """A design grid point in the slot blueprint's own space."""
    return ((float(point[0]) - middle[0]) * SLOT_CELL,
            (float(point[1]) - middle[1]) * SLOT_CELL)


def _empty_fit_node(cap) -> _FitNode:
    node = _FitNode(cap)
    if cap >= 3:
        node.subs = [_empty_fit_node(cap - 1), _empty_fit_node(cap - 1)]
    return node


def _fit_overlap_components(groups) -> list[list[_FitGroup]]:
    """Groups that share slotlets, and so have to stay in one subtree."""
    seen: set[int] = set()
    result = []
    for start in range(len(groups)):
        if start in seen:
            continue
        seen.add(start)
        stack = [start]
        component = []
        while stack:
            index = stack.pop()
            component.append(groups[index])
            for other in range(len(groups)):
                if other not in seen and (groups[index].keys
                                          & groups[other].keys):
                    seen.add(other)
                    stack.append(other)
        result.append(component)
    return result


def _component_splits(sizes, capacity):
    """Ways to deal the overlap groups into the two halves of a spot."""
    count = len(sizes)
    result = []
    for mask in range(1 << count):
        if not (mask & 1):
            continue
        left = [i for i in range(count) if mask & (1 << i)]
        right = [i for i in range(count) if not (mask & (1 << i))]
        if (sum(sizes[i] for i in left) > capacity
                or sum(sizes[i] for i in right) > capacity):
            continue
        result.append((left, right))
    result.sort(key=lambda sides: -sum(sizes[i] for i in sides[0]))
    return result


def _fit_split_points(node, points, below) -> bool:
    """Split a spot's slotlets over its two halves, keeping small spots whole."""
    ordered = sorted(points)
    half = 1 << (node.cap - 2)
    total = len(ordered)
    if total != half * 2:
        return False
    # Half a spot is always built around its first slotlet so each split is
    # only tried once.
    from itertools import combinations
    candidates = []
    for rest in combinations(range(1, total), half - 1):
        lobe = frozenset([ordered[0]] + [ordered[i] for i in rest])
        # A smaller spot can't have slotlets on both sides of the split.
        if any((other.keys & lobe) and not (other.keys <= lobe)
               for other in below):
            continue
        candidates.append(lobe)
    # Prefer halves that are exactly a smaller spot the person chose.
    chosen = [other.keys for other in below if other.tier == node.cap - 1]

    def rank(lobe):
        whole = sum(1 for other in below if other.keys <= lobe)
        return (0 if lobe in chosen else 1, -whole, sorted(lobe))

    candidates.sort(key=rank)
    for lobe in candidates:
        other_side = points - lobe
        left_groups = [other for other in below if other.keys <= lobe]
        right_groups = [other for other in below
                        if other.keys <= other_side]
        left_node, right_node = _FitNode(node.cap - 1), _FitNode(node.cap - 1)
        if (_fit_assign(left_node, left_groups, lobe)
                and _fit_assign(right_node, right_groups, other_side)):
            node.subs = [left_node, right_node]
            return True
    return False


def _fit_assign(node, groups, points=None) -> bool:
    cap = node.cap
    if points is None:
        points = frozenset().union(
            *(group.keys for group in groups)) if groups else frozenset()
    points = frozenset(points)
    if cap <= 1:
        return not points and not groups
    top = [group for group in groups if group.tier == cap]
    if len(top) > 1:
        return False
    if top:
        group = top[0]
        if group.keys != points:
            return False
        below = [other for other in groups if other is not group]
        node.group = group
        if cap == 2:
            if len(points) != 2:
                return False
            node.leaves = list(group.points)
            return True
        return _fit_split_points(node, points, below)
    if cap == 2:
        if len(points) > 2 or any(group.tier != 1 for group in groups):
            return False
        singles = [tuple(group.points[0]) for group in groups]
        if len(set(singles)) != len(singles):
            return False
        if any(point not in points for point in singles):
            return False
        rest = sorted(point for point in points
                      if point not in set(singles))
        leaves = [list(point) for point in singles + rest]
        node.leaves = leaves + [None] * (2 - len(leaves))
        return True
    if not points and not groups:
        node.subs = [_empty_fit_node(cap - 1), _empty_fit_node(cap - 1)]
        return True
    # Groups that share slotlets stay together; slotlets outside every group
    # ride along on their own so the whole spot still gets leaf positions.
    components = [(component,
                   frozenset().union(*(group.keys for group in component)))
                  for component in _fit_overlap_components(groups)]
    covered = frozenset().union(*(comp_points
                                  for _groups, comp_points in components)) \
        if components else frozenset()
    for point in sorted(points - covered):
        components.append(([], frozenset([point])))
    capacity = 1 << (cap - 2)
    sizes = [len(comp_points) for _groups, comp_points in components]
    if any(size > capacity for size in sizes):
        return False
    for left, right in _component_splits(sizes, capacity):
        left_groups = [group for i in left for group in components[i][0]]
        right_groups = [group for i in right for group in components[i][0]]
        left_points = frozenset().union(*(components[i][1] for i in left)) \
            if left else frozenset()
        right_points = frozenset().union(
            *(components[i][1] for i in right)) if right else frozenset()
        left_node, right_node = _FitNode(cap - 1), _FitNode(cap - 1)
        if (_fit_assign(left_node, left_groups, left_points)
                and _fit_assign(right_node, right_groups, right_points)):
            node.subs = [left_node, right_node]
            return True
    return False


def slot_fit_plan(entry: dict | None) -> dict | None:
    """How a custom slot type turns its fit spots into the game's slot tree.

    Returns None for slot types made before fits existed (they keep the
    plain "any item" game slot).  Otherwise returns the tree of subslots,
    the scene components it needs and which item tiers are welcome.
    """
    if not isinstance(entry, dict) or "fits" not in entry:
        return None
    shape = _clean_slot_shape(entry)
    middle = _slot_middle(shape)
    fits = shape["fits"]
    groups = [_FitGroup(tier, points)
              for tier in SLOT_FIT_TIERS
              for points in fits.get(f"t{tier}") or []]
    allowed = sorted({group.tier for group in groups})
    if not groups:
        return {"slot_tier": 2, "allowed": [],
                "tree": {"slots": [None, None], "subs": []},
                "components": []}
    # The slot's own top tier is left free for items bigger than anything it
    # fits, so every chosen spot gets its own placed component in the middle
    # of its slotlets instead of falling back to the slot's own origin.
    root = None
    tried = 0
    for tier in range(max(allowed) + 1, 10):
        candidate = _FitNode(tier)
        fresh = [_FitGroup(group.tier, group.points) for group in groups]
        if _fit_assign(candidate, fresh):
            root = candidate
            tried = tier
            break
    if root is None:
        return {"slot_tier": 2, "allowed": [],
                "tree": {"slots": [None, None], "subs": []},
                "components": []}

    components: list[dict] = []

    def build(node: _FitNode, is_root: bool) -> dict:
        if node.cap == 2:
            leaf_names = []
            for point in node.leaves:
                if point is None:
                    leaf_names.append(None)
                    continue
                name = f"Subslot{len(components) + 1}"
                x, y = _slot_world(point, middle)
                components.append({"name": name,
                                   "location": [x, y, SLOT_PAD_TOP]})
                leaf_names.append(name)
            real = [_slot_world(point, middle) for point in node.leaves
                    if point is not None]
            node.point = ((sum(p[0] for p in real) / len(real),
                           sum(p[1] for p in real) / len(real))
                          if real else None)
            node.slots = leaf_names
            node.subs = []
            if not is_root and node.point is not None:
                name = f"Subslot{len(components) + 1}"
                components.append({"name": name, "location": [
                    node.point[0], node.point[1], SLOT_PAD_TOP]})
                node.comp = name
            return {"slots": list(node.slots), "subs": []}
        children = [build(child, False) for child in node.subs]
        node.slots = [child.comp if child else None for child in node.subs]
        while len(node.slots) < 2:
            node.slots.append(None)
        real = [child.point for child in node.subs
                if child.point is not None]
        node.point = ((sum(p[0] for p in real) / len(real),
                       sum(p[1] for p in real) / len(real))
                      if real else None)
        if not is_root and node.point is not None:
            name = f"Subslot{len(components) + 1}"
            components.append({"name": name, "location": [
                node.point[0], node.point[1], SLOT_PAD_TOP]})
            node.comp = name
        return {"slots": list(node.slots), "subs": children}

    tree = build(root, True)
    return {"slot_tier": tried, "allowed": allowed, "tree": tree,
            "components": components}


def io_slot_class(io_type, slot_types=None) -> str:
    """The game slot blueprint for an IO's slot type."""
    key = str(io_type or "").strip().lower()
    entry = IO_SLOT_TYPES.get(key)
    if entry:
        return entry["slot_class"]
    for item in slot_types or ():
        if str(item.get("id") or "") == key:
            return str(item.get("slot_class") or "/Game/Slots/Any_Slot")
    return IO_SLOT_TYPES["cable_plug"]["slot_class"]


def _io_type_of(io_type) -> str:
    text = str(io_type or "").strip().lower()
    return text if text in IO_SLOT_TYPES else "cable_plug"


def _connector_slot_specs(
        mesh_hint: str,
        connectors, slot_types=None) -> list[tuple[tuple[float, float, float],
                                                   tuple[float, float, float],
                                                   str, str, int]]:
    """IO points/rotations converted into the imported mesh's local space.

    The preview reads an .obj file verbatim, but Unreal's OBJ importer mirrors
    it into the mesh (x, -y, z). FBX previews are already the kit's re-export of
    the imported mesh, and /Game/ meshes come straight from the cooked asset, so
    both already match the mesh's local space. Older saves store only a point;
    newer ones append pitch/yaw/roll, an IO ID, a slot type and, for a plug
    that isn't normal, how many metres its cable reaches.
    """
    is_obj = str(mesh_hint or "").strip().lower().endswith(".obj")
    result = []
    for item in connectors or []:
        try:
            x, y, z = float(item[0]), float(item[1]), float(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        rotation = (0.0, 0.0, 0.0)
        if len(item) >= 6:
            try:
                rotation = (float(item[3]), float(item[4]), float(item[5]))
            except (TypeError, ValueError):
                rotation = (0.0, 0.0, 0.0)
        io_id = str(item[6]) if len(item) > 6 and isinstance(item[6], str) else ""
        io_type = "cable_plug"
        if len(item) > 7 and isinstance(item[7], str):
            raw_type = item[7].strip().lower()
            custom = {str(entry.get("id") or "")
                      for entry in slot_types or ()}
            if raw_type in IO_SLOT_TYPES or raw_type in custom:
                io_type = raw_type
            elif raw_type not in ("", "take", "output"):
                io_type = "cable_plug"
        if is_obj:
            y = -y
            rotation = (rotation[0], -rotation[1], -rotation[2])
        cable = (cable_meters(item[8]) if len(item) > 8
                 and io_type == "cable_plug" else CABLE_NORMAL)
        result.append(((x, y, z), rotation, io_id, io_type, cable))
    return result


def create_custom_item(workspace_path, template_rel: str, class_name: str,
                       changes: dict, root: str | Path | None = None) -> dict:
    """Create a custom item as real ModdingKit blueprints and register it.

    ``template_rel`` is accepted for backwards compatibility but ignored: items
    are no longer cloned. A renamed clone of a BlueprintGeneratedClass does not
    survive loading in game, so a fresh ``PhysicalItem`` + ``ItemType`` blueprint
    pair is built in the Astroneer ModdingKit, cooked there, and staged here.
    """
    workspace = _resolve_workspace(workspace_path, root)
    name = _validate_new_item_class(class_name)
    plan = read_item_plan(workspace, root)
    if any(str(entry.get("id")) == name for entry in plan["items"]):
        raise ValueError(f"A custom item named {name} already exists.")

    spec = _kit_spec_from_changes(changes, name)
    spec["slot_types"] = _slot_types_for_workspace(workspace, root)
    surface_base = str(spec.get("surface_source") or "").strip()
    paint = changes.get("paint") or []
    if paint:
        baked = bake_item_paint(
            workspace, name, spec.get("mesh_source") or spec.get("mesh_object") or "",
            surface_base, spec.get("surface_low_color"),
            spec.get("surface_high_color"), spec.get("surface_split"), paint,
            root)
        if baked is not None:
            spec["surface_source"] = str(baked)
    built = build_kit_item(workspace, name, spec, root)
    logic = changes.get("logic")
    connectors = spec.get("connectors") or []
    badge = _badge_look(spec, built["bp_ref"])
    if logic or connectors or badge["chosen"]:
        apply_item_logic(workspace, name, logic or {}, root,
                         connectors=connectors, badge=badge)
    entry = {
        "id": name,
        "class_name": name,
        "asset_rel": built["it_rel"],
        "actor_rel": built["bp_rel"],
        "it_ref": built["it_ref"],
        "bp_ref": built["bp_ref"],
        "display_name": spec["display_name"],
        "description": spec["description"],
        "tooltip_subtitle": spec["tooltip_subtitle"],
        "size": spec["size"],
        "model_size": spec["model_size"],
        "movable": spec["movable"],
        "blocked_slots": spec["blocked_slots"],
        "allowed_slots": spec["allowed_slots"],
        "icon": spec.get("icon_source") or spec.get("icon_object") or "",
        "icon_source": spec.get("icon_source") or "",
        "surface_source": spec.get("surface_source") or "",
        "surface_base": surface_base,
        "mesh_source": spec.get("mesh_source") or "",
        "catalog_mesh": spec.get("mesh_object") or "",
        "model": spec.get("mesh_object") or "",
        "category": spec.get("category") or "",
        "square_icon_background": spec.get("square_icon_background"),
        "icon_color": spec["icon_color"],
        "icon_background": spec["icon_background"],
        "recipe": spec.get("recipe"),
        "logic": logic or None,
        "connectors": changes.get("connectors") or [],
        "picked_model": str(changes.get("picked_model") or ""),
        "paint": paint,
        "recipe_export": f"Default__{name}_IT_C",
    }
    plan["items"].append(entry)
    sync_custom_item_integrator(workspace, plan, root)
    write_item_plan(workspace, plan, root)
    return entry


def update_custom_item(workspace_path, item_id: str, changes: dict,
                       root: str | Path | None = None) -> dict:
    """Rebuild a custom item with new display settings."""
    workspace = _resolve_workspace(workspace_path, root)
    plan = read_item_plan(workspace, root)
    entry = next((item for item in plan["items"]
                  if str(item.get("id")) == item_id), None)
    if entry is None:
        raise ValueError(f"No custom item named {item_id}.")
    if entry.get("ready_made"):
        raise ValueError(
            f"{entry.get('display_name') or item_id} is a ready-made item. "
            "AOY can't build it again, so it stays as it is. Its recipe and "
            "printers can still be changed.")
    merged = {
        "name": changes.get("name", entry.get("display_name")),
        "description": changes.get("description", entry.get("description")),
        **{key: changes.get(key, entry.get(key))
           for key in ("tooltip_subtitle", "size", "movable", "icon_color",
                       "icon_background", "blocked_slots",
                       "allowed_slots")},
        "model_size": changes.get("model_size", model_size(entry)),
        "icon": changes.get("icon", entry.get("icon")),
        "icon_source": changes.get("icon_source", entry.get("icon_source")),
        "surface_source": changes.get("surface_source", entry.get("surface_source")),
        "mesh_source": changes.get("mesh_source", entry.get("mesh_source")),
        "catalog_mesh": changes.get("catalog_mesh", entry.get("catalog_mesh")),
        "model": changes.get("model", entry.get("model")),
        "category": changes.get("category", entry.get("category")),
        "square_icon_background": changes.get(
            "square_icon_background", entry.get("square_icon_background")),
        "category_sequence": changes.get("category_sequence", 0),
        "variation_sequence": changes.get("variation_sequence", 0),
        "recipe": changes.get("recipe") or entry.get("recipe"),
        "logic": changes.get("logic", entry.get("logic")),
        "connectors": changes.get("connectors", entry.get("connectors") or []),
        "picked_model": changes.get("picked_model",
                                    entry.get("picked_model") or ""),
        "paint": changes.get("paint", entry.get("paint") or []),
        "creative_packaged": changes.get("creative_packaged", False),
        "unlock_cost": changes.get("unlock_cost", entry.get("unlock_cost", 0)),
    }
    class_name = str(entry.get("class_name") or item_id)
    spec = _kit_spec_from_changes(merged, class_name)
    spec["printers"] = entry.get("printers")
    spec["slot_types"] = _slot_types_for_workspace(workspace, root)
    old_baked = _paint_baked_path(workspace, class_name)
    requested_surface = str(merged.get("surface_source") or "").strip()
    if _is_paint_baked_path(workspace, class_name, requested_surface):
        # The builder echoes back our baked texture; bake from the original.
        surface_base = str(entry.get("surface_base") or "")
    else:
        surface_base = requested_surface
    spec["surface_source"] = surface_base
    paint = merged.get("paint") or []
    baked = None
    if paint:
        baked = bake_item_paint(
            workspace, class_name,
            spec.get("mesh_source") or spec.get("mesh_object") or "",
            surface_base, spec.get("surface_low_color"),
            spec.get("surface_high_color"), spec.get("surface_split"), paint,
            root)
        if baked is not None:
            spec["surface_source"] = str(baked)
    if baked is None:
        try:
            if old_baked.is_file():
                old_baked.unlink()
        except OSError:
            pass
    built = build_kit_item(workspace, class_name, spec, root)
    badge = _badge_look(spec, built["bp_ref"])
    if merged.get("logic") or merged.get("connectors") or badge["chosen"]:
        apply_item_logic(workspace, class_name, merged.get("logic") or {}, root,
                         connectors=merged.get("connectors") or [],
                         badge=badge)
    package = (workspace / str(read_mod_metafile(workspace, root).get(
        "package_folder") or "")).resolve()
    old_folders = _custom_item_folders(package, entry)
    old_ref = str(entry.get("it_ref") or "")
    # The place it was moved to stays, unless this save picks another.
    if _picks_place(changes, entry.get("spot") or {}):
        entry.pop("spot", None)
    entry.update({
        "asset_rel": built["it_rel"],
        "actor_rel": built["bp_rel"],
        "it_ref": built["it_ref"],
        "bp_ref": built["bp_ref"],
        "display_name": spec["display_name"],
        "description": spec["description"],
        "tooltip_subtitle": spec["tooltip_subtitle"],
        "size": spec["size"],
        "model_size": spec["model_size"],
        "movable": spec["movable"],
        "blocked_slots": spec["blocked_slots"],
        "allowed_slots": spec["allowed_slots"],
        "icon": spec.get("icon_source") or spec.get("icon_object") or "",
        "icon_source": spec.get("icon_source") or "",
        "surface_source": spec.get("surface_source") or "",
        "surface_base": surface_base,
        "mesh_source": spec.get("mesh_source") or "",
        "catalog_mesh": spec.get("mesh_object") or "",
        "model": spec.get("mesh_object") or "",
        "category": spec.get("category") or "",
        "square_icon_background": spec.get("square_icon_background"),
        "icon_color": spec["icon_color"],
        "icon_background": spec["icon_background"],
        "recipe": spec.get("recipe"),
        "logic": merged.get("logic"),
        "connectors": merged.get("connectors") or [],
        "picked_model": str(merged.get("picked_model") or ""),
        "paint": paint,
    })
    if entry.get("spot"):
        _write_spot(workspace, entry, entry["spot"], root)
    stale_folders = old_folders - _custom_item_folders(package, entry)
    if stale_folders:
        move_item_trades(workspace, old_ref, built["it_ref"], root)
        _repoint_spots(workspace, plan, old_ref, built["it_ref"], {}, root)
        # The mod was renamed since the last build, so the item now lives at a
        # new path: re-register it there and drop the old copy.
        sync_custom_item_integrator(workspace, plan, root)
    write_item_plan(workspace, plan, root)
    _remove_custom_item_files(package, stale_folders, class_name)
    return entry


def _picks_place(changes: dict, spot: dict) -> bool:
    """Whether a save asks for another place than the item was moved to."""
    return any(key in changes and (changes[key] or empty) != (
        spot.get(key) or empty) for key, empty in (
            ("category", ""), ("category_sequence", 0),
            ("variation_sequence", 0)))


def _catalog_place(workspace: Path, entry: dict, root=None) -> dict:
    """Where an item sits in the catalog, which only its own file knows."""
    if entry.get("spot"):
        return {}                       # Rebuilding puts it back there.
    staged = mod_game_asset(workspace, str(entry.get("asset_rel") or ""), root)
    if not staged.is_file():
        return {}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "items.json"
        listing.write_text(json.dumps([str(staged)]), encoding="utf-8")
        content = get_extracted_game_path(root) / "Astro" / "Content"
        found = _aoytrade_json("item-scan", content, listing, timeout=300)
    item = next(iter(found.get("items") or []), {})
    return {key: int(item.get(key) or 0)
            for key in ("category_sequence", "variation_sequence")}


def _saved_recipe(workspace: Path, entry: dict, root=None) -> list[dict]:
    """An item's recipe from its own file, where the printer editor saves it."""
    staged = mod_game_asset(workspace, str(entry.get("asset_rel") or ""), root)
    if not staged.is_file():
        return []
    return [{"item_path": part["item_path"], "count": part.get("count", 1)}
            for part in read_asset_recipe(staged, "*") if part.get("item_path")]


def _resave_game_recipes(workspace: Path, root=None) -> list[str]:
    """Save the mod's recipes for the game's own items again."""
    failed = []
    for rel in read_workspace_editors(workspace, root).get("printers") or []:
        staged = mod_game_asset(workspace, rel, root)
        if not staged.is_file():
            continue
        try:
            recipe = read_asset_recipe(staged, "*")
        except (ValueError, OSError):
            continue                    # A printer, or an item without one.
        if recipe:
            try:
                set_recipe_ingredients(staged, "*", recipe)
            except (ValueError, OSError) as error:
                failed.append(f"Recipe of {staged.stem}: {error}")
    return failed


MISSION_ASSET = "Astro/Content/Missions/AOYCustomMissions.uasset"


def rebuild_missions(workspace_path, root: str | Path | None = None) -> None:
    """Make the mod's mission file from its saved missions."""
    missions = read_mission_plan(workspace_path, root)["missions"]
    template = (get_extracted_game_path(root) / "Astro" / "Content"
                / "Missions" / "MissionTrailhead02-Gateways.uasset")
    output = mod_game_asset(workspace_path, MISSION_ASSET, root)
    output.parent.mkdir(parents=True, exist_ok=True)
    build_mission_asset(template, missions, output)
    set_mission_trailheads(workspace_path,
                           ["/Game/Missions/AOYCustomMissions"], root)
    mark_workspace_editor(workspace_path, "missions", [MISSION_ASSET], root)


def mod_asset_files(workspace_path, root: str | Path | None = None) -> list[Path]:
    """Every game asset in a mod."""
    workspace = _resolve_workspace(workspace_path, root)
    package = workspace / str(
        read_mod_metafile(workspace, root).get("package_folder") or "")
    return sorted((package / "Astro" / "Content").rglob("*.uasset"))


def _items_in_build_order(items: list[dict]) -> list[dict]:
    """The items, with any item that another one uses before it."""
    words = {id(item): json.dumps(item) for item in items}
    ordered, seen = [], set()

    def uses(item: dict, other: dict) -> bool:
        return other is not item and any(
            re.search(re.escape(str(other[key])) + r"(?![A-Za-z0-9_])",
                      words[id(item)])
            for key in ("it_ref", "bp_ref") if other.get(key))

    def add(item: dict) -> None:
        if id(item) in seen:
            return
        seen.add(id(item))
        for other in items:
            if uses(item, other):
                add(other)
        ordered.append(item)

    for item in items:
        add(item)
    return ordered


def rebuild_all_assets(workspace_path, say=lambda _text: None,
                       root: str | Path | None = None) -> list[str]:
    """Make every asset in a mod again; returns what failed.

    Whatever something uses comes before it: the game's slots that were
    changed, items (each is built together with the slots on it), recipes, missions, then every file once more, and
    last the lists that tell the game about all of it.
    """
    workspace = _resolve_workspace(workspace_path, root)
    items = [item for item in _items_in_build_order(
        read_item_plan(workspace, root)["items"])
        if not item.get("ready_made")]
    failed, recipes = [], {}
    try:
        rebuild_game_slots(workspace, root)
    except (ValueError, OSError) as error:
        failed.append(f"Game slots: {error}")
    from tools.aoyui import gamerules
    if gamerules.read_rule_state(workspace):
        try:
            apply_mission_gamerules(
                workspace, *gamerules.mission_switches(workspace), root)
        except (ValueError, OSError) as error:
            failed.append(f"Mission gamerules: {error}")
    for number, entry in enumerate(items, 1):
        name = str(entry.get("display_name") or entry.get("id"))
        say(f"Rebuilding {name} ({number} of {len(items)}).\n"
            "Each item takes about a minute.")
        try:
            recipe = _saved_recipe(workspace, entry, root)
            update_custom_item(workspace, str(entry.get("id")),
                               {**_catalog_place(workspace, entry, root),
                                **({"recipe": recipe} if recipe else {})}, root)
            recipes[entry.get("id")] = recipe
        except Exception as error:      # Unreal can fail in many ways.
            failed.append(f"{name}: {error}")
    say("Saving your recipes again.")
    plan = read_item_plan(workspace, root)
    for entry in plan["items"]:
        recipe = recipes.get(entry.get("id"))
        if recipe:
            try:
                set_recipe_ingredients(
                    mod_game_asset(workspace, entry["asset_rel"], root), "*",
                    recipe)
            except (ValueError, OSError) as error:
                failed.append(f"Recipe of {entry.get('display_name')}: {error}")
    failed += _resave_game_recipes(workspace, root)
    try:
        if read_mission_plan(workspace, root)["missions"]:
            say("Rebuilding your missions.")
            rebuild_missions(workspace, root)
    except (ValueError, OSError) as error:
        failed.append(f"Missions: {error}")
    files = mod_asset_files(workspace, root)
    if files:
        say(f"Saving everything again ({len(files)} files).")
        content = mod_game_asset(workspace, "Astro/Content/x.uasset",
                                 root).parent
        try:
            result = _aoytrade_json("resave-assets", content, timeout=1800)
            failed += [f"{Path(entry['file']).stem}: {entry['error']}"
                       for entry in result["failed"]]
        except (ValueError, OSError) as error:
            failed.append(f"Saving everything again: {error}")
    sync_custom_item_integrator(workspace, plan, root)      # Its printers.
    return failed


# Everything the kit build names after an item. Matching these exactly keeps
# "Lamp" from claiming the files of "LampBig" or "Lamp_Big".
CUSTOM_ITEM_FILE_SUFFIXES = (
    "_BP", "_IT", "Mesh", "Body", "Icon", "Badge", "Surface", "SurfaceMat")


def _custom_item_folders(package: Path, entry: dict) -> set[Path]:
    """Package folders an item was staged in, from its recorded paths.

    Cooked assets keep the path they were built with, so after a mod rename
    these differ from the folder the current mod name would give.
    """
    folders = set()
    for key in ("asset_rel", "actor_rel"):
        rel = str(entry.get(key) or "").replace("\\", "/")
        if not rel:
            continue
        folder = (package / rel).resolve().parent
        if package in folder.parents:
            folders.add(folder)
    return folders


def _remove_custom_item_files(package: Path, folders: set[Path],
                              class_name: str) -> list[str]:
    """Delete one item's staged files and any folder left empty."""
    stems = {class_name + suffix for suffix in CUSTOM_ITEM_FILE_SUFFIXES}
    removed: list[str] = []
    for folder in sorted(folders):
        if not folder.is_dir():
            continue
        for file in sorted(folder.iterdir()):
            if (file.stem in stems and file.is_file()
                    and not file.is_symlink()):
                removed.append(file.relative_to(package).as_posix())
                file.unlink()
        try:
            folder.rmdir()
        except OSError:
            pass
    return removed


def delete_custom_item(workspace_path, item_id: str,
                       root: str | Path | None = None) -> list[str]:
    """Delete a custom item, its files and its registry entries."""
    workspace = _resolve_workspace(workspace_path, root)
    plan = read_item_plan(workspace, root)
    entry = next((item for item in plan["items"]
                  if str(item.get("id")) == item_id), None)
    if entry is None:
        raise ValueError(f"No custom item named {item_id}.")
    move_item_trades(workspace, str(entry.get("it_ref") or ""), root=root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    removed: list[str] = []
    if package_name:
        package = (workspace / package_name).resolve()
        class_name = str(entry.get("class_name") or item_id)
        folders = _custom_item_folders(package, entry)
        folders.add(package / "Astro" / "Content" / "Mods" / "AOY"
                    / _kit_module_name(str(metafile.get("mod_name") or "")))
        removed = _remove_custom_item_files(package, folders, class_name)
    plan["items"] = [item for item in plan["items"]
                     if str(item.get("id")) != item_id]
    _repoint_spots(workspace, plan, str(entry.get("it_ref") or ""), "", {
        "category": (entry.get("spot") or {}).get("category")
        or entry.get("category") or None}, root)
    try:
        sync_custom_item_integrator(workspace, plan, root)
    except (ValueError, OSError):
        pass
    write_item_plan(workspace, plan, root)
    return removed


def build_mission_asset(template_path: str | Path, missions: list[dict],
                        output_path: str | Path) -> dict:
    """Build a mission asset from a template and a mission plan list."""
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(missions, fh)
        missions_file = Path(fh.name)
    try:
        return _aoytrade_json("mission-build",
                              Path(template_path).expanduser().resolve(),
                              missions_file,
                              Path(output_path).expanduser().resolve())
    finally:
        missions_file.unlink(missing_ok=True)


def set_mission_trailheads(workspace_path: str | Path, refs, root=None) -> list[str]:
    """Store the mod's mission trailheads for the external mod integrator."""
    path = _mod_metadata_path(workspace_path, root)
    data = _load_package_metadata(path)
    if not data:
        metafile = read_mod_metafile(workspace_path, root)
        data = {
            "schema_version": 2,
            "name": metafile.get("mod_name"),
            "mod_id": metafile.get("mod_name"),
            "version": metafile.get("version"),
            "sync": "serverclient",
        }
    integrator = data.get("integrator")
    if not isinstance(integrator, dict):
        integrator = {}
    cleaned = sorted({str(ref) for ref in refs
                      if isinstance(ref, str) and ref.startswith("/Game/")})
    if cleaned:
        integrator["mission_trailheads"] = cleaned
    else:
        integrator.pop("mission_trailheads", None)
    if integrator:
        data["integrator"] = integrator
    else:
        data.pop("integrator", None)
    _write_json(path, data)
    return cleaned


def list_tappable_plants(root: str | Path | None = None) -> list[dict]:
    """Return the game's tappable seed and POI plants with their settings."""
    content = (get_extracted_game_path(root) / "Astro" / "Content").resolve()
    data = _aoytrade_json("plants", content)
    plants = data.get("plants", [])
    if not isinstance(plants, list):
        return []
    entries = []
    for plant in plants:
        for drop in plant.get("drops") or []:
            for item in drop.get("items") or []:
                if item.get("item_path"):
                    entries.append({"path": item["item_path"]})
    try:
        names = item_display_names(entries, root)
    except (OSError, ValueError):
        names = {}
    for plant in plants:
        plant["display_name"] = tappable_display_name(plant.get("name") or "")
        for drop in plant.get("drops") or []:
            for item in drop.get("items") or []:
                package = str(item.get("item_path") or "")
                item["display_name"] = (names.get(package)
                                        or tappable_item_display_name(
                                            item.get("item_name") or ""))
    return plants


def list_generators(root: str | Path | None = None) -> list[dict]:
    """Return the game's fuel generators with power output and fuel items."""
    content = (get_extracted_game_path(root) / "Astro" / "Content").resolve()
    data = _aoytrade_json("generators", content)
    generators = data.get("generators", [])
    if not isinstance(generators, list):
        return []
    for generator in generators:
        name = str(generator.get("name") or "")
        generator["display_name"] = (ASSET_NAME_OVERRIDES.get(name)
                                     or pretty_item_name(name))
        for item in generator.get("fuel_items") or []:
            item["display_name"] = (pretty_item_name(item.get("item_name") or "")
                                    or item.get("item_name") or "")
    return generators


def set_generator_fuel(fuel_path: str | Path, item_paths: list[str]) -> dict:
    """Replace one generator's fuel item list."""
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump({"fuel_items": [str(path) for path in item_paths]}, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("generator-set",
                              Path(fuel_path).expanduser().resolve(),
                              payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def set_generator_power(component_path: str | Path, power: float) -> dict:
    """Set one generator's power output."""
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump({"power_output": float(power)}, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("generator-power",
                              Path(component_path).expanduser().resolve(),
                              payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def _set_named_numbers(asset_path: str | Path, fields: dict) -> dict:
    """Write float/int properties by name in one AOYTrade process."""
    import tempfile
    clean = {str(name): float(value) for name, value in (fields or {}).items()
             if value is not None}
    if not clean:
        raise ValueError("No values to write.")
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(clean, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("numbers-set",
                              Path(asset_path).expanduser().resolve(),
                              payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def list_power_devices(root: str | Path | None = None) -> list[dict]:
    """Return solar, wind, RTG and battery devices with their power values."""
    content = (get_extracted_game_path(root) / "Astro" / "Content").resolve()
    data = _aoytrade_json("power-scan", content, timeout=600)
    devices = data.get("devices", [])
    if not isinstance(devices, list):
        return []
    result = []
    for device in devices:
        if not isinstance(device, dict):
            continue
        name = str(device.get("name") or "")
        device["display_name"] = (ASSET_NAME_OVERRIDES.get(name)
                                  or pretty_item_name(name))
        result.append(device)
    return result


def set_power_device(asset_path: str | Path, fields: dict) -> dict:
    """Set numeric power properties on one solar/wind/RTG/battery asset."""
    return _set_named_numbers(asset_path, fields)


def list_research_items(root: str | Path | None = None) -> list[dict]:
    """Return researchable items with their byte value and research time."""
    content = (get_extracted_game_path(root) / "Astro" / "Content").resolve()
    data = _aoytrade_json("research-scan", content, timeout=900)
    items = [item for item in data.get("items", []) if isinstance(item, dict)]
    if not items:
        return []
    entries = []
    for item in items:
        rel = str(item.get("rel") or "")
        if rel.startswith("Astro/Content/") and rel.endswith(".uasset"):
            package = "/Game/" + rel[len("Astro/Content/"):-len(".uasset")]
        else:
            package = ""
        entries.append({"path": package})
    try:
        names = item_display_names(entries, root)
    except (OSError, ValueError):
        names = {}
    for item, entry in zip(items, entries):
        item["display_name"] = (names.get(entry["path"])
                                or pretty_item_name(item.get("name") or ""))
    items.sort(key=lambda entry: entry["display_name"].casefold())
    return items


def set_research_item(asset_path: str | Path, points: float | None = None,
                      seconds: float | None = None) -> dict:
    """Set an item's research byte value and/or research time."""
    fields = {}
    if points is not None:
        fields["TotalPointsPerInstance"] = points
    if seconds is not None:
        fields["TotalResearchSecondsPerInstance"] = seconds
    if not fields:
        raise ValueError("Nothing to change.")
    return _set_named_numbers(asset_path, fields)


STATION_OUTPUT_LISTS = {
    "Smelting Furnace": "Astro/Content/Components_Large/SmelterOutputItemList.uasset",
    "Chemistry Lab": "Astro/Content/Components_Large/CombinerOutputItemList.uasset",
}
SOIL_CONVERSION_TABLE = "Astro/Content/Globals/SoilConversionTable.uasset"
# Each planet's air is its own blueprint. Density in the file is PPU / 100;
# 0 means the Atmospheric Condenser makes none of that gas there.
CONDENSER_PLANETS = (
    ("Sylva", "Astro/Content/Planets/PlanetAssets/T2_Planet_Terran.uasset"),
    ("Desolo",
     "Astro/Content/Planets/PlanetAssets/T2_Planet_TerranMoon.uasset"),
    ("Calidor", "Astro/Content/Planets/PlanetAssets/T2_Planet_Arid.uasset"),
    ("Vesania",
     "Astro/Content/Planets/PlanetAssets/T2_Planet_Exotic.uasset"),
    ("Novus",
     "Astro/Content/Planets/PlanetAssets/T2_Planet_ExoticMoon.uasset"),
    ("Glacio",
     "Astro/Content/Planets/PlanetAssets/T2_Planet_Tundra.uasset"),
    ("Atrox",
     "Astro/Content/Planets/PlanetAssets/T2_Planet_Radiated.uasset"),
    ("Aeoluz",
     "Astro/Content/U32_Expansion/Planets/GlitchPlanet/"
     "T2_Planet_U32_Expansion.uasset"),
)
CONDENSER_PLANET_ASSETS = dict(CONDENSER_PLANETS)
CONDENSER_PPU_MAX = 1000
# These aren't planets, so the game has no gas list for them. AOY keeps their
# amounts in the condenser itself: (name, name in the file, the game's number
# for that kind of place).
CONDENSER_ASSET = "Astro/Content/Components_Large/AtmosphericCondenser.uasset"
CONDENSER_SCREEN_ASSET = (
    "Astro/Content/ControlPanels/GenericSelector/"
    "AtmosphericCondenserControlPanelPrimary.uasset")
CONDENSER_PLACES = (
    ("Orbital Platform", "OrbitalPlatform", 4),
    ("Sun Room", "SunRoom", 3),
    ("Unidentified Satellite", "Satellite", 2),
)
CONDENSER_PLACE_NAMES = tuple(place[0] for place in CONDENSER_PLACES)
CONDENSER_GASES = ("Hydrogen", "Argon", "Methane", "Nitrogen", "Sulfur",
                   "Helium")
CONDENSER_PLANET_RELS = frozenset(
    (*CONDENSER_PLANET_ASSETS.values(), CONDENSER_ASSET,
     CONDENSER_SCREEN_ASSET))


def condenser_files(name: str) -> tuple[str, ...]:
    """The game files a planet's or place's gas amounts are kept in."""
    if name in CONDENSER_PLACE_NAMES:
        return CONDENSER_ASSET, CONDENSER_SCREEN_ASSET
    return (CONDENSER_PLANET_ASSETS[name],)


def _staged_or_game(workspace_path, rel: str,
                    root: str | Path | None = None) -> Path:
    """Prefer a mod's staged copy of an asset, otherwise use the game's."""
    if workspace_path is not None:
        try:
            staged = mod_game_asset(workspace_path, rel, root)
        except (ValueError, OSError, FileNotFoundError):
            staged = None
        if staged is not None and staged.is_file():
            return staged
    return (get_extracted_game_path(root) / rel).resolve()


def _resolve_item_names(items: list[dict],
                        root: str | Path | None = None) -> list[dict]:
    entries = [{"path": str(item.get("item_path") or "")} for item in items]
    try:
        names = item_display_names(entries, root)
    except (OSError, ValueError):
        names = {}
    for item, entry in zip(items, entries):
        item["display_name"] = (names.get(entry["path"])
                                or pretty_item_name(item.get("item_name") or ""))
    return items


CANISTER_TARGETS = (
    ("Medium Resource Canister",
     "Astro/Content/Items/Canisters/MediumResourceCanister_BP.uasset"),
    ("Large Resource Canister",
     "Astro/Content/Items/Canisters/LargeResourceCanister_BP.uasset"),
    ("Extra Large Resource Canister",
     "Astro/Content/Items/Canisters/ExtraLargeResourceCanister_BP.uasset"),
    ("Medium Gas Canister",
     "Astro/Content/Items/Canisters/MediumGasCanister_BP.uasset"),
    ("Large Gas Canister",
     "Astro/Content/Items/Canisters/LargeGasCanister_BP.uasset"),
    ("Medium Fluid & Soil Canister",
     "Astro/Content/Items/ResourceCanister_Reusable_T2.uasset"),
    ("Large Fluid & Soil Canister",
     "Astro/Content/Items/ResourceCanister_Reusable_T3.uasset"),
)


def _first_number_prop(asset_path: str | Path, name: str) -> float | None:
    for row in _aoytrade_json("dump", Path(asset_path)).get("rows", []):
        prop = row.get("prop") or {}
        if prop.get("name") != name:
            continue
        try:
            return float(prop.get("value"))
        except (TypeError, ValueError):
            continue
    return None


def list_canister_capacities(workspace_path=None,
                             root: str | Path | None = None) -> list[dict]:
    """Return the storage capacity of each resource, gas and soil canister."""
    def capacity_of(target):
        source = _staged_or_game(workspace_path, target[1], root)
        return (_first_number_prop(source, "Capacity")
                if source.is_file() else None)

    canisters = []
    for (name, rel), capacity in zip(
            CANISTER_TARGETS, _all_at_once(capacity_of, CANISTER_TARGETS)):
        if capacity is None:
            continue
        canisters.append({
            "name": name,
            "display_name": name,
            "asset_rel": rel,
            "capacity": capacity,
        })
    return canisters


def set_canister_capacities(workspace_path, values: dict,
                            root: str | Path | None = None) -> list[str]:
    """Stage canisters and write their ``Capacity`` property.

    ``values`` maps game-relative asset paths to the new capacity.
    """
    owned = []
    for rel, capacity in values.items():
        stage_game_asset(workspace_path, rel, root)
        staged = mod_game_asset(workspace_path, rel, root)
        _set_named_numbers(staged, {"Capacity": float(capacity)})
        owned.append(rel)
    return owned


def _item_path_for_asset_rel(rel: str) -> str:
    prefix = "Astro/Content/"
    if rel.startswith(prefix) and rel.endswith(".uasset"):
        return "/Game/" + rel[len(prefix):-len(".uasset")]
    return ""


def normalize_item_path(item_path: str | Path | None) -> str:
    """Return the package path used to identify an item type.

    Import maps can describe the same item as ``/Game/.../Copper`` or
    ``/Game/.../Copper/Copper``. Both mean the package that owns Copper.
    """
    text = str(item_path or "").strip().replace("\\", "/").rstrip("/")
    parts = text.split("/")
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        return "/".join(parts[:-1])
    return text


def item_asset_rel(item_path: str | Path | None) -> str:
    """Convert an item package/object path to its game-relative asset path."""
    path = normalize_item_path(item_path)
    prefix = "/Game/"
    if path.startswith(prefix):
        return "Astro/Content/" + path[len(prefix):] + ".uasset"
    return ""





def read_item_recipe(workspace_path, item_path: str | Path,
                     root: str | Path | None = None) -> list[dict]:
    """Read an item type's ConstructionRecipe ingredients."""
    rel = item_asset_rel(item_path)
    if not rel:
        raise ValueError(f"Not an item type path: {item_path}")
    source = _staged_or_game(workspace_path, rel, root)
    if not source.is_file():
        raise FileNotFoundError(f"Item type asset not found: {rel}")
    return read_asset_recipe(source, "*")


def read_recipes_batch(entries: list[dict],
                       timeout: int = 900) -> dict[str, list[dict]]:
    """Read many item recipes in one AOYTrade process.

    Each entry carries ``key``, an absolute ``file`` and an ``export`` name
    (``"*"`` finds the Class Default Object). Missing or unreadable entries
    are simply absent from the returned mapping, so callers can fall back.
    """
    payload = []
    for entry in entries:
        file = str(entry.get("file") or "")
        if not file:
            continue
        payload.append({"key": str(entry.get("key") or ""),
                        "file": file,
                        "export": str(entry.get("export") or "*")})
    if not payload:
        return {}
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(payload, fh)
        payload_file = Path(fh.name)
    try:
        data = _aoytrade_json("recipe-batch", payload_file, timeout=timeout)
    finally:
        payload_file.unlink(missing_ok=True)
    result: dict[str, list[dict]] = {}
    for row in data.get("results", []):
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "")
        if key and isinstance(row.get("ingredients"), list):
            result[key] = row["ingredients"]
    return result


# The catalog's pages in the order the game shows them.
CATALOG_PAGE_ORDER = ("Backpack", "SmFab", "MedFab", "LgFab", "Exploration",
                      "Organics", "Discovery")


def _package_of(object_path) -> str:
    """'/Game/X/X' and '/Game/X' both name the package '/Game/X'."""
    text = str(object_path or "")
    package, _slash, name = text.rpartition("/")
    return package if package.endswith("/" + name) else text


def _listed_items(root: str | Path | None = None) -> set[str]:
    """Packages of the items the game's catalog can show."""
    content = get_extracted_game_path(root) / "Astro" / "Content"
    found = set()
    for rel in ("Items/ItemTypes/MasterItemList",
                "Items/ItemTypes/BaseGameInitialKnownItemList",
                "U32_Expansion/Items/GW_InitialKnownItemList"):
        source = content / f"{rel}.uasset"
        if source.is_file():
            data = _aoytrade_json("station-outputs", source)
            found.update(str(item.get("item_path") or "")
                         for item in data.get("items", []))
    return found


def read_catalog(workspace_path, root: str | Path | None = None) -> list[dict]:
    """The research catalog as this mod has it: pages, rows and items.

    A page has ``places`` (its rows) and each of those has ``items``. Move the
    dictionaries around and hand the pages to ``save_catalog``.
    """
    data = item_editor_data(workspace_path, root)
    listed = _listed_items(root)
    plan = {entry.get("it_ref"): entry for entry
            in read_item_plan(workspace_path, root)["items"]}
    pages = {}
    for page in data["categories"]:
        name = str(page["path"]).rsplit("ItemCategory_", 1)[-1]
        if name != "All":
            pages[page["path"]] = {"path": page["path"], "places": [],
                                   "label": page.get("label") or name}

    entries = {}
    for item in data["items"]:
        if not item.get("has_catalog"):
            continue
        package = item["item_path"]
        spot = {"base": _package_of(item.get("base_item")),
                "category": item.get("category") or "",
                "category_sequence": item.get("category_sequence") or 0,
                "variation_sequence": item.get("variation_sequence") or 0,
                "cost": (None if item.get("creative_only")
                         else item.get("unlock_cost"))}
        entries[package] = {
            "name": item["display_name"], "package": package,
            "asset_rel": item["asset_rel"], "icon": item.get("icon_path") or "",
            "custom": bool(item.get("custom")), "cost": spot["cost"],
            # The starter shelters sit on a page the game never shows.
            "shown": bool(item.get("custom")) or package in listed
            and "Shelter_T4_Starter_IT" not in package,
            "side": item.get("variant_side") or "right", "was": spot}
        moved = plan.get(package, {}).get("spot") or {}
        if moved.get("base_item") and not moved.get("side"):
            # Moved before AOY knew about sides: right is what was meant.
            entries[package]["side"] = "right"
            spot["new"] = True
        spot["side"] = item.get("variant_side") or "right"
    places = {}
    for package, entry in entries.items():
        was = entry["was"]
        if entry["custom"] and was["base"] not in entries \
                and not was["category"]:
            # An older build has no page at all; saving gives it one.
            was.update(catalog_spot({
                key: plan.get(package, {}).get(key)
                for key in ("size", "printers")}),
                       base="", new=True)
        if was["base"] in entries or not was["category"]:
            continue
        page = pages.setdefault(was["category"], {
            "path": was["category"], "places": [], "label": pretty_item_name(
                was["category"].rsplit("_", 1)[-1])})
        places[package] = {"items": [entry], "page": page["path"],
                           "base": package,
                           "sequence": was["category_sequence"]}
        page["places"].append(places[package])
    for package, entry in entries.items():
        home = entry["was"]["base"]
        for _ in range(8):              # A base may itself have a base.
            if home in places or home not in entries:
                break
            home = entries[home]["was"]["base"]
        if package not in places and home in places:
            places[home]["items"].append(entry)

    for page in pages.values():
        for place in page["places"]:
            # The game puts the row's first item in the middle and counts
            # away from it on both sides.
            place["items"].sort(key=lambda item: (
                (0, 0) if item["package"] == place["base"] else
                (-1, -item["was"]["variation_sequence"])
                if item["side"] == "left" else
                (1, item["was"]["variation_sequence"]),
                item["name"].casefold()))
            for item in place["items"]:
                item["home"] = place["base"]
        page["places"].sort(key=lambda place: (
            place["sequence"], place["items"][0]["name"].casefold()))

    def order(page):
        name = page["path"].rsplit("_", 1)[-1]
        return (CATALOG_PAGE_ORDER.index(name) if name in CATALOG_PAGE_ORDER
                else len(CATALOG_PAGE_ORDER))
    return sorted(pages.values(), key=order)


def _in_order(numbers: list, least: int = 0) -> list[int]:
    """Give a list its own numbers back in rising order, None at the end.

    Reusing the numbers means only what really moved has to be written.
    """
    after = max([n + 1 for n in numbers if n is not None] + [least])
    wanted = []
    for number in numbers:
        if number is None:
            number, after = after, after + 1
        wanted.append(int(number))
    if wanted == sorted(wanted):
        return wanted
    wanted.sort()
    for index in range(1, len(wanted)):
        wanted[index] = max(wanted[index], wanted[index - 1] + 1)
    return wanted


def save_catalog(workspace_path, pages: list[dict],
                 root: str | Path | None = None) -> list[str]:
    """Write a rearranged catalog; returns the game assets it changed."""
    def object_path(package: str) -> str:
        return f"{package}/{package.rsplit('/', 1)[-1]}"

    writes, costs = [], []
    for page in pages:
        places = [place for place in page["places"] if place["items"]]
        numbers = _in_order([
            place.get("sequence") if place.get("page") == page["path"]
            else None for place in places])
        for place, number in zip(places, numbers):
            items = place["items"]
            games = [item for item in items if not item["custom"]]
            # Every other item in a row points at one of them. Yours may only
            # be that one among your own, or deleting it strands the others.
            leader = next((item for item in games or items
                           if item["package"] == place.get("base")),
                          (games or items)[0])
            at = next(n for n, item in enumerate(items) if item is leader)
            if any(not item["custom"] and (item["side"], item["home"]) != (
                    "left", place.get("base")) for item in items[:at]):
                # Something of the game's was put in front: it leads now, so
                # the catalog and the printers agree on the order.
                leader = games[0]
                at = next(n for n, item in enumerate(items) if item is leader)

            def away(side: str, some: list) -> list[int]:
                """How far from the first item each one on a side is."""
                return _in_order([
                    item["was"]["variation_sequence"]
                    if (item["home"], item["side"]) == (place.get("base"), side)
                    and item["package"] != item["home"] else None
                    for item in some], 1)
            leads_already = leader["package"] == place.get("base")
            order = (away("left", items[:at][::-1])[::-1]
                     + [leader["was"]["variation_sequence"]
                        if leads_already else 0]
                     + away("right", items[at + 1:]))
            for spot, (item, variation) in enumerate(zip(items, order)):
                leads = item is leader
                was = item["was"]
                side = "left" if spot < at else "right"
                base = "" if leads else leader["package"]
                whole = {"base_item": object_path(base) if base else None,
                         "category": page["path"] if leads else None,
                         "category_sequence": number,
                         "variation_sequence": variation}
                if not leads:
                    whole["side"] = side
                change = {}
                if leads and number != was["category_sequence"]:
                    change["category_sequence"] = number
                if variation != was["variation_sequence"]:
                    change["variation_sequence"] = variation
                if base != was["base"] or was.get("new") \
                        or not leads and side != was["side"] \
                        or leads and was["category"] != page["path"] \
                        or change and item["custom"]:
                    change = whole      # Your items keep all of it in the plan.
                if change:
                    writes.append((item, change))
                if item["cost"] is not None and item["cost"] != was["cost"]:
                    costs.append(item)

    touched: list[str] = []
    spots = {}
    for item, _change in writes + [(item, None) for item in costs]:
        if item["custom"] or item["asset_rel"] in touched:
            continue
        stage_game_asset(workspace_path, item["asset_rel"], root)
        touched.append(item["asset_rel"])
    for item, change in writes:
        _write_item_settings(
            mod_game_asset(workspace_path, item["asset_rel"], root), change)
        if item["custom"]:
            spots[item["package"]] = change
    apply_catalog_int_ops([
        {"file": str(mod_game_asset(workspace_path, item["asset_rel"], root)),
         "export": "*", "prop": "UnlockCost", "value": int(item["cost"])}
        for item in costs])
    prices = {item["package"]: int(item["cost"])
              for item in costs if item["custom"]}
    if spots or prices:
        # Kept in the plan so building an item again puts it back there.
        plan = read_item_plan(workspace_path, root)
        for entry in plan["items"]:
            if entry.get("it_ref") in spots:
                entry["spot"] = spots[entry["it_ref"]]
            if entry.get("it_ref") in prices:
                entry["unlock_cost"] = prices[entry["it_ref"]]
        write_item_plan(workspace_path, plan, root)
    return touched


def list_station_outputs(station: str, workspace_path=None,
                         root: str | Path | None = None) -> list[dict]:
    """Return a crafting station's output items, with their recipe exports."""
    rel = STATION_OUTPUT_LISTS.get(station)
    if not rel:
        raise ValueError(f"Unknown station: {station}")
    source = _staged_or_game(workspace_path, rel, root)
    data = _aoytrade_json("station-outputs", source)
    items = [item for item in data.get("items", []) if isinstance(item, dict)]
    for item in items:
        item_path = str(item.get("item_path") or "")
        item["asset_rel"] = ("Astro/Content/" + item_path[len("/Game/"):] + ".uasset"
                             if item_path.startswith("/Game/") else "")
        # Let AOYTrade find the Class Default Object; item names do not always
        # match the CDO's capitalization (NanoCarbonAlloy vs NanocarbonAlloy).
        item["export"] = "*"
    return _resolve_item_names(items, root)


def read_station_recipe(workspace_path, asset_rel: str, export: str,
                        root: str | Path | None = None) -> list[dict]:
    """Read one station output item's ConstructionRecipe ingredients."""
    source = _staged_or_game(workspace_path, asset_rel, root)
    return read_asset_recipe(source, export)


def set_station_recipe(workspace_path, asset_rel: str, export: str,
                       desired: list[dict],
                       root: str | Path | None = None) -> dict:
    """Stage an output item and replace its ConstructionRecipe ingredients."""
    stage_game_asset(workspace_path, asset_rel, root)
    staged = mod_game_asset(workspace_path, asset_rel, root)
    return set_recipe_ingredients(staged, export, desired)


STATION_OUTPUT_PROP = "ItemTypes"


def set_station_outputs(workspace_path, station: str, items: list[dict],
                        root: str | Path | None = None) -> dict:
    """Replace one station's output item list.

    An output entry uses the item type's existing ConstructionRecipe. The
    station list only decides which recipes that station exposes.
    """
    rel = STATION_OUTPUT_LISTS.get(station)
    if not rel:
        raise ValueError(f"Unknown station: {station}")
    paths: list[str] = []
    seen: set[str] = set()
    for item in items:
        path = normalize_item_path(item.get("item_path") if isinstance(item, dict) else item)
        if not path.startswith("/Game/") or path in seen:
            continue
        seen.add(path)
        paths.append(path)
    stage_game_asset(workspace_path, rel, root)
    staged = mod_game_asset(workspace_path, rel, root)
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(paths, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("object-array-set", staged,
                              STATION_OUTPUT_PROP, payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def recipe_usage_index(workspace_path=None,
                       root: str | Path | None = None) -> dict[str, list[str]]:
    """Map each item path to the printers/stations that can craft it.

    The game stores one ConstructionRecipe per item type, so adding an output
    to a station reuses the recipe that a printer or another station may
    already show.
    """
    usage: dict[str, list[str]] = {}

    def add(item_path, label: str) -> None:
        path = normalize_item_path(item_path)
        if not path.startswith("/Game/"):
            return
        labels = usage.setdefault(path, [])
        if label not in labels:
            labels.append(label)

    def items_of(place):
        try:
            if place in PRINTER_TARGETS:
                return read_printer_recipes(place, root)
            return list_station_outputs(place, workspace_path, root)
        except (ValueError, OSError):
            return []

    places = [*PRINTER_TARGETS, *STATION_OUTPUT_LISTS]
    for place, items in zip(places, _all_at_once(items_of, places)):
        for item in items:
            add(item.get("item_path"), place)
    return usage


def list_soil_conversions(workspace_path=None,
                          root: str | Path | None = None) -> list[dict]:
    """Return the Soil Centrifuge output table."""
    source = _staged_or_game(workspace_path, SOIL_CONVERSION_TABLE, root)
    data = _aoytrade_json("soil-table", source)
    rows = [row for row in data.get("rows", []) if isinstance(row, dict)]
    return _resolve_item_names(rows, root)


def set_soil_conversions(workspace_path, rows: list[dict],
                         root: str | Path | None = None) -> dict:
    """Stage and replace the Soil Centrifuge output table."""
    stage_game_asset(workspace_path, SOIL_CONVERSION_TABLE, root)
    staged = mod_game_asset(workspace_path, SOIL_CONVERSION_TABLE, root)
    payload = [{"path": str(row.get("item_path") or ""),
                "ratio": int(row.get("ratio") or 1)}
               for row in rows if row.get("item_path")]
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(payload, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("soil-set", staged, payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def _planet_gases_from_helper(data: dict) -> list[dict]:
    """Turn AOYTrade's atmosphere-get answer into gas rows for the editor."""
    gases = []
    for item in data.get("resources") or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("item_path") or "")
        leaf = path.rstrip("/").rsplit("/", 1)[-1]
        name = leaf or str(item.get("item_name") or "")
        if not name:
            continue
        try:
            density = float(item.get("density") or 0.0)
        except (TypeError, ValueError):
            density = 0.0
        gases.append({
            "name": name,
            "item_name": str(item.get("item_name") or name),
            "display_name": pretty_item_name(name),
            "item_path": path,
            "ppu": int(round(density * 100.0)),
            "density": density,
        })
    return gases


def _read_condenser_planet(workspace_path, name: str, rel: str,
                           root: str | Path | None = None) -> dict | None:
    source = _staged_or_game(workspace_path, rel, root)
    if not source.is_file():
        return None
    data = _aoytrade_json("atmosphere-get", source)
    return {"name": name, "asset_rel": rel,
            "gases": _planet_gases_from_helper(data)}


def _space_gas_ppu(asset) -> dict[str, dict[str, int]]:
    """Gas amounts (PPU) of the places that aren't planets."""
    values = _aoytrade_json("space-gas-get", asset).get("values") or {}
    return {name: {gas: int(round(float(
                       values.get(f"AOYGas_{key}_{gas}") or 0.0) * 100.0))
                   for gas in CONDENSER_GASES}
            for name, key, _id in CONDENSER_PLACES}


def _read_condenser_places(workspace_path, root=None) -> list[dict]:
    source = _staged_or_game(workspace_path, CONDENSER_ASSET, root)
    if not source.is_file():
        return []
    return [{"name": name, "asset_rel": CONDENSER_ASSET, "gases": [
                {"name": gas, "item_name": gas, "display_name": gas,
                 "item_path": _gas_item_path(gas), "ppu": ppu,
                 "density": ppu / 100.0} for gas, ppu in gases.items()]}
            for name, gases in _space_gas_ppu(source).items()]


def _gas_item_path(gas: str) -> str:
    return f"/Game/Items/ItemTypes/Gases/{gas}/{gas}"


def _save_condenser_place(workspace_path, place: str, amounts: dict,
                          root=None) -> None:
    import tempfile
    stage_game_asset(workspace_path, CONDENSER_ASSET, root)
    stage_game_asset(workspace_path, CONDENSER_SCREEN_ASSET, root)
    condenser = mod_game_asset(workspace_path, CONDENSER_ASSET, root)
    everything = _space_gas_ppu(condenser)
    everything[place] = amounts
    spec = {
        "gases": [{"name": gas, "path": _gas_item_path(gas)}
                  for gas in CONDENSER_GASES],
        "places": [{"key": key, "id": number}
                   for _name, key, number in CONDENSER_PLACES],
        "amounts": {key: {gas: ppu / 100.0
                          for gas, ppu in everything[name].items()}
                    for name, key, _id in CONDENSER_PLACES},
    }
    _aoytrade_json("space-gas-screen", mod_game_asset(
        workspace_path, CONDENSER_SCREEN_ASSET, root))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(spec, fh)
        payload_file = Path(fh.name)
    try:
        _aoytrade_json("space-gas-set", condenser, payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def list_condenser_planets(workspace_path=None,
                           root: str | Path | None = None) -> list[dict]:
    """Return every planet's and place's condenser gases and amounts (PPU)."""
    planets = _all_at_once(
        lambda pair: _read_condenser_planet(
            workspace_path, pair[0], pair[1], root),
        CONDENSER_PLANETS)
    return ([planet for planet in planets if planet is not None]
            + _read_condenser_places(workspace_path, root))


def set_condenser_planet(workspace_path, planet: str, values: dict,
                         root: str | Path | None = None) -> dict:
    """Set how much of each gas one planet gives the Atmospheric Condenser.

    ``values`` maps a gas name (or item path) to PPU. 0 means the condenser
    does not make that gas on that planet. Returns the planet's new amounts.
    """
    is_place = planet in CONDENSER_PLACE_NAMES
    rel = CONDENSER_ASSET if is_place else CONDENSER_PLANET_ASSETS.get(planet)
    if rel is None:
        raise ValueError(f"Unknown planet: {planet}")
    if not isinstance(values, dict) or not values:
        raise ValueError("No gas amounts to change.")
    if is_place:
        current = next((place for place in _read_condenser_places(
            workspace_path, root) if place["name"] == planet), None)
    else:
        current = _read_condenser_planet(workspace_path, planet, rel, root)
    if current is None or not current["gases"]:
        raise FileNotFoundError(f"{planet}'s air file was not found.")
    gases = current["gases"]
    known: dict[str, dict] = {}
    for gas in gases:
        for key in (gas["name"], gas["item_path"],
                    normalize_item_path(gas["item_path"]),
                    gas["display_name"]):
            if key:
                known.setdefault(str(key).strip().casefold(), gas)
    amounts = {gas["name"]: int(gas["ppu"]) for gas in gases}
    for key, raw in values.items():
        gas = known.get(str(key).strip().casefold())
        if gas is None:
            raise ValueError(f"{planet} does not have a {key} gas.")
        try:
            ppu = float(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"{gas['name']} on {planet} must be a number of PPU.") from None
        if not math.isfinite(ppu) or ppu < 0 or ppu > CONDENSER_PPU_MAX:
            raise ValueError(
                f"{gas['name']} on {planet} must be between 0 and "
                f"{CONDENSER_PPU_MAX} PPU.")
        amounts[gas["name"]] = int(round(ppu))
    if is_place:
        _save_condenser_place(workspace_path, planet, amounts, root)
        return {"planet": planet, "asset_rel": rel, "gases": amounts}
    stage_game_asset(workspace_path, rel, root)
    staged = mod_game_asset(workspace_path, rel, root)
    rows = [{"path": gas["item_path"],
             "density": amounts[gas["name"]] / 100.0}
            for gas in gases]
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        json.dump(rows, fh)
        payload_file = Path(fh.name)
    try:
        _aoytrade_json("atmosphere-set", staged, payload_file)
    finally:
        payload_file.unlink(missing_ok=True)
    return {"planet": planet, "asset_rel": rel, "gases": amounts}


def set_tappable_plant(asset_path: str | Path, payload: dict) -> dict:
    """Apply growth, production and drop changes to one tappable asset."""
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(payload, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("plant-set",
                              Path(asset_path).expanduser().resolve(),
                              payload_file)
    finally:
        payload_file.unlink(missing_ok=True)


def _is_custom_item_path(object_path) -> bool:
    """True when a path points at an item this editor created."""
    text = str(object_path or "").replace("\\", "/")
    return ("/Items/ItemTypes/AOYCustom/" in text
            or KIT_MOD_ROOT + "/" in text)


def set_recipe_ingredients(asset_path: str | Path, export: str,
                           desired: list[dict], timeout: int = 300) -> dict:
    """Replace a recipe's ingredient list in one AOYTrade process.

    ``desired`` entries accept ``item_ref`` and/or ``item_path`` (an object
    path the helper imports on demand) plus ``count``.
    """
    payload = []
    for entry in desired:
        if _is_custom_item_path(entry.get("item_path")):
            raise ValueError(
                "Modded items cannot be used as recipe ingredients.")
        ref = entry.get("item_ref")
        try:
            ref = int(ref) if ref is not None else 0
        except (TypeError, ValueError):
            ref = 0
        payload.append({
            "item_ref": ref,
            "object_path": str(entry.get("item_path") or ""),
            "count": float(entry.get("count", 1)),
        })
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(payload, fh)
        payload_file = Path(fh.name)
    try:
        return _aoytrade_json("recipe-set",
                              Path(asset_path).expanduser().resolve(),
                              export, payload_file, timeout=timeout)
    finally:
        payload_file.unlink(missing_ok=True)


def apply_catalog_int_ops(ops: list[dict], timeout: int = 300) -> dict:
    """Apply many ``ensure-int`` operations in one AOYTrade process."""
    if not ops:
        return {}
    import tempfile
    with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(ops, fh)
        ops_file = Path(fh.name)
    try:
        return _aoytrade_json("ensure-int-batch", ops_file, timeout=timeout)
    finally:
        ops_file.unlink(missing_ok=True)


def mod_game_asset(workspace_path: str | Path, game_rel: str | Path,
                   root: str | Path | None = None) -> Path:
    """Return where a game-relative asset lives inside a mod's package folder."""
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder")
    if not package_name:
        raise FileNotFoundError(f"No package folder found in workspace: {workspace}")
    return workspace / package_name / Path(game_rel)


def stage_game_asset(workspace_path: str | Path, game_rel: str | Path,
                     root: str | Path | None = None) -> Path:
    """Copy a game asset into the mod (mirrored path) when it is not staged yet."""
    target = mod_game_asset(workspace_path, game_rel, root)
    if not target.is_file():
        override_asset_from_game(workspace_path, game_rel, root, mirror=True)
    if not target.is_file():
        raise FileNotFoundError(f"Could not stage asset into the mod: {game_rel}")
    return target


UNREAL_CMD_PATHS = (
    ("Engine/Binaries/Win64/UE4Editor-Cmd.exe",)
    if sys.platform.startswith("win")
    else ("Engine/Binaries/Linux/UE4Editor-Cmd",))


def _unreal_cmd_in(folder: Path) -> Path | None:
    for rel in UNREAL_CMD_PATHS:
        candidate = folder / rel
        if candidate.is_file():
            return candidate.resolve()
    return None


def save_unreal_folder(folder: str | Path) -> Path:
    """Remember where Unreal Engine 4.27 is installed."""
    path = Path(folder).expanduser().resolve()
    if _unreal_cmd_in(path) is None:
        raise ValueError(
            "Unreal Engine 4.27 was not found there. Pick the UE_4.27 folder, "
            "the one that contains the Engine folder.")
    _save_folder(UNREAL_FOLDER_FILE, path)
    return path


def _epic_unreal_folder() -> Path | None:
    """Where the Epic Games Launcher installed Unreal 4.27."""
    listed = (Path(os.environ.get("ProgramData") or "C:/ProgramData")
              / "Epic/UnrealEngineLauncher/LauncherInstalled.dat")
    try:
        entries = json.loads(
            listed.read_text(encoding="utf-8-sig"))["InstallationList"]
        return next((Path(entry["InstallLocation"]) for entry in entries
                     if entry.get("AppName") == "UE_4.27"), None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def find_unreal_cmd() -> Path | None:
    override = os.environ.get("AOY_UE_CMD")
    if override and Path(override).expanduser().is_file():
        return Path(override).expanduser().resolve()
    folders: list[Path] = []
    saved = _saved_folder(UNREAL_FOLDER_FILE)
    if saved is not None:
        folders.append(saved)
    if sys.platform.startswith("win"):
        listed = _epic_unreal_folder()
        if listed is not None:
            folders.append(listed)
        for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_name)
            if base:
                folders.append(Path(base) / "Epic Games/UE_4.27")
        for drive in ("C:/", "D:/", "E:/", "F:/"):
            folders.append(Path(drive) / "Program Files/Epic Games/UE_4.27")
            folders.append(Path(drive) / "Epic Games/UE_4.27")
    else:
        home = Path.home()
        folders += [home / "UnrealEngine", home / "UE_4.27",
                    Path("/opt/unreal-engine"), Path("/opt/UE_4.27")]
    for folder in folders:
        found = _unreal_cmd_in(folder)
        if found is not None:
            return found
    return None


def _resolve_editor(ue_cmd: str | Path | None = None) -> Path:
    editor = Path(ue_cmd).expanduser() if ue_cmd else find_unreal_cmd()
    if editor is None or not editor.is_file():
        raise FileNotFoundError(
            "UE4Editor-Cmd.exe for Unreal Engine 4.27 was not found. "
            "Install UE 4.27, or use File > Locate Unreal Engine."
        )
    return editor.resolve()


def _resolve_project(project_file: str | Path) -> Path:
    project = Path(project_file).expanduser().resolve()
    if not project.is_file() or project.suffix.lower() != ".uproject":
        raise FileNotFoundError(f"Unreal project file not found: {project}")
    try:
        data = json.loads(project.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read Unreal project descriptor: {project}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Unreal project descriptor must contain a JSON object: {project}")
    return project


def _run(command: Sequence[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(list(command), capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"{Path(str(command[0])).stem} took too long and was "
                      "stopped. Try again.") from exc


def _run_in_unreal(editor, project, script: Path, timeout: int | None = None
                   ) -> subprocess.CompletedProcess[str]:
    """Run a Python script inside Unreal; the script itself closes Unreal."""
    source = script.read_text(encoding="utf-8")
    try:
        compile(source, script.name, "exec")
    except SyntaxError as exc:
        # Unreal would skip the script and then stay open doing nothing.
        raise OSError("AOY wrote a build script Unreal can't read "
                      f"({exc}). Reopen AOY and try again.") from exc
    if os.name == "nt":
        # Unreal can freeze while it closes, long after the work is done.
        script.write_text(
            "import ctypes, os\n"
            "os._exit = lambda code: ctypes.windll.kernel32.TerminateProcess("
            "ctypes.c_void_p(-1), code)\n" + source, encoding="utf-8")
    # This way Unreal skips its windows, which take most of a minute to load.
    return _run([
        str(editor), str(project), "-run=pythonscript",
        f"-script={script.as_posix()}",
        "-EnablePlugins=PythonScriptPlugin,EditorScriptingUtilities",
        "-nohmd", f"-DisablePlugins=AssetGenerator,AssetDumper,{VR_PLUGINS}",
        "-unattended", "-nop4", "-NullRHI", "-NoSplash", "-NoLogTimes",
    ], timeout)


# Unreal turns these on by itself, and then SteamVR opens.
VR_PLUGINS = "SteamVR,OpenXR,OpenXREyeTracker,OpenXRHandTracking,OculusVR"


def cook_project(project_file: str | Path,
                 ue_cmd: str | Path | None = None,
                 target_platform: str = "WindowsNoEditor",
                 cook_all: bool = True,
                 iterative: bool = False,
                 extra: Sequence[str] | None = None,
                 timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    project = _resolve_project(project_file)
    editor = _resolve_editor(ue_cmd)
    if not target_platform or any(char.isspace() for char in target_platform):
        raise ValueError("target_platform must be one Unreal platform name, such as WindowsNoEditor")
    command = [str(editor), str(project), "-run=Cook",
               f"-TargetPlatform={target_platform}", "-unattended", "-nop4",
               "-stdout", "-NoLogTimes",
               "-nohmd", f"-DisablePlugins={VR_PLUGINS}"]
    if cook_all:
        command.append("-CookAll")
    if iterative:
        command.append("-iterate")
    if extra:
        command.extend(str(arg) for arg in extra)
    return _run(command, timeout)


TEXTURE_ICON_PACKAGE = "/Game/AOYIcons"
def aoy_asset_project(root: str | Path | None = None) -> Path:
    """Path to the Unreal 4.27 host project AOY uses to cook custom assets."""
    base = Path(root).expanduser().resolve() if root else Path(__file__).resolve().parent
    project = base / "local" / "AOYAssetProject" / "AOYAssetProject.uproject"
    if not project.is_file():
        raise FileNotFoundError(f"AOY asset project was not found: {project}")
    return project.resolve()


def _kit_project_from_path(value) -> Path | None:
    """Resolve an Astro.uproject file or a folder containing one."""
    if not value:
        return None
    try:
        path = Path(str(value).strip().strip('"')).expanduser()
        if path.is_dir():
            path = path / "Astro.uproject"
        elif path.suffix.lower() != ".uproject":
            path = path / "Astro.uproject"
        if path.is_file():
            return path.resolve()
    except (OSError, ValueError):
        pass
    return None


def _kit_search_paths(base: Path) -> list[Path]:
    """Common places the Astroneer ModdingKit is unpacked."""
    home = Path.home()
    roots = [
        base / "local",
        base.parent,
        base.parent / "Astroneer Modding",
        home / "Astroneer Modding",
        home / "Documents" / "Astroneer Modding",
        home / "Documents",
        home / "Desktop",
        home / "Downloads",
        Path("C:/Astroneer Modding"),
    ]
    names = (
        "ModdingKit", "ModdingKit-master", "ModdingKit-main",
        "AstroneerModdingKit", "Astroneer ModdingKit",
    )
    found: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path) -> None:
        key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            found.append(candidate)

    for root in roots[:2]:
        for name in names:
            add(root / name / "Astro.uproject")
    for root in roots:
        for name in names:
            add(root / name / "Astro.uproject")
    # Also accept any kit-named folder directly under the usual roots.
    for root in roots[2:]:
        try:
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if child.is_dir() and "kit" in child.name.lower():
                    add(child / "Astro.uproject")
        except OSError:
            continue
    return found


def aoy_kit_project(root: str | Path | None = None) -> Path:
    """Path to the Astroneer ModdingKit project (game-aligned host project).

    Custom items must be real ``PhysicalItem``/``ItemType`` blueprints, and
    those parent classes only exist in the ModdingKit. The kit is resolved from
    ``AOY_KIT_PROJECT``, the repo's ``local/kit_project.txt`` pointer, a
    ``local/ModdingKit`` checkout, or common install folders (including
    ``~/Astroneer Modding/ModdingKit-master``).
    """
    base = Path(root).expanduser().resolve() if root else Path(__file__).resolve().parent
    direct = [os.environ.get("AOY_KIT_PROJECT")]
    pointer = base / "local" / "kit_project.txt"
    if pointer.is_file():
        try:
            direct.append(pointer.read_text(encoding="utf-8").strip())
        except OSError:
            pass
    for value in direct:
        found = _kit_project_from_path(value)
        if found is not None:
            return found
    for candidate in _kit_search_paths(base):
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "Astroneer ModdingKit project was not found. Install the ModdingKit, "
        "or point AOY at its Astro.uproject.")


def save_kit_project(project_path: str | Path,
                     root: str | Path | None = None) -> Path:
    """Remember the user's ModdingKit Astro.uproject in local/kit_project.txt."""
    base = Path(root).expanduser().resolve() if root else Path(__file__).resolve().parent
    found = _kit_project_from_path(project_path)
    if found is None or found.suffix.lower() != ".uproject":
        raise ValueError(
            "Pick the Astroneer ModdingKit's Astro.uproject file.")
    if not found.name.lower().endswith(".uproject"):
        raise ValueError("That is not an Unreal project file.")
    local = base / "local"
    local.mkdir(parents=True, exist_ok=True)
    (local / "kit_project.txt").write_text(str(found), encoding="utf-8")
    return found


KIT_MOD_ROOT = "/Game/Mods/AOY"


def kit_available(root: str | Path | None = None) -> bool:
    """True when the Astroneer ModdingKit project can be found."""
    try:
        aoy_kit_project(root)
        return True
    except FileNotFoundError:
        return False


def _safe_asset_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "")).strip("_")
    if not cleaned:
        raise ValueError("Icon name cannot be empty.")
    if cleaned[0].isdigit():
        cleaned = "Icon_" + cleaned
    return cleaned


def import_png_as_texture(png_path: str | Path, name: str,
                          project_file: str | Path | None = None,
                          ue_cmd: str | Path | None = None,
                          timeout: int = 900,
                          package: str = TEXTURE_ICON_PACKAGE,
                          lod_group: str = "ui") -> dict:
    """Import a PNG into the host project as a Texture2D with UE4 Python."""
    import tempfile
    project = _resolve_project(project_file or aoy_asset_project())
    editor = _resolve_editor(ue_cmd)
    source = Path(png_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"PNG not found: {source}")
    asset_name = _safe_asset_name(name)
    package = str(package or TEXTURE_ICON_PACKAGE).rstrip("/")
    package_leaf = package.rsplit("/", 1)[-1]
    group = "TEXTUREGROUP_WORLD" if str(lod_group).lower() == "world" else "TEXTUREGROUP_UI"
    mips = "TMGS_SIMPLE_AVERAGE" if group == "TEXTUREGROUP_WORLD" else "TMGS_NO_MIPMAPS"
    python = (
        "import os\n"
        "import unreal\n"
        "unreal.AssetRegistryHelpers.get_asset_registry().wait_for_completion()\n"
        "task = unreal.AssetImportTask()\n"
        f"task.filename = {source.as_posix()!r}\n"
        f"task.destination_path = {package!r}\n"
        f"task.destination_name = {asset_name!r}\n"
        "task.automated = True\n"
        "task.save = True\n"
        "task.replace_existing = True\n"
        "unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])\n"
        "try:\n"
        f"    asset_path = {package!r} + '/' + {asset_name!r}\n"
        "    texture = unreal.load_asset(asset_path)\n"
        "    if texture is None:\n"
        "        raise RuntimeError('Texture was not imported: ' + asset_path)\n"
        "    texture.set_editor_property('srgb', True)\n"
        "    texture.set_editor_property('never_stream', True)\n"
        "    texture.set_editor_property('compression_settings',\n"
        "        unreal.TextureCompressionSettings.TC_BC7)\n"
        f"    texture.set_editor_property('lod_group',\n"
        f"        getattr(unreal.TextureGroup, {group!r}))\n"
        f"    texture.set_editor_property('mip_gen_settings',\n"
        f"        getattr(unreal.TextureMipGenSettings, {mips!r}))\n"
        "    saved = unreal.EditorLoadingAndSavingUtils.save_packages(\n"
        "        [texture.get_outermost()], False)\n"
        "    if not saved:\n"
        "        raise RuntimeError('Texture settings could not be saved')\n"
        "except Exception as exc:\n"
        "    print('AOYTextureError: %r' % (exc,), flush=True)\n"
        "    os._exit(1)\n"
        "os._exit(0)\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as handle:
        handle.write(python)
        script = Path(handle.name)
    try:
        result = _run_in_unreal(editor, project, script, timeout)
    finally:
        script.unlink(missing_ok=True)
    if result.returncode != 0:
        detail = (result.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"exit code {result.returncode}"
        raise OSError(f"Unreal texture import failed: {message}")
    asset = (project.parent / "Content" / package_leaf
             / f"{asset_name}.uasset")
    if not asset.is_file():
        raise OSError(f"Unreal did not create the texture asset: {asset}")
    return {
        "project": project,
        "asset": asset,
        "name": asset_name,
        "package": package,
        "object_path": f"{package}/{asset_name}",
    }


def cook_texture_project(project_file: str | Path | None = None,
                         ue_cmd: str | Path | None = None,
                         timeout: int = 900) -> subprocess.CompletedProcess[str]:
    """Cook the host project so its Texture2D assets become game-ready."""
    project = _resolve_project(project_file or aoy_asset_project())
    cooked_root = (project.parent / "Saved" / "Cooked" / "WindowsNoEditor"
                   / project.stem)
    if cooked_root.exists():
        shutil.rmtree(cooked_root, ignore_errors=True)
    result = cook_project(
        project, ue_cmd=ue_cmd, target_platform="WindowsNoEditor",
        cook_all=True,
        extra=["-DisablePlugins=AssetGenerator,AssetDumper"],
        timeout=timeout)
    if result.returncode != 0:
        detail = (result.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"exit code {result.returncode}"
        raise OSError(f"Unreal cook failed: {message}")
    return result


def cooked_texture_files(name: str, project_file: str | Path | None = None,
                         platform: str = "WindowsNoEditor",
                         package: str = TEXTURE_ICON_PACKAGE) -> list[Path]:
    """List the cooked .uasset/.uexp/.ubulk files for one texture."""
    project = _resolve_project(project_file or aoy_asset_project())
    asset_name = _safe_asset_name(name)
    package_leaf = str(package or TEXTURE_ICON_PACKAGE).rstrip("/").rsplit("/", 1)[-1]
    base = (project.parent / "Saved" / "Cooked" / platform / project.stem
            / "Content" / package_leaf)
    return sorted(path for path in base.glob(f"{asset_name}.*") if path.is_file())


def _dot_object_path(object_path: str) -> str:
    """Turn /Game/Foo/Bar/Bar into /Game/Foo/Bar.Bar for Unreal Python."""
    text = str(object_path or "").rstrip("/")
    parts = text.split("/")
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        return "/".join(parts[:-1]) + "." + parts[-1]
    return text


MESH_PACKAGE = "/Game/AOYMeshes"
DEFAULT_MESH_MATERIAL = "/Game/Materials/modules/module_base_01"


def fill_mesh_materials(workspace_path, mesh_object_path: str,
                        material_object_path: str = DEFAULT_MESH_MATERIAL,
                        root: str | Path | None = None) -> dict:
    """Give a cooked mesh a visible material on any empty material slot."""
    workspace = _resolve_workspace(workspace_path, root)
    rel = _game_rel_from_object_path(mesh_object_path)
    if not rel:
        raise ValueError("Mesh must be a /Game/... object path.")
    staged = mod_game_asset(workspace, rel, root)
    if not staged.is_file():
        raise FileNotFoundError(f"Mesh asset is missing: {rel}")
    material = str(material_object_path or "").strip()
    if not material:
        raise ValueError("No material was chosen.")
    return _aoytrade_json("mesh-materials", staged, material, timeout=300)


def import_mesh_as_static_mesh(mesh_path: str | Path, name: str,
                               project_file: str | Path | None = None,
                               ue_cmd: str | Path | None = None,
                               timeout: int = 900) -> dict:
    """Import an FBX/OBJ into the host project as a StaticMesh."""
    import tempfile
    project = _resolve_project(project_file or aoy_asset_project())
    editor = _resolve_editor(ue_cmd)
    source = Path(mesh_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Mesh file not found: {source}")
    if source.suffix.lower() not in (".fbx", ".obj"):
        raise ValueError("Mesh files must be .fbx or .obj.")
    asset_name = _safe_asset_name(name)
    python = (
        "import os\n"
        "import unreal\n"
        "task = unreal.AssetImportTask()\n"
        f"task.filename = {source.as_posix()!r}\n"
        f"task.destination_path = {MESH_PACKAGE!r}\n"
        f"task.destination_name = {asset_name!r}\n"
        "task.automated = True\n"
        "task.save = True\n"
        "task.replace_existing = True\n"
        "unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])\n"
        # Shipping builds strip /Script/NavigationSystem, so a cooked mesh that
        # still carries a NavCollision export fails to load in game (the item
        # then renders with no mesh and can crash). Turn navigation data off
        # before cooking so the cooker emits no NavCollision sub-object.
        "try:\n"
        "    paths = list(task.imported_object_paths or [])\n"
        "    if not paths:\n"
        f"        paths = unreal.EditorAssetLibrary.list_assets({MESH_PACKAGE!r})\n"
        "    for path in paths:\n"
        "        asset = unreal.load_asset(path)\n"
        "        if isinstance(asset, unreal.StaticMesh):\n"
        "            asset.set_editor_property('has_navigation_data', False)\n"
        "            unreal.EditorLoadingAndSavingUtils.save_packages(\n"
        "                [asset.get_outermost()], False)\n"
        "except Exception as exc:\n"
        "    print('AOYMeshNavError: %r' % (exc,), flush=True)\n"
        "    os._exit(1)\n"
        "os._exit(0)\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as handle:
        handle.write(python)
        script = Path(handle.name)
    try:
        result = _run_in_unreal(editor, project, script, timeout)
    finally:
        script.unlink(missing_ok=True)
    if result.returncode != 0:
        detail = (result.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"exit code {result.returncode}"
        raise OSError(f"Unreal mesh import failed: {message}")
    directory = project.parent / "Content" / "AOYMeshes"
    asset = directory / f"{asset_name}.uasset"
    actual_name = asset_name
    if not asset.is_file():
        # FBX often names the asset after the mesh inside the file. Fall back
        # to the most recently written asset in the folder.
        candidates = sorted(
            (path for path in directory.glob("*.uasset") if path.is_file()),
            key=lambda path: path.stat().st_mtime, reverse=True)
        if not candidates:
            raise OSError(f"Unreal did not create a mesh asset: {asset}")
        asset = candidates[0]
        actual_name = asset.stem
    return {
        "project": project,
        "asset": asset,
        "name": actual_name,
        "package": f"{MESH_PACKAGE}/{actual_name}",
        "object_path": f"{MESH_PACKAGE}/{actual_name}",
    }


def cooked_mesh_files(name: str, project_file: str | Path | None = None,
                      platform: str = "WindowsNoEditor") -> list[Path]:
    """List the cooked files for one mesh, including its materials."""
    project = _resolve_project(project_file or aoy_asset_project())
    asset_name = _safe_asset_name(name)
    base = (project.parent / "Saved" / "Cooked" / platform / project.stem
            / "Content" / "AOYMeshes")
    if not base.is_dir():
        return []
    files = []
    for path in sorted(base.iterdir()):
        if not path.is_file():
            continue
        if path.stem == asset_name or path.stem.startswith(asset_name + "_") \
                or path.stem.startswith("Material_") \
                or path.name.startswith(asset_name + "."):
            files.append(path)
    return files


def build_static_mesh(workspace_path: str | Path, mesh_path: str | Path,
                      name: str, project_file: str | Path | None = None,
                      ue_cmd: str | Path | None = None,
                      timeout: int = 900,
                      assign_material: bool = True) -> dict:
    """Import a mesh, cook it and stage the cooked StaticMesh into a mod."""
    workspace = _resolve_workspace(workspace_path)
    imported = import_mesh_as_static_mesh(mesh_path, name,
                                          project_file=project_file,
                                          ue_cmd=ue_cmd, timeout=timeout)
    cook_texture_project(project_file=project_file, ue_cmd=ue_cmd,
                         timeout=timeout)
    cooked = cooked_mesh_files(imported["name"], project_file=project_file)
    if not cooked:
        raise OSError("Unreal cooked no mesh files.")
    dest_dir = mod_game_asset(
        workspace, f"Astro/Content/AOYMeshes/{imported['name']}.uasset").parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    staged = []
    for source in cooked:
        target = dest_dir / source.name
        shutil.copy2(source, target)
        staged.append(str(target))
    if assign_material:
        try:
            fill_mesh_materials(workspace, imported["object_path"])
        except (OSError, ValueError):
            # A mesh with its own materials is fine; this only fills empty slots.
            pass
    return {
        "object_path": imported["object_path"],
        "name": imported["name"],
        "files": staged,
    }


def build_texture_icon(workspace_path: str | Path, png_path: str | Path, name: str,
                       project_file: str | Path | None = None,
                       ue_cmd: str | Path | None = None,
                       timeout: int = 900) -> dict:
    """Import a PNG, cook it and stage the cooked Texture2D into a mod package."""
    workspace = _resolve_workspace(workspace_path)
    imported = import_png_as_texture(png_path, name, project_file=project_file,
                                     ue_cmd=ue_cmd, timeout=timeout)
    cook_texture_project(project_file=project_file, ue_cmd=ue_cmd, timeout=timeout)
    cooked = cooked_texture_files(imported["name"], project_file=project_file)
    if not cooked:
        raise OSError("Unreal cooked no texture files for the icon.")
    dest_dir = mod_game_asset(
        workspace, f"Astro/Content/AOYIcons/{imported['name']}.uasset").parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    staged = []
    for source in cooked:
        target = dest_dir / source.name
        shutil.copy2(source, target)
        staged.append(str(target))
    return {
        "object_path": imported["object_path"],
        "name": imported["name"],
        "files": staged,
    }


def _kit_module_name(mod_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "", str(mod_name or "")) or "Mod"
    return safe


def _kit_package_path(mod_name: str) -> str:
    return f"{KIT_MOD_ROOT}/{_kit_module_name(mod_name)}"


def _bp_class_object_path(object_path: str) -> str:
    """Turn an item object path into the BlueprintGeneratedClass path."""
    text = str(object_path or "").replace("\\", "/").rstrip("/")
    parts = text.split("/")
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        parts = parts[:-1]
    if not parts:
        return ""
    return "/".join(parts) + "." + parts[-1] + "_C"


def _kit_object_path(object_path: str) -> str:
    """Turn ``/Game/Folder/Name/Name`` into Unreal's ``/Game/Folder/Name.Name``."""
    folder, _slash, name = str(object_path or "").rpartition("/")
    if folder.rsplit("/", 1)[-1] == name:
        return f"{folder}.{name}"
    return str(object_path or "")


def _kit_item_script(package: str, class_name: str, spec: dict,
                     result_path: str) -> str:
    """Build the UE Python that creates a PhysicalItem + ItemType in the kit."""
    q = repr
    lines = [
        "import json, os",
        "import unreal",
        "result = {'ok': False, 'error': ''}",
        "try:",
        "    unreal.AssetRegistryHelpers.get_asset_registry().wait_for_completion()",
        "    at = unreal.AssetToolsHelpers.get_asset_tools()",
        f"    PKG = {q(package)}",
        "    def imp(src, name):",
        "        t = unreal.AssetImportTask()",
        "        t.filename = src; t.destination_path = PKG; t.destination_name = name",
        "        t.automated = True; t.save = True; t.replace_existing = True",
        "        at.import_asset_tasks([t])",
        "        return unreal.load_asset(PKG + '/' + name)",
        "    if unreal.EditorAssetLibrary.does_directory_exist(PKG):",
        "        for p in list(unreal.EditorAssetLibrary.list_assets(PKG, True, False)):",
        "            leaf = p.rsplit('/', 1)[-1].split('.')[0]",
        f"            if leaf in {[class_name + s for s in CUSTOM_ITEM_FILE_SUFFIXES]!r}:",
        "                unreal.EditorAssetLibrary.delete_asset(p)",
    ]
    mesh_source = str(spec.get("mesh_source") or "").strip()
    mesh_object = str(spec.get("mesh_object") or "").strip()
    icon_source = str(spec.get("icon_source") or "").strip()
    icon_object = str(spec.get("icon_object") or "").strip()
    if mesh_source:
        lines += [
            f"    mesh = imp({q(mesh_source)}, {q(class_name + 'Mesh')})",
            "    mesh.set_editor_property('has_navigation_data', False)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages([mesh.get_outermost()], False)",
        ]
    elif mesh_object:
        lines.append(f"    mesh = unreal.load_asset({q(_kit_object_path(mesh_object))})")
    else:
        lines.append("    mesh = None")
    if icon_source:
        lines += [
            f"    icon = imp({q(icon_source)}, {q(class_name + 'Icon')})",
            "    icon.set_editor_property('never_stream', True)",
            "    icon.set_editor_property('compression_settings', "
            "unreal.TextureCompressionSettings.TC_BC7)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages([icon.get_outermost()], False)",
        ]
    elif icon_object:
        lines.append(f"    icon = unreal.load_asset({q(_kit_object_path(icon_object))})")
    else:
        lines.append("    icon = None")
    if spec.get("badge_source"):
        lines += [
            f"    badge = imp({q(spec['badge_source'])}, {q(class_name + 'Badge')})",
            "    badge.set_editor_property('never_stream', True)",
            "    badge.set_editor_property('compression_settings', "
            "unreal.TextureCompressionSettings.TC_BC7)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages([badge.get_outermost()], False)",
        ]
    surface_source = str(spec.get("surface_source") or "").strip()
    low_color = spec.get("surface_low_color")
    high_color = spec.get("surface_high_color")
    if not surface_source and low_color and high_color:
        # Height gradient: brown low (trunk), green high (leaves).
        def _rgb(value):
            parts = list(value) if isinstance(value, (list, tuple)) else []
            parts = (parts + [0.0, 0.0, 0.0])[:3]
            return ", ".join(str(float(c)) for c in parts)
        split = float(spec.get("surface_split") or 0.45)
        lines.append("    result.setdefault('trace', [])")
        lines.append("    def _cx(a, ao, b, bi):\n"
                     "        ok = unreal.MaterialEditingLibrary."
                     "connect_material_expressions(a, ao, b, bi)\n"
                     "        result['trace'].append('%s.%s->%s.%s=%r'"
                     " % (a.get_name(), ao, b.get_name(), bi, ok))\n"
                     "        return ok")
        lines += [
            f"    mat_path = PKG + '/{class_name}SurfaceMat'",
            "    if unreal.EditorAssetLibrary.does_asset_exist(mat_path):",
            "        unreal.EditorAssetLibrary.delete_asset(mat_path)",
            f"    material = at.create_asset({q(class_name + 'SurfaceMat')}, "
            "PKG, unreal.Material, unreal.MaterialFactoryNew())",
            "    bounds = mesh.get_bounds()",
            "    ez = bounds.box_extent.z",
            "    base_z = bounds.origin.z - ez",
            "    height = max(2.0 * ez, 1.0)",
            f"    split_z = base_z + {split} * height",
            "    blend = max(height * 0.06, 1.0)",
            "    wp = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionWorldPosition, -1600, 0)",
            "    op = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionObjectPositionWS, -1600, 220)",
            "    relative = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionSubtract, -1400, 0)",
            "    _cx(wp, '', relative, 'A')",
            "    _cx(op, '', relative, 'B')",
            "    mask = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionComponentMask, -1200, 0)",
            "    mask.set_editor_property('r', False)",
            "    mask.set_editor_property('g', False)",
            "    mask.set_editor_property('b', True)",
            "    mask.set_editor_property('a', False)",
            "    _cx(relative, '', mask, '')",
            "    sub = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionSubtract, -1000, 0)",
            "    sub.set_editor_property('const_b', split_z)",
            "    _cx(mask, '', sub, 'A')",
            "    div = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionDivide, -800, 0)",
            "    div.set_editor_property('const_b', blend)",
            "    _cx(sub, '', div, 'A')",
            "    add = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionAdd, -600, 0)",
            "    add.set_editor_property('const_b', 0.5)",
            "    _cx(div, '', add, 'A')",
            "    cl = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionClamp, -400, 0)",
            "    _cx(add, '', cl, '')",
            "    low = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionConstant3Vector, -400, 300)",
            f"    low.set_editor_property('constant', unreal.LinearColor({_rgb(low_color)}, 1.0))",
            "    high = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionConstant3Vector, -400, -300)",
            f"    high.set_editor_property('constant', unreal.LinearColor({_rgb(high_color)}, 1.0))",
            "    lerp = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionLinearInterpolate, -200, 0)",
            "    _cx(low, '', lerp, 'A')",
            "    _cx(high, '', lerp, 'B')",
            "    _cx(cl, '', lerp, 'Alpha')",
            "    okp = unreal.MaterialEditingLibrary.connect_material_property(",
            "        lerp, '', unreal.MaterialProperty.MP_BASE_COLOR)",
            "    result['trace'].append('basecolor=%r' % (okp,))",
            "    unreal.MaterialEditingLibrary.recompile_material(material)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages(",
            "        [material.get_outermost()], False)",
        ]
    elif surface_source:
        lines += [
            f"    surface = imp({q(surface_source)}, {q(class_name + 'Surface')})",
            "    surface.set_editor_property('never_stream', True)",
            "    surface.set_editor_property('compression_settings', "
            "unreal.TextureCompressionSettings.TC_BC7)",
            f"    mat_path = PKG + '/{class_name}SurfaceMat'",
            "    if unreal.EditorAssetLibrary.does_asset_exist(mat_path):",
            "        unreal.EditorAssetLibrary.delete_asset(mat_path)",
            f"    material = at.create_asset({q(class_name + 'SurfaceMat')}, "
            "PKG, unreal.Material, unreal.MaterialFactoryNew())",
            "    expr = unreal.MaterialEditingLibrary.create_material_expression(",
            "        material, unreal.MaterialExpressionTextureSample, -400, 0)",
            "    expr.set_editor_property('texture', surface)",
            "    unreal.MaterialEditingLibrary.connect_material_property(",
            "        expr, 'RGB', unreal.MaterialProperty.MP_BASE_COLOR)",
            "    unreal.MaterialEditingLibrary.recompile_material(material)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages(",
            "        [surface.get_outermost(), material.get_outermost()], False)",
        ]
    else:
        lines.append("    material = None")
    for slot_build in spec.get("slot_builds") or []:
        slot_name = str(slot_build.get("name") or "").strip()
        slot_mesh = str(slot_build.get("mesh_source") or "").strip()
        if not slot_name or not slot_mesh:
            continue
        no_power = [
            f"    slot_cdo = unreal.get_default_object(unreal.load_object("
            f"None, slot_path + {q('.' + slot_name + '_C')}))",
            "    slot_cdo.set_editor_property('slotType', "
            "unreal.SlotType.UNPOWERED)",
        ] if slot_build.get("off") else []
        lines += [
            f"    slot_mesh = imp({q(slot_mesh)}, {q(slot_name + 'Mesh')})",
            "    slot_mesh.set_editor_property('has_navigation_data', False)",
            f"    slot_path = PKG + {q('/' + slot_name)}",
            "    if unreal.EditorAssetLibrary.does_asset_exist(slot_path):",
            "        unreal.EditorAssetLibrary.delete_asset(slot_path)",
            "    slot_bp = unreal.EditorAssetLibrary.duplicate_asset("
            "'/Game/Slots/Any_Slot', slot_path)",
            "    if slot_bp is None:",
            "        slot_fac = unreal.BlueprintFactory()",
            "        slot_fac.set_editor_property('parent_class', "
            "unreal.ItemSlot)",
            f"        slot_bp = at.create_asset({q(slot_name)}, PKG, "
            "unreal.Blueprint, slot_fac)",
            "    if slot_bp is None:",
            f"        raise RuntimeError('Could not create slot {slot_name}')",
            *no_power,
            f"    list_path = PKG + {q('/' + _slot_list_name(slot_name))}",
            "    if unreal.EditorAssetLibrary.does_asset_exist(list_path):",
            "        unreal.EditorAssetLibrary.delete_asset(list_path)",
            "    list_fac = unreal.BlueprintFactory()",
            "    list_fac.set_editor_property('parent_class', "
            "unreal.ItemList)",
            f"    list_bp = at.create_asset({q(_slot_list_name(slot_name))}, "
            "PKG, unreal.Blueprint, list_fac)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages("
            "[slot_mesh.get_outermost(), slot_bp.get_outermost(), "
            "list_bp.get_outermost()], False)",
        ]
    for off in spec.get("off_slots") or []:
        name, parent = str(off["name"]), str(off["parent"])
        leaf = parent.rsplit("/", 1)[-1]
        lines += [
            f"    off_path = PKG + {q('/' + name)}",
            "    if unreal.EditorAssetLibrary.does_asset_exist(off_path):",
            "        unreal.EditorAssetLibrary.delete_asset(off_path)",
            "    off_fac = unreal.BlueprintFactory()",
            "    off_fac.set_editor_property('parent_class', "
            f"unreal.load_object(None, {q(f'{parent}.{leaf}_C')}))",
            f"    off_bp = at.create_asset({q(name)}, PKG, unreal.Blueprint, "
            "off_fac)",
            "    off_cdo = unreal.get_default_object(unreal.load_object("
            f"None, off_path + {q(f'.{name}_C')}))",
            "    off_cdo.set_editor_property('slotType', "
            "unreal.SlotType.UNPOWERED)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages("
            "[off_bp.get_outermost()], False)",
        ]
    if spec.get("cables"):
        # The kit lacks the game's cable, so an empty one stands in for it
        # until the plugs' own cables are cooked.
        lines += [
            "    def child(name, parent, **values):",
            "        path = PKG + '/' + name",
            "        if unreal.EditorAssetLibrary.does_asset_exist(path):",
            "            unreal.EditorAssetLibrary.delete_asset(path)",
            "        made_by = unreal.BlueprintFactory()",
            "        made_by.set_editor_property('parent_class', parent)",
            "        made = at.create_asset(name, PKG, unreal.Blueprint, "
            "made_by)",
            "        made_class = unreal.load_object(None, "
            "path + '.' + name + '_C')",
            "        made_cdo = unreal.get_default_object(made_class)",
            "        for key, value in values.items():",
            "            made_cdo.set_editor_property(key, value)",
            "        unreal.EditorLoadingAndSavingUtils.save_packages("
            "[made.get_outermost()], False)",
            "        return made_class",
            f"    cable_parent = child({CABLE_STAND_IN!r}, "
            "unreal.SlotConnection, DragDistance=1.0, BreakDistance=1.0)",
            "    plug_parent = unreal.load_object(None, "
            "'/Game/Slots/PowerSlot_StreamingCable."
            "PowerSlot_StreamingCable_C')",
        ]
        for meters in spec["cables"]:
            lines += [
                f"    cable = child('AOYCable_{meters}', cable_parent, **{{"
                f"'DragDistance': {meters * 100.0}, "
                f"'BreakDistance': {meters * 100.0 + 100}}})",
                f"    child('AOYPlug_{meters}', plug_parent, "
                "ConnectionClass=cable)",
            ]
    lines += [
        "    fac = unreal.BlueprintFactory()",
        "    fac.set_editor_property('parent_class', unreal.PhysicalItem)",
        f"    bp = at.create_asset({q(class_name + '_BP')}, PKG, unreal.Blueprint, fac)",
        f"    gen = unreal.load_object(None, PKG + '/{class_name}_BP.{class_name}_BP_C')",
        "    cdo = unreal.get_default_object(gen)",
        "    smc = cdo.get_editor_property('StaticMeshComponent')",
        f"    cdo.set_editor_property('ToolMoveTier', "
        f"{_item_tier(spec)})",
        f"    cdo.set_editor_property('IsMovable', "
        f"{spec.get('movable') is not False})",
    ]
    marks = [slot_block_tag(slot_id)
             for slot_id in refused_slots(spec, spec.get("slot_types"))]
    if _item_size(spec.get("size")) == NO_SIZE:
        marks.append(OWN_SLOTS_TAG)
        lines.append("    cdo.set_editor_property('IsUnslottable', True)")
    if marks:
        tags = ", ".join(f"unreal.Name({mark!r})" for mark in marks)
        lines.append(f"    cdo.set_editor_property('tags', [{tags}])")
    # What the item is made of is a plain box around the model that nobody
    # sees. The game's models come in any size and some are solid as a ball,
    # so an item made of one would roll over.
    if mesh_source or mesh_object:
        bounds = spec.get("mesh_bounds")
        lines += [
            f"    ITEM_SIZES = {ITEM_SIZES!r}",
            *("    " + line for line in _SIZE_CODE.splitlines()),
            f"    bounds = {bounds!r}",
            "    if bounds is None:",
            "        around = mesh.get_bounds()",
            "        o, e = around.origin, around.box_extent",
            "        bounds = [[o.x, o.y, o.z], [e.x, e.y, e.z]]",
            f"    x, y, z = fit_model(*bounds, {model_size(spec)})"
            "['half']",
            f"    box = os.path.join(os.path.dirname({q(result_path)}), "
            f"{q(class_name + 'Body.obj')})",
            "    with open(box, 'w') as handle:",
            "        for i in range(8):",
            "            handle.write('v %f %f %f\\n' % (x if i & 1 else -x, "
            "y if i & 2 else -y, 2 * z if i & 4 else 0))",
            "        for face in ('1 3 4 2', '5 6 8 7', '1 2 6 5', "
            "'3 7 8 4', '1 5 7 3', '2 4 8 6'):",
            "            handle.write('f ' + face + '\\n')",
            f"    body = imp(box, {q(class_name + 'Body')})",
            # The game can't read Unreal's walking-path data and stops loading.
            "    body.set_editor_property('has_navigation_data', False)",
            "    shapes = unreal.EditorStaticMeshLibrary",
            "    shapes.remove_collisions(body)",
            "    shapes.add_simple_collisions("
            "body, unreal.ScriptingCollisionShapeType.BOX)",
            "    unreal.EditorLoadingAndSavingUtils.save_packages("
            "[body.get_outermost()], False)",
            "    smc.set_editor_property('static_mesh', body)",
            "    smc.set_editor_property('visible', False)",
        ]
    # Only a mesh of the user's own is changed; the kit's copies of the game's
    # models are shared by every item.
    lines += [] if not mesh_source else [
        "    if mesh is not None and material is not None:",
        "        try:",
        "            mats = mesh.get_editor_property('static_materials')",
        "            if len(mats):",
        "                entry = mats[0]",
        "                entry.set_editor_property('material_interface', material)",
        "                mats[0] = entry",
        "                mesh.set_editor_property('static_materials', mats)",
        "            unreal.EditorLoadingAndSavingUtils.save_packages(",
        "                [mesh.get_outermost()], False)",
        "        except Exception:",
        "            pass",
    ]
    lines += [
        "    itfac = unreal.BlueprintFactory()",
        "    itfac.set_editor_property('parent_class', unreal.ItemType)",
        f"    itbp = at.create_asset({q(class_name + '_IT')}, PKG, unreal.Blueprint, itfac)",
        f"    itgen = unreal.load_object(None, PKG + '/{class_name}_IT.{class_name}_IT_C')",
        "    itcdo = unreal.get_default_object(itgen)",
        "    itcdo.set_editor_property('PickupActor', gen)",
        "    item_comp = cdo.get_editor_property('ItemComponent')",
        "    item_comp.set_editor_property('ItemType', itgen)",
        "    try:",
        "        click = cdo.get_editor_property('ClickableComponent')",
        "        click.set_editor_property('has_use_interaction_by_default', "
        f"{spec.get('usable') is not False})",
        "        click.set_editor_property('show_primary_indicator', True)",
        "        click.set_editor_property('use_action_requries_hold', False)",
        "        click.set_editor_property('default_use_context', "
        "unreal.UseContext.UC_USE)",
        "    except Exception as exc:",
        "        result.setdefault('trace', []).append('clickable=%r' % (exc,))",
        "    if icon is not None:",
        "        itcdo.set_editor_property('WidgetIcon', icon)",
        "        itcdo.set_editor_property('CrateOverlayTexture', icon)",
        f"    itcdo.set_editor_property('Name', unreal.Text({q(spec.get('display_name') or class_name)}))",
        f"    itcdo.set_editor_property('AllCapsName', unreal.Text({q(str(spec.get('display_name') or class_name).upper())}))",
        f"    itcdo.set_editor_property('TooltipSubtitle', unreal.Text({q(spec.get('tooltip_subtitle') or '')}))",
        f"    itcdo.set_editor_property('Description', unreal.Text({q(spec.get('description') or '')}))",
        "    itcdo.set_editor_property('bCanBeScrapped', True)",
        "    cat = unreal.new_object(unreal.ItemCatalogData, itcdo)",
        "    if mesh is not None:",
        "        cat.set_editor_property('CatalogMesh', mesh)",
        f"    cat.set_editor_property('CategorySequenceNumber', {int(spec.get('category_sequence') or 0)})",
        f"    cat.set_editor_property('VariationSequenceNumber', {int(spec.get('variation_sequence') or 0)})",
        f"    cat.set_editor_property('UnlockCost', {int(spec.get('unlock_cost') or 0)})",
        f"    cat.set_editor_property('bCreativeSpawnPackaged', {bool(spec.get('creative_packaged', False))})",
    ]
    category = str(spec.get("category") or "").strip()
    if category:
        lines += [
            f"    category = unreal.load_asset({q(_kit_object_path(category))})",
            "    if category is not None:",
            "        cat.set_editor_property('Category', category)",
        ]
    lines += [
        "    itcdo.set_editor_property('CatalogData', cat)",
        "    rec = unreal.Recipe()",
        "    ings = []",
    ]
    for ingredient in spec.get("recipe") or []:
        item_path = str(ingredient.get("item_path") or "").strip()
        count = float(ingredient.get("count") or 1)
        if not item_path:
            continue
        lines += [
            f"    cls = unreal.load_object(None, {q(_bp_class_object_path(item_path))})",
            "    ing = unreal.ItemRecipeIngredient()",
            "    ing.set_editor_property('ItemType', cls)",
            f"    ing.set_editor_property('Count', {count})",
            "    ings.append(ing)",
        ]
    lines += [
        "    rec.set_editor_property('Ingredients', ings)",
        "    itcdo.set_editor_property('ConstructionRecipe', rec)",
        "    unreal.EditorLoadingAndSavingUtils.save_packages(",
        "        [bp.get_outermost(), itbp.get_outermost()], False)",
        "    result['ok'] = True",
        "except Exception as exc:",
        "    result['error'] = repr(exc)",
        "with open(" + q(result_path) + ", 'w', encoding='utf-8') as fh:",
        "    json.dump(result, fh)",
        "os._exit(0 if result['ok'] else 1)",
    ]
    return "\n".join(lines) + "\n"


def _own_cooked_files(cooked: list[Path], class_name: str,
                      item_names: Sequence[str]) -> list[Path]:
    """The cooked files of one item, minus those of similarly named items."""
    own_file = re.compile(r"^" + re.escape(class_name)
                          + "(?:_|" + "|".join(
                              s for s in CUSTOM_ITEM_FILE_SUFFIXES
                              if s[0] != "_") + "|Paint)")
    others = {name + suffix for name in item_names if name != class_name
              for suffix in CUSTOM_ITEM_FILE_SUFFIXES}
    return [path for path in cooked
            if own_file.match(path.stem) and path.stem not in others]


def _cook_kit_item(project: Path, package: str, class_name: str,
                   item_names: Sequence[str], out: Path,
                   timeout: int | None = None,
                   extra_names: Sequence[str] = ()) -> Path:
    """Cook only one item's files (and any extra slot assets) into ``out``."""
    rel = package[len("/Game/"):]
    folder = project.parent / "Content" / rel
    made = _own_cooked_files(sorted(folder.glob("*.uasset")),
                             class_name, item_names)
    extra = {str(name) for name in extra_names if name}
    if extra:
        made = sorted(set(made) | {path for path in folder.glob("*.uasset")
                                    if path.stem in extra})
    cook = cook_project(project, cook_all=False, timeout=timeout, extra=[
        "-cooksinglepackagenorefs",
        "-MAP=" + "+".join(f"{package}/{file.stem}" for file in made),
        f"-OutputDir={out.as_posix()}"])
    if cook.returncode != 0:
        detail = (cook.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"exit code {cook.returncode}"
        raise OSError(f"ModdingKit cook failed: {message}")
    return out / project.stem / "Content" / rel


def _apply_item_look(item_type: Path, spec: dict) -> None:
    """Point a cooked item at the game icon, model and page it should use.

    The ModdingKit only has a few of the game's assets, and Unreal leaves out
    whatever it can't find, so these are filled in on the cooked files.
    """
    icon = "" if spec.get("icon_source") else str(spec.get("icon_object") or "")
    mesh = "" if spec.get("mesh_source") else str(spec.get("mesh_object") or "")
    look: dict = {}
    if icon:
        look.update(icon=icon, crate_icon=True)
    if mesh:
        look["catalog_mesh"] = mesh
    if spec.get("category"):
        look["category"] = spec["category"]
    if spec.get("square_icon_background") is not None:
        look["square_icon_background"] = bool(spec["square_icon_background"])
    if look:
        _write_item_settings(item_type, look)


def _mesh_bounds(asset: Path) -> list[list[float]]:
    """The middle and half size of a cooked model."""
    found = _aoytrade_json("mesh-bounds", asset, timeout=300)
    return [found["origin"], found["extent"]]


def _game_model_file(mesh: str, root: str | Path | None = None) -> Path:
    model = (get_extracted_game_path(root) / "Astro" / "Content"
             / (mesh[len("/Game/"):].rpartition("/")[0] + ".uasset"))
    if not model.is_file():
        raise OSError(f"The game has no model called {mesh.rsplit('/', 1)[-1]}. "
                      "Pick another model.")
    return model


def rotation_matrix(pitch, yaw, roll):
    """Unreal's angles as a matrix; its columns are where X, Y and Z point."""
    import numpy as np
    turns = np.radians([float(pitch), float(yaw), float(roll)])
    (cp, cy, cr), (sp, sy, sr) = np.cos(turns), np.sin(turns)
    return np.array([
        [cp * cy, sr * sp * cy - cr * sy, -(cr * sp * cy + sr * sy)],
        [cp * sy, sr * sp * sy + cr * cy, cy * sr - cr * sp * sy],
        [sp, -sr * cp, cr * cp]])


def rotation_angles(matrix) -> list[float]:
    """Unreal's pitch, yaw and roll for a matrix."""
    m = [[float(value) for value in row] for row in matrix]
    pitch = math.atan2(m[2][0], math.hypot(m[0][0], m[1][0]))
    if math.hypot(m[0][0], m[1][0]) > 1e-6:
        yaw = math.atan2(m[1][0], m[0][0])
        roll = math.atan2(-m[2][1], m[2][2])
    else:                       # Straight up or down: yaw and roll are one.
        yaw, roll = math.atan2(-m[0][1], m[1][1]), 0.0
    return [math.degrees(angle) for angle in (pitch, yaw, roll)]


# What the game's slots are called in AOY. Other slots, like the one an item
# stands on, are not for putting things in.
_SLOT_KINDS = {
    "ChassisSlot_T1": "t1", "ResourceSlot": "t1", "PowerSlotGeneric": "t1",
    "ChassisSlot": "t2", "ChassisSlot_Tier2": "t2", "LargeChassisSlot": "t3",
    "XLChassisSlot": "t4", "XLChassisSlot_Extended": "t4",
    "PowerSlot_StreamingCable": "cable_plug",
}
# The size of an item that stands on one of these. Platforms stand on the
# ground, so they are in no size.
_BODY_SIZES = {"ResourceSlotBody": 1, "Chassis_BodySlot": 2,
               "LargeChassis_BodySlot": 3, "XLChassis_BodySlot": 4,
               "XLChassis_BodySlot_Extended": 4}


def _plain_props(prop: dict):
    """One property from the helper's dump as a plain value."""
    if "items" in prop:
        return [_plain_props(item) for item in prop["items"]]
    fields = prop.get("fields")
    if fields is None:
        return prop.get("value")
    if len(fields) == 1 and fields[0].get("name") == prop.get("name"):
        return fields[0].get("value")
    return {field["name"]: _plain_props(field) for field in fields}


def _read_parts(file: Path) -> tuple[dict, dict, list]:
    """A game file's properties by part, its links and its parts."""
    found = _aoytrade_json("imports", file)
    found = found.get("imports", found) if isinstance(found, dict) else found
    links = {str(entry["item_ref"]): str(entry["object_path"] or "")
             for entry in found}
    exports = _aoytrade_json("exports", file)["exports"]
    parts: dict[str, dict] = {}
    for row in _aoytrade_json("dump", file)["rows"]:
        if "prop" in row:
            parts.setdefault(row["table"], {})[row["prop"]["name"]] = (
                _plain_props(row["prop"]))
    return parts, links, exports


def _blueprint_components(ref: str, root=None) -> tuple[dict, list]:
    """A game blueprint's components and its list of slots.

    What a blueprint gets from the ones it is based on is included.
    """
    chain = []
    while ref.startswith("/Game/") and len(chain) < 12:
        file = _game_model_file(ref, root)
        parts, links, exports = _read_parts(file)
        chain.append((parts, links, exports))
        ref = next((links.get(str(e["super_ref"]), "") for e in exports
                    if e["type"] == "ClassExport"), "")
        leaf = ref.rpartition("/")[2]
        if ref and not ref.endswith(f"{leaf}/{leaf}"):
            ref = f"{ref}/{leaf}"
    components: dict[str, dict] = {}
    slots: list[dict] = []
    for parts, links, exports in reversed(chain):
        names = {str(e["index"]): e["name"] for e in exports}
        for table, props in parts.items():
            if table.endswith("_GEN_VARIABLE") or table == "Root":
                part = components.setdefault(
                    table.removesuffix("_GEN_VARIABLE"), {})
                for key, value in props.items():
                    part[key] = links.get(str(value), "") if key in (
                        "StaticMesh", "SkeletalMesh",
                        "ChildSlotClass") else value
            elif table.startswith("SCS_Node"):
                part = components.setdefault(
                    str(props.get("InternalVariableName")), {})
                part["socket"] = props.get("AttachToName")
                if props.get("ParentComponentOrVariableName"):
                    part["parent"] = props["ParentComponentOrVariableName"]
                for child in props.get("ChildNodes") or []:
                    node = parts.get(names.get(str(child), ""), {})
                    components.setdefault(
                        str(node.get("InternalVariableName")), {})[
                        "parent"] = props.get("InternalVariableName")
        if "Slots" in parts.get("SlotsComponent", {}):
            slots = [{**slot, "SlotTemplate": links.get(
                str(slot.get("SlotTemplate")), "")}
                for slot in parts["SlotsComponent"]["Slots"]]
    return components, slots


def _triple(value, default=0.0) -> list[float]:
    try:
        numbers = [float(part) for part in str(value).split(",")]
    except ValueError:
        numbers = []
    return numbers if len(numbers) == 3 else [default] * 3


def _placed(part: dict):
    """A component's or socket's own place as a 4 x 4 matrix."""
    import numpy as np
    place = np.eye(4)
    turn = rotation_matrix(*_triple(part.get("RelativeRotation")))
    scale = part.get("RelativeScale3D") or part.get("RelativeScale")
    size = np.array(_triple(scale, 1.0) if scale else [1.0] * 3)
    if size.prod() < 0:
        # Inside out. Tipped over, it points the same way without that.
        turn, size = turn @ np.diag((1.0, -1.0, -1.0)), abs(size)
    place[:3, :3] = turn * size
    place[:3, 3] = _triple(part.get("RelativeLocation"))
    return place


def _mesh_sockets(mesh: str, root=None) -> dict:
    parts, _links, _exports = _read_parts(_game_model_file(mesh, root))
    return {str(part.get("SocketName")): _placed(part)
            for part in parts.values() if "SocketName" in part}


def real_model_size(mesh: str, actor: str = "", name: str = "",
                    root=None) -> int:
    """How big a model picked from the game has to look, like ``model_size``.

    The catalog's models are only for its pictures and are all about as big as
    each other, so the size comes from the item itself. Others are as big as
    they are made.
    """
    if not re.search(r"/catalog(ue)?_icon", mesh, re.IGNORECASE):
        return NO_SIZE
    if actor:
        try:
            components, slots = _blueprint_components(actor, root)
        except (OSError, ValueError):
            components, slots = {}, []
        bases = [str(slot.get("SlotTemplate") or "") for slot in slots] + [
            str(part.get("ChildSlotClass") or "")
            for part in components.values()]
        for base in bases:
            size = _BODY_SIZES.get(base.rpartition("/")[2])
            if size:
                return size
    named = model_size({"size": NO_SIZE, "catalog_mesh": mesh})
    if named != NO_SIZE:
        return named
    return next((size for words, size in (
        (r"extra large|xl", 4), ("large", 3), ("medium", 2))
        if re.match(rf"({words})\b", name, re.IGNORECASE)), 1)


def game_item_model(actor_ref: str, root=None) -> dict | None:
    """The model a game item has in the world, with its slots as IOs.

    ``powered`` names the IOs that share power in the game, and the base of an
    item that sits in a slot.
    Only for items that are one solid model with slots in it, like platforms
    and storages: ``None`` for all others. Catalog models lean to the side, as
    they are only for the catalog's picture, so their slots can't be used.
    """
    import numpy as np
    try:
        components, slots = _blueprint_components(actor_ref, root)
    except OSError:
        return None
    if any(part.get("SkeletalMesh") for part in components.values()):
        return None
    shown = {name for name, part in components.items()
             if part.get("StaticMesh") and part.get("bVisible") != "False"
             and part.get("bHiddenInGame") != "True"}
    # A platform's feet, and things that only show while in use, can be missed.
    if shown - {"Spikes", "BarMesh", "CaravanCable"} != {"Root"}:
        return None
    main = "Root"
    sockets: dict[str, dict] = {}

    def place(name, seen=()):
        part = components.get(name)
        if part is None or name in seen or name == "Root":
            return np.eye(4)
        return at(part.get("parent"), part.get("socket"),
                  (*seen, name)) @ _placed(part)

    def at(parent, socket, seen=()):
        """A place on a component; raises KeyError if it isn't there."""
        base = place(parent, seen)
        if not socket or socket == "None":
            return base
        mesh = components[parent]["StaticMesh"]
        if mesh not in sockets:
            sockets[mesh] = _mesh_sockets(mesh, root)
        return base @ sockets[mesh][socket]

    size, found = NO_SIZE, []
    try:
        for slot in slots:
            kind = slot["SlotTemplate"].rpartition("/")[2]
            size = _BODY_SIZES.get(kind, size)
            where = str(slot.get("PositionType")).rpartition(":")[2]
            if kind in _SLOT_KINDS and where in ("Socket", "SceneComponent"):
                found.append((_SLOT_KINDS[kind], at(
                    slot.get("TargetName"), slot.get("SocketName")
                    if where == "Socket" else None), kind != "ResourceSlot"))
        for name, part in components.items():
            kind = str(part.get("ChildSlotClass") or "").rpartition("/")[2]
            size = _BODY_SIZES.get(kind, size)
            if kind in _SLOT_KINDS and "body" not in name.casefold():
                found.append((_SLOT_KINDS[kind], place(name),
                              kind != "ResourceSlot"))
    except KeyError:
        return None
    # Slots that are made tiny are hidden ones.
    found = [entry for entry in found
             if np.linalg.norm(entry[1][:3, :3], axis=0).min() > 1e-3]
    if not found:
        return None
    mesh = components[main]["StaticMesh"]
    try:
        load_mesh_triangles(mesh, root)
    except (OSError, ValueError):
        return None                     # It can't be shown.
    # Slots can't be resized, so they would no longer fit a resized model.
    if size != NO_SIZE and abs(fit_model(
            *_mesh_bounds(_game_model_file(mesh, root)), size)["scale"]
            - 1) > .15:
        size = NO_SIZE
    found.sort(key=lambda entry: entry[0] == CABLE_PLUG)
    back = np.linalg.inv(place(main))
    connectors = []
    for number, (kind, where, _power) in enumerate(found, 1):
        here = back @ where
        turn = here[:3, :3] / np.linalg.norm(here[:3, :3], axis=0)
        connectors.append(
            [round(float(v), 4) + 0.0 for v in (*here[:3, 3],
                                                *rotation_angles(turn))]
            + [str(number), kind])
    powered = [str(number) for number, entry in enumerate(found, 1)
               if entry[2]] + ([POWER_BASE] if size != NO_SIZE else [])
    return {"mesh": mesh, "size": size,
            "connectors": connectors, "powered": powered}


def slot_triangles(io_type: str, slot_types=None, root=None):
    """What a slot looks like on an item, as triangles around its own spot."""
    import numpy as np
    own = next((entry for entry in slot_types or ()
                if str(entry.get("id")) == str(io_type)), None)
    if own is not None:
        corners, faces = [], []
        for line in slot_mesh_obj(own).splitlines():
            kind, *words = line.split()
            if kind == "v":
                corners.append([float(word) for word in words])
            elif kind == "f":
                face = [int(word.partition("/")[0]) - 1 for word in words]
                faces += [(face[0], face[n], face[n + 1])
                          for n in range(1, len(face) - 1)]
        return (np.array(corners) * (1, -1, 1))[np.array(faces)]
    return _game_slot_triangles(io_type, root)


@functools.lru_cache(maxsize=None)
def _game_slot_triangles(io_type: str, root):
    import numpy as np
    ref = IO_SLOT_TYPES[io_type]["slot_class"]
    components, _slots = _blueprint_components(
        f"{ref}/{ref.rpartition('/')[2]}", root)
    shapes = []
    for name, part in components.items():
        if part.get("StaticMesh") and part.get("bVisible") != "False" \
                and part.get("bHiddenInGame") != "True":
            where = _placed(part)
            model = load_mesh_triangles(part["StaticMesh"], root)
            shapes.append(model @ where[:3, :3].T + where[:3, 3])
    if not shapes:
        raise OSError(f"The {io_type} slot has no model.")
    return np.concatenate(shapes)


def _slot_spot_parts(plan: dict) -> list[dict]:
    """A slot's spots as parts inside each other, which is how the game reads
    them: only parts whose name starts with "subslot" count, and each one is
    a size smaller than the one it is in.
    """
    places = {spot["name"]: spot["location"] for spot in plan["components"]}
    parts = []

    def add(node: dict, inside: str | None, at) -> None:
        subs = node["subs"] or [None] * len(node["slots"])
        for name, below in zip(node["slots"], subs):
            if name is None:
                continue
            place = places[name]
            parts.append({
                "name": name,
                "class": "/Script/Engine/SceneComponent",
                "variable": True,
                **({"inside": inside} if inside
                   else {"parent": "Root", "native": True}),
                "props": [{"name": "RelativeLocation", "type": "vector",
                           "value": [a - b for a, b in zip(place, at)]}]})
            if below:
                add(below, name, place)

    add(plan["tree"], None, (0.0, 0.0, 0.0))
    return parts


def _add_slot_visual(workspace_path, blueprint_path, package: str, name: str,
                     root: str | Path | None = None,
                     entry: dict | None = None) -> None:
    """Give a built slot blueprint its pad and the places items fit on it."""
    import tempfile
    mesh_path = f"{package}/{name}Mesh/{name}Mesh"
    plan = slot_fit_plan(entry) if entry is not None else None
    parts = [{
        "name": "Visible Mesh",
        "class": "/Script/Engine/StaticMeshComponent",
        "parent": "Root",
        "native": True,
        "props": [
            {"name": "StaticMesh", "type": "object", "class": "StaticMesh",
             "value": mesh_path},
            {"name": "RelativeLocation", "type": "vector",
             "value": [0.0, 0.0, 0.0]},
            {"name": "BodyInstance", "type": "no_collision", "value": True},
        ]},
        {
        # What the cursor hits. Without it nothing can be put on the slot, so
        # every slot of the game has one: as wide as the slot, and this high.
        "name": "Collision",
        "class": "/Script/Engine/BoxComponent",
        "parent": "Root",
        "native": True,
        "props": [
            {"name": "RelativeLocation", "type": "vector",
             "value": [0.0, 0.0, 28.0]},
            {"name": "RelativeScale3D", "type": "vector",
             "value": [*_slot_touch_scale(entry), 30.0 / 32]},
        ]}]
    parts += _slot_spot_parts(plan) if plan else []

    def ask(command, data):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as handle:
            json.dump(data, handle)
            data_file = Path(handle.name)
        try:
            return _aoytrade_json(command, blueprint_path, data_file,
                                  timeout=300)
        finally:
            data_file.unlink(missing_ok=True)

    ask("bp-add-components", {"components": parts})
    if plan is not None:
        ask("bp-slot-tree", {"slot_tier": plan["slot_tier"],
                             "allowed": plan["allowed"],
                             "blocked_tag": slot_block_tag(entry.get("id")),
                             "own_tag": OWN_SLOTS_TAG,
                             "tree": plan["tree"]})
    try:
        fill_mesh_materials(workspace_path, mesh_path, root=root)
    except (OSError, ValueError):
        pass


def _item_slots(package: str, spec: dict) -> list[dict]:
    """The slot files an item's base and IOs are made of, the base first.

    ``game`` is the slot that carries power. Everything that no Link node links
    uses a version without.
    """
    linked = spec.get("power_links") or ()
    connectors = _connector_slot_specs("", spec.get("connectors"),
                                       spec.get("slot_types"))
    own = {str(slot["slot_class"]): str(slot.get("id"))
           for slot in spec.get("slot_types") or [] if slot.get("slot_class")}
    wanted = [(ITEM_SIZES[_item_size(spec.get("size"))][2],
               not connectors or POWER_BASE in linked, CABLE_NORMAL)]
    for _point, _rotation, io_id, io_type, cable in connectors:
        wanted.append((io_slot_class(io_type, spec.get("slot_types")),
                       io_type == CABLE_PLUG or io_id in linked, cable))
    return [{"game": game, "drawn": own.get(game), "powered": powered,
             "cable": cable,
             "class": f"{package}/AOYPlug_{cable}" if cable != CABLE_NORMAL
             else game if powered
             else _off_slot_class(package, game, game in own)}
            for game, powered, cable in wanted]


def _add_item_body(blueprint: Path, package: str, class_name: str, spec: dict,
                   root: str | Path | None = None) -> None:
    """Give a cooked item its model, the base it stands on and its cable plugs.

    The cooked files are changed because the kit lacks most of the game's
    assets, and Unreal can't open files changed by hand before cooking.
    """
    import tempfile

    def ask(command, *words, **data):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as handle:
            json.dump(data, handle)
            data_file = Path(handle.name)
        try:
            return _aoytrade_json(command, blueprint, *words, data_file,
                                  timeout=300)
        finally:
            data_file.unlink(missing_ok=True)

    size = _item_size(spec.get("size"))
    own = bool(spec.get("mesh_source"))
    mesh = (f"{package}/{class_name}Mesh/{class_name}Mesh" if own
            else str(spec.get("mesh_object") or ""))
    scale, offset = 1.0, [0.0, 0.0, 0.0]
    if mesh:
        model = (blueprint.with_name(f"{class_name}Mesh.uasset") if own
                 else _game_model_file(mesh, root))
        fit = fit_model(*(spec.get("mesh_bounds") or _mesh_bounds(model)),
                        model_size(spec))
        scale, offset = fit["scale"], fit["offset"]
        props = [
            {"name": "StaticMesh", "type": "object", "class": "StaticMesh",
             "value": mesh},
            {"name": "RelativeLocation", "type": "vector", "value": offset},
            {"name": "RelativeScale3D", "type": "vector", "value": [scale] * 3},
            {"name": "BodyInstance", "type": "no_collision", "value": True},
        ]
        if spec.get("surface_source"):
            wrapped = f"{class_name}SurfaceMat"
            props.append({"name": "OverrideMaterials", "type": "materials",
                          "mesh_file": str(model),
                          "value": f"{package}/{wrapped}/{wrapped}"})
        ask("bp-add-components", components=[{
            "name": "Model", "class": "/Script/Engine/StaticMeshComponent",
            "props": props}])

    base, *made_of = _item_slots(package, spec)
    slots = [{"name": ITEM_BASE, "slot_class": base["class"],
              "location": [0, 0, 0], "rotation": [0, 0, 180],
              "variable": True, "hidden": size == NO_SIZE}]
    slot_types = spec.get("slot_types") or []
    for index, (point, rotation, io_id, _type, _cable) in enumerate(
            _connector_slot_specs(
                spec.get("mesh_source") or mesh, spec.get("connectors"),
                slot_types)):
        slot_class = made_of[index]["class"]
        drawn = made_of[index]["drawn"]
        slots.append({
            "name": _io_slot_name(io_id, index),
            "slot_class": slot_class,
            **({"refuse_list": _slot_list_name(slot_class)} if drawn else {}),
            "variable": True,
            "location": [v * scale + o for v, o in zip(point, offset)],
            "rotation": list(rotation)})
    ask("bp-add-child-slots", parent="Root", slots=slots)
    # The game asks every item for its base through this function.
    ask("bp-add-function", "GetBodySlotLegacy", return_slot=ITEM_BASE)


def build_kit_item(workspace_path, class_name: str, spec: dict,
                   root: str | Path | None = None,
                   timeout: int = 300) -> dict:
    """Create a custom item as real PhysicalItem/ItemType blueprints.

    The assets are built in the Astroneer ModdingKit (which owns the game's
    ``PhysicalItem``/``ItemType`` classes), cooked, and staged into the mod
    package under ``Astro/Content/Mods/AOY/<mod>/``.
    """
    import tempfile
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    mod_name = str(metafile.get("mod_name") or "Mod")
    package_folder = str(metafile.get("package_folder") or "")
    if not package_folder:
        raise FileNotFoundError("The mod has no package folder yet.")
    package = _kit_package_path(mod_name)
    project = _resolve_project(aoy_kit_project(root))
    editor = _resolve_editor(None)

    spec = {**spec, **catalog_spot(spec)}
    if spec.get("mesh_object") and not spec.get("mesh_source"):
        # The kit may not have this model, so Unreal is told how big it is.
        spec = {**spec, "mesh_bounds": _mesh_bounds(
            _game_model_file(spec["mesh_object"], root))}

    temp_root = Path(tempfile.mkdtemp(prefix="aoy-kit-"))
    script = temp_root / "build_item.py"
    result_file = temp_root / "result.json"
    behind = badge_colors(spec)[1]
    if behind not in ("", "#ffffff"):
        tile = temp_root / "badge.png"
        _badge_tile(tile, behind)
        spec = {**spec, "badge_source": tile.as_posix()}
    drawings = {str(entry.get("id")): entry
                for entry in spec.get("slot_types") or []}
    slot_builds: list[dict] = []
    slot_entries: dict[str, dict] = {}
    off_slots: dict[str, str] = {}
    made_slots = _item_slots(package, spec)
    cables = sorted({made["cable"] for made in made_slots} - {CABLE_NORMAL})
    for made in made_slots:
        slot_name = made["class"].rsplit("/", 1)[-1]
        if made["drawn"] is None:
            if not made["powered"]:
                off_slots[slot_name] = made["game"]
            continue
        if slot_name in slot_entries:
            continue
        entry = slot_entries[slot_name] = drawings[made["drawn"]]
        slot_mesh = temp_root / f"{slot_name}Mesh.obj"
        slot_mesh.write_text(slot_mesh_obj(entry), encoding="utf-8")
        slot_builds.append({"name": slot_name, "off": not made["powered"],
                            "mesh_source": slot_mesh.as_posix()})
    spec = {**spec, "slot_builds": slot_builds, "off_slots": [
        {"name": name, "parent": KIT_STAND_INS.get(game, game)}
        for name, game in off_slots.items()],
        "cables": cables}
    try:
        script.write_text(_kit_item_script(package, class_name, spec,
                                           result_file.as_posix()),
                          encoding="utf-8")
        run = _run_in_unreal(editor, project, script, timeout)
        if not result_file.is_file():
            detail = (run.stdout or "").strip().splitlines()
            message = detail[-1] if detail else f"exit code {run.returncode}"
            raise OSError(f"ModdingKit item build failed: {message}")
        result = json.loads(result_file.read_text(encoding="utf-8"))
        problems = [entry for entry in result.get("trace") or []
                    if not entry.endswith("=True") and not entry.endswith("=False")]
        if problems:
            print("kit trace:", problems)
        if not result.get("ok"):
            raise OSError(f"ModdingKit item build failed: {result.get('error')}")
        rel = package[len("/Game/"):]
        slot_names = [name for build in slot_builds
                      for name in (build["name"], build["name"] + "Mesh",
                                   _slot_list_name(build["name"]))]
        slot_names += off_slots
        slot_names += [f"{kind}_{meters}" for meters in cables
                       for kind in ("AOYPlug", "AOYCable")]
        cooked_root = _cook_kit_item(
            project, package, class_name,
            [str(entry.get("class_name") or entry.get("id") or "")
             for entry in read_item_plan(workspace, root)["items"]],
            temp_root / "cooked", timeout, extra_names=slot_names)
        cooked = sorted(p for p in cooked_root.glob("*") if p.is_file()) \
            if cooked_root.is_dir() else []
        if not cooked:
            raise OSError("ModdingKit cooked no files for the custom item.")

        for name, game in off_slots.items():
            if game in KIT_STAND_INS:
                _aoytrade_json("rename-refs", cooked_root / f"{name}.uasset",
                               KIT_STAND_INS[game].rsplit("/", 1)[-1],
                               game.rsplit("/", 1)[-1])
        for meters in cables:
            _aoytrade_json("rename-refs",
                           cooked_root / f"AOYCable_{meters}.uasset",
                           CABLE_STAND_IN, CABLE_GAME.rsplit("/", 1)[-1],
                           CABLE_GAME.rsplit("/", 1)[0] + "/")
        _apply_item_look(cooked_root / f"{class_name}_IT.uasset", spec)
        _add_item_body(cooked_root / f"{class_name}_BP.uasset", package,
                       class_name, spec, root)

        dest_rel = f"Astro/Content/{rel}"
        dest_dir = mod_game_asset(workspace, dest_rel + "/" + cooked[0].name,
                                  root).parent
        dest_dir.mkdir(parents=True, exist_ok=True)
        staged = []
        for source in cooked:
            target = dest_dir / source.name
            shutil.copy2(source, target)
            staged.append(str(target))
        for build in slot_builds:
            slot_bp = dest_dir / f"{build['name']}.uasset"
            if slot_bp.is_file():
                _add_slot_visual(workspace, slot_bp, package, build["name"],
                                 root, entry=slot_entries.get(build["name"]))
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    return {
        "package": package,
        "package_folder": dest_rel,
        "it_ref": f"{package}/{class_name}_IT",
        "bp_ref": f"{package}/{class_name}_BP",
        "it_rel": f"{dest_rel}/{class_name}_IT.uasset",
        "bp_rel": f"{dest_rel}/{class_name}_BP.uasset",
        "files": staged,
    }


LOGIC_FUNCTION = "AOY_OnUse"
TICK_FUNCTION = "ReceiveTick"

# Breakfast-readable names used in validation messages.
NODE_TITLES = {
    "event": "On Use / On Tick",
    "if": "If",
    "destroy": "Destroy Item",
    "toggle": "Toggle",
    "lock": "Lock",
    "call": "Call",
    "constant": "Value",
    "int": "Value",
    "math": "Math",
    "bool": "Logic",
    "cmp": "Compare",
    "io": "IO",
    "input_io": "IO",       # The two nodes that became one, in older saves.
    "output_io": "IO",
    "and": "And",
    "or": "Or",
    "not": "Not",
    "setvar": "Set Variable",
    "getvar": "Get Variable",
    "timer": "Timer",
    "setattr": "Change Attribute",
    "list_count": "Count Items",
    "list_item": "Item in List",
    "board": "Link",
}

CHANGE_ATTRIBUTES = ("title", "description", "subtitle")

PORT_TITLES = {
    "exec": "the arrow pin",
    "cond": "its Check pin. Plug in something true/false, like a Compare",
    "true": "its True or False pin",
    "amount": "its Amount pin. Plug in a Value set to a number",
    "value": "its Value pin. Plug in a number or true/false value",
    "every": "its Every pin. Plug in a number of seconds",
    "number": "its Number pin. Plug in a Number value",
    "item": "its Item pin. Plug in an Item value",
    "list": "its List pin. Plug in the List from a storage IO node",
    "mode": "its Mode pin. Plug in 1 to give power or 2 to take power",
    "a": "pin A",
    "b": "pin B",
}

MAX_VARIABLE_NAME = 32
VARIABLE_TYPES = ("number", "bool")


def _variable_property(raw_name, title: str) -> str:
    """The saved property name for a logic variable.

    Names ignore case, and anything that isn't a letter or digit becomes
    ``_<hex>`` so two names never become the same property.
    """
    name = str(raw_name or "").strip()
    if not name:
        raise ValueError(
            f"The {title} node needs a variable name. Type one in its Name "
            "box.")
    if len(name) > MAX_VARIABLE_NAME:
        raise ValueError(
            f"That variable name is too long. Keep it to "
            f"{MAX_VARIABLE_NAME} characters or fewer.")
    encoded = "".join(
        character if character.isascii() and character.isalnum()
        else f"_{ord(character):x}"
        for character in name.lower())
    return "AOYVar_" + encoded


# Every key On Use can wait for: the game's name for it, and what to call it.
LOGIC_KEYS = {
    **{letter: letter for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{f"F{number}": f"F{number}" for number in range(1, 13)},
    **{name: str(number) for number, name in enumerate((
        "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
        "Eight", "Nine"))},
    **{f"NumPad{name}": f"Num {number}" for number, name in enumerate((
        "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
        "Eight", "Nine"))},
    "Multiply": "Num *", "Add": "Num +", "Subtract": "Num -",
    "Decimal": "Num .", "Divide": "Num /",
    "SpaceBar": "Space", "Enter": "Enter", "Escape": "Esc", "Tab": "Tab",
    "BackSpace": "Backspace", "CapsLock": "Caps Lock",
    "LeftShift": "Left Shift", "RightShift": "Right Shift",
    "LeftControl": "Left Ctrl", "RightControl": "Right Ctrl",
    "LeftAlt": "Left Alt", "RightAlt": "Right Alt",
    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
    "Home": "Home", "End": "End", "PageUp": "Page Up",
    "PageDown": "Page Down", "Insert": "Insert", "Delete": "Delete",
    "Pause": "Pause", "ScrollLock": "Scroll Lock", "NumLock": "Num Lock",
    "Semicolon": ";", "Equals": "=", "Comma": ",", "Hyphen": "-",
    "Period": ".", "Slash": "/", "Tilde": "~", "LeftBracket": "[",
    "Backslash": "\\", "RightBracket": "]", "Apostrophe": "'",
    "LeftMouseButton": "Left Mouse", "RightMouseButton": "Right Mouse",
    "MiddleMouseButton": "Middle Mouse", "ThumbMouseButton": "Mouse 4",
    "ThumbMouseButton2": "Mouse 5", "MouseScrollUp": "Scroll Up",
    "MouseScrollDown": "Scroll Down",
}
KEYS_WITHOUT_PICTURE = {"Pause", "ScrollLock", "Period", "Tilde",
                        "ThumbMouseButton", "ThumbMouseButton2"}
USE_KEY = "F"               # What the game uses for USE.


def _logic_event_type(node: dict) -> str:
    """Which event a kind='event' node starts: 'use' or 'tick'."""
    value = str(node.get("event") or node.get("event_type") or "use")
    return "tick" if value.strip().lower() == "tick" else "use"


# Limits of the number types Blueprints store.
MAX_LOGIC_INT = 2 ** 31
MAX_LOGIC_FLOAT = 3.4e38
MAX_LOGIC_DEPTH = 32       # nested Ifs
MAX_VALUE_DEPTH = 64       # chained value nodes


NUMBER_TYPE = "number"
NUMBER_TYPES = ("number", "int", "float")
CABLE_PLUG = "cable_plug"
POWER_OUTPUTS = ("generated", "consumed", "stored")
STORAGE_ACTIONS = ("remove", "add", "modify", "replace")


def _is_number_type(kind) -> bool:
    return str(kind) in NUMBER_TYPES


def _is_storage_io(io_type) -> bool:
    """Every IO except a cable plug is an item storage slot."""
    return str(io_type or CABLE_PLUG).lower() not in (CABLE_PLUG, "power_io", "")


def _logic_number(raw: str, kind: str) -> int | float:
    """Parse a typed number, rejecting ones the game cannot store."""
    value = float(raw) if kind == "float" else int(raw)
    if kind == "float":
        usable = abs(value) <= MAX_LOGIC_FLOAT       # also False for nan
    else:
        usable = -MAX_LOGIC_INT <= value < MAX_LOGIC_INT
    if not usable:
        raise ValueError(f"{raw} is not a usable number.")
    return value


def _prompt_switch(choices: list) -> list:
    """Tick ops that show the first prompt whose conditions are all true.

    The one after the last choice shows while none is. A prompt is only sent
    to the game when it changes; ``AOYShown<n>`` remembers which one is up.
    """
    def both(first, second):
        return {"bool": "and", "a": first, "b": second, "type": "bool"}

    def negate(value):
        return {"bool": "not", "a": value, "type": "bool"}

    def flag(number):
        return {"toggled": f"AOYShown{number}", "type": "bool"}

    ops, earlier = [], []
    for number, tests in enumerate([*choices, []]):
        wanted = negate(flag(number))
        for test in [*tests, *earlier]:
            wanted = both(wanted, test)
        ops.append({"if": wanted, "then": [{"prompt": number}] + [
            {"set": f"AOYShown{other}",
             "value": {"const": other == number, "type": "bool"}}
            for other in range(len(choices) + 1)]})
        if tests:
            together = tests[0]
            for test in tests[1:]:
                together = both(together, test)
            earlier.append(negate(together))
    return ops


# What a Link node calls the slot its own item is sitting on.
POWER_BASE = "base"
BOARD_SMALLEST = 2


def _item_ios(connectors) -> list[dict]:
    """An item's IOs by number: [{"id", "type"}]."""
    ios = []
    for item in connectors or []:
        try:
            io_id = str(item[6]).strip() if len(item) > 6 else ""
        except (TypeError, IndexError):
            continue
        if not io_id:
            continue
        io_type = (str(item[7]) if len(item) > 7
                   and isinstance(item[7], str) else "")
        if not io_type or io_type in ("take", "output"):
            io_type = CABLE_PLUG
        ios.append({"id": io_id, "type": io_type})
    return ios


def power_links(graph: dict | None, ios) -> set[str]:
    """The IOs that carry power: what the Link nodes link, and IO nodes' plugs.

    Everything else on an item is disconnected. An item is one point on the
    game's power network, so all that is linked on it is one group.
    """
    nodes = (graph or {}).get("nodes") or []
    types = {str(io["id"]): str(io.get("type") or CABLE_PLUG) for io in ios}
    used = {io_id for io_id in (
        str(node.get("io_id") or "").strip() for node in nodes
        if node.get("kind") in ("io", "input_io", "output_io"))
        if io_id in types and not _is_storage_io(types[io_id])}
    groups: list[set[str]] = []
    for node in nodes:
        if node.get("kind") != "board":
            continue
        if str(node.get("board_type") or "power") != "power":
            raise ValueError("Storage Links don't work yet. Set the Link node "
                             "to Power.")
        picks = [str(io_id or "").strip() for io_id in node.get("ios") or []]
        if "" in picks:
            raise ValueError("A Link node has an empty box. Pick an IO in it, or "
                             "press - to remove it.")
        if len(picks) < BOARD_SMALLEST:
            raise ValueError("A Link node needs at least two IOs to link.")
        for io_id in picks:
            if picks.count(io_id) > 1:
                raise ValueError("A Link node has the same IO picked twice.")
            if io_id != POWER_BASE and io_id not in types:
                raise ValueError(
                    f"A Link node is set to IO {io_id}, but this item has no IO "
                    "with that ID. Add one in the Model tab or pick a "
                    "different IO.")
        group = set(picks)
        for other in [other for other in groups if other & group]:
            groups.remove(other)
            group |= other
        groups.append(group)
    if len(groups) > 1:
        raise ValueError(
            "An item can only have one group of linked power, so all of it "
            "has to be on one Link node.")
    linked = groups[0] if groups else set()
    alone = sorted(used - linked)
    if linked and alone:
        raise ValueError(
            f"IO {alone[0]} is used by an IO node, so it shares this item's "
            "power with the Link node. Pick it on the Link node too.")
    return linked | used


def logic_edges(graph: dict) -> list:
    """The graph's wires, with those from older versions brought up to date.

    An If once had arrow pins, then a single Any input; both are its
    True input now. Several Ifs could share one value pin, where the topmost
    true one won: they become a chain through their False inputs.
    """
    nodes = {int(n["id"]): n for n in graph.get("nodes") or []}

    def is_if(node_id):
        return nodes.get(node_id, {}).get("kind") == "if"

    edges = []
    for edge in graph.get("edges") or []:
        start, end = list(edge["from"]), list(edge["to"])
        if is_if(start[0]) and start[1] == "exec":
            start[1] = "any"
        if is_if(end[0]) and end[1] in ("exec", "any"):
            end[1] = "true"
        edges.append({"from": start, "to": end})

    def is_arrow(ref, seen=()):
        if not is_if(ref[0]):
            return ref[1] == "exec"
        return ref[0] not in seen and any(
            is_arrow(edge["from"], (*seen, ref[0])) for edge in edges
            if edge["to"][0] == ref[0] and edge["to"][1] != "cond")

    pins = {}
    for edge in edges:
        pins.setdefault(tuple(edge["to"]), []).append(edge)
    for shared in pins.values():
        if len(shared) < 2 or not all(
                is_if(edge["from"][0]) and not is_arrow(edge["from"])
                and (edge["from"][0], "false") not in pins
                for edge in shared):
            continue
        shared.sort(key=lambda edge: (
            float(nodes[edge["from"][0]].get("y") or 0),
            float(nodes[edge["from"][0]].get("x") or 0), edge["from"][0]))
        for above, below in zip(shared, shared[1:]):
            below["to"] = [above["from"][0], "false"]
    return edges


def compile_logic_graph(graph: dict, io_ids=None, io_types=None) -> dict:
    """Compile the node graph into the body JSON AOYTrade understands.

    Returns ``{"ops": [...], "tick_ops": [...], "prompt": ...}``: ``ops`` is
    the bytecode chain for the On Use event and ``tick_ops`` for the On Tick
    event. ``prompt`` replaces the game's USE prompt, or is None to keep it.
    ``switches_on`` names the Toggles that start on.
    An On Use with its own key is checked for on every tick instead.
    ``io_ids`` lists the item's IO numbers. When supplied, IO logic nodes must
    point at one of them.
    """
    nodes = {int(n["id"]): n for n in graph.get("nodes") or []}
    edges = logic_edges(graph)
    validate_io = io_ids is not None or io_types is not None
    known_ios: dict[str, str] = {}
    if isinstance(io_types, dict):
        for key, value in io_types.items():
            known_ios[str(key).strip()] = str(value or CABLE_PLUG)
    entries = list(io_ids or ()) + (
        list(io_types) if io_types is not None
        and not isinstance(io_types, dict) else [])
    for value in entries:
        if isinstance(value, dict):
            io_id = str(value.get("id") or "").strip()
            if io_id:
                known_ios[io_id] = str(value.get("type") or CABLE_PLUG)
        else:
            text = str(value).strip()
            if text and text not in known_ios:
                known_ios[text] = CABLE_PLUG
    io_ids = set(known_ios)

    def io_type_of(io_id) -> str:
        return str(known_ios.get(str(io_id).strip(), CABLE_PLUG))

    def title_of(node):
        return NODE_TITLES.get(str(node.get("kind")), str(node.get("kind")))

    def check_io(node):
        if not validate_io:
            return
        io_id = str(node.get("io_id") or "").strip()
        if not io_id or io_id not in io_ids:
            if not io_id:
                raise ValueError(
                    f"The {title_of(node)} node needs an IO picked in its box.")
            raise ValueError(
                f"The {title_of(node)} node is set to IO {io_id}, but this "
                f"item has no IO with that ID. Add one in the Model tab or "
                "pick a different IO.")

    variable_types: dict[str, str] = {}

    def variable_info(node):
        """A variable node's property name, type and typed-in name."""
        title = title_of(node)
        name = str(node.get("var_name") or "").strip()
        prop = _variable_property(name, title)
        var_type = str(node.get("var_type") or NUMBER_TYPE).strip().lower()
        if var_type in ("float", "int"):
            var_type = NUMBER_TYPE
        if var_type not in VARIABLE_TYPES:
            raise ValueError(
                f"The {title} node's variable '{name}' has an unknown type. "
                "Pick Number or True/False.")
        earlier = variable_types.get(prop)
        if earlier is not None and earlier != var_type:
            raise ValueError(
                f"The variable '{name}' is used as both a number and a "
                "true/false value. Give every Set Variable and Get Variable "
                "node with that name the same type.")
        variable_types[prop] = var_type
        return prop, var_type, name

    def plugged_in(node_id, port):
        return any(edge["to"] == [node_id, port] for edge in edges)

    def source_of(node_id, port):
        found = [edge["from"] for edge in edges
                 if edge["to"] == [node_id, port]]
        if len(found) > 1:
            raise ValueError(
                "Several wires go into one value pin. Use an If to choose "
                "between two values.")
        if found:
            return found[0]
        raise ValueError(
            f"The {title_of(nodes.get(node_id, {}))} node has nothing "
            f"connected to {PORT_TITLES.get(port, port)}.")

    def _constant(node):
        kind = str(node.get("const_type") or NUMBER_TYPE).lower()
        raw = node.get("const_value", "")
        text = str(raw).strip()
        try:
            if kind in ("number", "int", "float"):
                number = _logic_number(text or "0", "float")
                if kind == "int" and number == int(number):
                    number = int(number)
                return {"const": number, "type": NUMBER_TYPE}
            if kind == "bool":
                return {"const": text.lower() in ("true", "1", "yes", "on"),
                        "type": "bool"}
            if kind == "key":
                return {"const": text, "type": "key"}
            if kind == "item":
                if not text.startswith("/Game/"):
                    raise ValueError("Pick a game item for the Item value.")
                return {"item": text, "type": "item"}
            return {"const": str(raw), "type": "str"}
        except ValueError as exc:
            raise ValueError(
                f"A Value node has an invalid {kind} "
                "value. Type a plain number, or switch its type to Text."
            ) from exc

    open_values: list = []

    def value_expr(ref):
        """Compile a value node, refusing wires that loop back on it."""
        if ref[0] in open_values:
            raise ValueError(
                "Some value nodes are wired in a loop. Remove one of the "
                "wires between them.")
        if len(open_values) >= MAX_VALUE_DEPTH:
            raise ValueError("Too many value nodes are chained together.")
        open_values.append(ref[0])
        try:
            return node_value(ref)
        finally:
            open_values.pop()

    def input_value(node_id, port):
        return value_expr(source_of(node_id, port))

    def picked_value(node_id):
        """What an If passes on: its True or its False input."""
        sides = [input_value(node_id, side) if plugged_in(node_id, side)
                 else None for side in ("true", "false")]
        if sides == [None, None]:
            source_of(node_id, "true")          # Explains what is missing.
        types = {side["type"] for side in sides if side}
        if "key" in types:
            raise ValueError(
                "On Use's key is fixed when the item is built, so it "
                "can't go through an If. Plug the Key straight in.")
        if types & {"list", "item"}:
            raise ValueError(
                "An If can only pass numbers, true/false values or text. "
                "Plug List and Item values straight into the node that "
                "needs them.")
        if types and types <= set(NUMBER_TYPES):
            # Every number is the same kind of cable.
            sides = [side if side is None or side["type"] == NUMBER_TYPE
                     else {"math": "multiply", "a": side, "type": NUMBER_TYPE,
                           "b": {"const": 1.0, "type": NUMBER_TYPE}}
                     for side in sides]
            types = {NUMBER_TYPE}
        if len(types) > 1:
            raise ValueError(
                "An If needs the same kind of value on its True and False "
                "pins, like two numbers or two texts.")
        kind = types.pop()
        empty = {"const": {"number": 0.0, "bool": False}.get(kind, ""),
                 "type": kind}
        return {"only_if": if_condition(node_id), "a": sides[0] or empty,
                "else": sides[1] or empty, "type": kind}

    def node_value(ref):
        node_id, _port = ref
        node = nodes[node_id]
        kind = node["kind"]
        if kind == "event":
            if _logic_event_type(node) == "tick" and str(_port) == "dt":
                return {"dt": True, "type": NUMBER_TYPE}
            raise ValueError(
                "The On Tick node only gives a value through its 'Seconds "
                "since last frame' (dt) pin, and On Use gives no values.")
        if str(_port) == "exec":
            raise ValueError(
                "An arrow is plugged into a value pin through an If. "
                "Arrows can only lead to other arrow pins.")
        if kind == "constant":
            return _constant(node)
        if kind == "if":
            return picked_value(node_id)
        if kind in ("io", "input_io"):
            check_io(node)
            io_id = str(node.get("io_id") or "").strip()
            port_name = str(_port)
            if _is_storage_io(io_type_of(io_id)):
                if port_name == "list":
                    return {"storage_list": io_id, "type": "list"}
                raise ValueError(
                    "This IO is a storage slot, so its IO node gives the "
                    "List of items on it. Pick a cable plug IO to read "
                    "power.")
            if port_name in POWER_OUTPUTS:
                return {"power_total": port_name, "type": NUMBER_TYPE}
            if port_name != "value":
                raise ValueError(
                    "A cable plug IO node gives the power available on its "
                    "'Power available' pin, and the power generated, "
                    "consumed and stored on its other number pins.")
            return {"io_input": io_id, "type": NUMBER_TYPE}
        if kind in ("toggle", "lock"):
            return {"toggled": f"AOYToggle{node_id}", "type": "bool"}
        if kind == "getvar":
            prop, var_type, _name = variable_info(node)
            return {"var": prop, "type": var_type}
        if kind == "list_count":
            items = input_value(node_id, "list")
            if items["type"] != "list":
                raise ValueError(
                    "The Count Items node needs a List on its List pin. "
                    "Plug in the List from a storage IO node.")
            return {"list_count": items, "type": NUMBER_TYPE}
        if kind == "list_item":
            items = input_value(node_id, "list")
            if items["type"] != "list":
                raise ValueError(
                    "The Item in List node needs a List on its List pin. "
                    "Plug in the List from a storage IO node.")
            position = input_value(node_id, "number")
            if not _is_number_type(position["type"]):
                raise ValueError(
                    "The Item in List node needs a number on its Number pin "
                    "for the position (0 is the first item).")
            return {"list_item": items, "at": position, "type": "item"}
        if kind == "int":
            return {"const": int(node.get("int_value", 1)),
                    "type": NUMBER_TYPE}
        if kind == "math":
            left = input_value(node_id, "a")
            right = input_value(node_id, "b")
            types = {left["type"], right["type"]}
            if not types <= set(NUMBER_TYPES):
                raise ValueError(
                    "A Math node needs two numbers. Check what is plugged "
                    "into its A and B pins.")
            op = str(node.get("op") or "add")
            if op not in ("add", "subtract", "multiply", "divide"):
                raise ValueError("A Math node has an unknown operation.")
            return {"math": op, "a": left, "b": right,
                    "type": NUMBER_TYPE}
        if kind == "bool":
            op = str(node.get("op") or "and")
            first = input_value(node_id, "a")
            if first["type"] != "bool":
                raise ValueError(
                    "A Logic node needs true/false values. Plug a Compare "
                    "node (or a true/false Value) into its A pin.")
            if op == "not":
                return {"bool": "not", "a": first, "type": "bool"}
            second = input_value(node_id, "b")
            if second["type"] != "bool":
                raise ValueError(
                    "A Logic node needs true/false values. Plug a Compare "
                    "node (or a true/false Value) into its B pin.")
            if op not in ("and", "or", "xor"):
                raise ValueError("A Logic node has an unknown operation.")
            return {"bool": op, "a": first, "b": second, "type": "bool"}
        if kind in ("and", "or"):
            first = input_value(node_id, "a")
            second = input_value(node_id, "b")
            if first["type"] != "bool" or second["type"] != "bool":
                raise ValueError(
                    "The And/Or node needs two true/false inputs.")
            return {"bool": kind, "a": first, "b": second, "type": "bool"}
        if kind == "not":
            first = input_value(node_id, "a")
            if first["type"] != "bool":
                raise ValueError("The Not node needs a true/false input.")
            return {"bool": "not", "a": first, "type": "bool"}
        if kind == "cmp":
            left = input_value(node_id, "a")
            right = input_value(node_id, "b")
            if {left["type"], right["type"]} <= set(NUMBER_TYPES):
                operand = NUMBER_TYPE
            elif left["type"] == right["type"] == "str":
                operand = "str"
            elif left["type"] == right["type"] == "bool":
                operand = "bool"
            elif left["type"] == right["type"] == "item":
                operand = "item"
            else:
                raise ValueError(
                    "A Compare node needs two values of the same kind: two "
                    "numbers, two true/false values, two texts or two "
                    "items.")
            op = str(node.get("op") or "gt")
            if op not in ("gt", "lt", "gte", "lte", "eq", "neq"):
                raise ValueError("A Compare node has an unknown operation.")
            if operand == "bool" and op not in ("eq", "neq"):
                raise ValueError(
                    "True/false comparisons can only use 'is the same as' "
                    "(==) or 'is different from' (!=).")
            if operand == "str" and op not in ("eq", "neq"):
                raise ValueError(
                    "Text comparisons can only use 'is the same as' (==) or "
                    "'is different from' (!=).")
            if operand == "item" and op not in ("eq", "neq"):
                raise ValueError(
                    "Item comparisons can only use 'is the same as' (==) or "
                    "'is different from' (!=).")
            return {"cmp": op, "a": left, "b": right,
                    "type": "bool", "operand": operand}
        raise ValueError(
            f"The {title_of(node)} node does not give a value, so it can't "
            "be plugged into a value pin. Use the arrow pins for "
            "actions instead.")

    def if_condition(node_id):
        condition = input_value(node_id, "cond")
        if condition["type"] != "bool":
            raise ValueError(
                "An If node needs a true/false value on its Check pin. "
                "Plug a Compare node into it.")
        return condition

    def io_amount(node_id, node):
        if (node.get("amount_value") is not None
                and not plugged_in(node_id, "amount")):
            # Older saves have the amount typed into the node.
            try:
                return {"const": _logic_number(
                    str(node["amount_value"]).strip() or "0", "float"),
                    "type": NUMBER_TYPE}
            except ValueError as exc:
                raise ValueError(
                    "An IO node has an invalid amount. Type a "
                    "plain number (for example 5 or 0.5).") from exc
        amount = input_value(node_id, "amount")
        if not _is_number_type(amount["type"]):
            raise ValueError(
                "An IO node needs a number on its Amount pin. Plug in a Value "
                "set to a number, or a Math node.")
        return amount

    def storage_action(node_id, node, io_id):
        """The storage IO node's action and the pins it needs."""
        action = str(node.get("io_action") or "remove").strip().lower()
        if action not in STORAGE_ACTIONS:
            raise ValueError(
                "The IO node's storage action must be Remove Item, Add "
                "Item, Modify Item or Replace Item.")
        spec: dict = {"io": io_id, "action": action}
        if action in ("add", "replace"):
            item = input_value(node_id, "item")
            if item["type"] != "item":
                raise ValueError(
                    "The IO node needs an Item on its Item pin for Add Item "
                    "and Replace Item.")
            spec["item"] = item
        if action in ("remove", "modify", "replace"):
            number = input_value(node_id, "number")
            if not _is_number_type(number["type"]):
                raise ValueError(
                    "The IO node needs a number on its Number pin for "
                    "Remove Item, Modify Item and Replace Item.")
            spec["number"] = number
        return {"storage_io": spec}

    keeps_power = (
        any(node.get("kind") == "toggle" and node.get("save_state") is not False
            for node in nodes.values())
        and any(node.get("kind") in ("io", "output_io")
                for node in nodes.values()))

    def next_exec(node_id):
        port = "any" if nodes[node_id]["kind"] == "if" else "exec"
        for edge in edges:
            if edge["from"] == [node_id, port]:
                return edge["to"]
        return None

    def exec_chain(ref, depth=0, visited=()):
        """Compile the actions from ``ref`` on; ``depth`` counts nested Ifs."""
        if depth > MAX_LOGIC_DEPTH:
            raise ValueError("Too many If nodes are nested inside each other.")
        ops = []
        visited = set(visited)
        while ref is not None:
            node_id = ref[0]
            if node_id in visited:
                raise ValueError(
                    "The arrow wires go in a loop. Remove one of them.")
            visited.add(node_id)
            step, stop = exec_step(ref, depth, visited)
            ops += step
            ref = None if stop else next_exec(node_id)
        return ops

    def exec_step(ref, depth, visited):
        """One action's ops, and whether the chain ends there."""
        node_id, pin = ref
        node = nodes[node_id]
        kind = node["kind"]
        if kind == "if":
            condition = if_condition(node_id)
            if pin == "false":
                condition = {"bool": "not", "a": condition, "type": "bool"}
            return [{"if": condition,
                     "then": exec_chain(next_exec(node_id), depth + 1,
                                         visited)}], True
        if kind == "destroy":
            return [{"destroy": True}], False
        if kind == "toggle":
            return [{"toggle": f"AOYToggle{node_id}"}], False
        if kind == "lock":
            locked = {"toggled": f"AOYToggle{node_id}", "type": "bool"}
            return [{"toggle": f"AOYToggle{node_id}"},
                    {"movable": {"bool": "not", "a": locked,
                                 "type": "bool"}}], False
        if kind == "setvar":
            prop, var_type, name = variable_info(node)
            value = input_value(node_id, "value")
            if var_type == NUMBER_TYPE:
                if not _is_number_type(value["type"]):
                    raise ValueError(
                        "The Set Variable node needs a number on its Value "
                        f"pin to match the number variable '{name}'.")
            elif value["type"] != "bool":
                raise ValueError(
                    "The Set Variable node needs a true/false value on its "
                    f"Value pin to match the true/false variable '{name}'.")
            return [{"set_var": prop, "type": var_type, "value": value}], False
        if kind == "setattr":
            attribute = str(node.get("attribute") or "title").strip().lower()
            if attribute not in CHANGE_ATTRIBUTES:
                raise ValueError(
                    "The Change Attribute node needs to pick Title, "
                    "Description or Subtitle in its dropdown.")
            text = "" if node.get("text") is None else str(node.get("text"))
            return [{"set_attr": attribute, "text": text}], False
        if kind in ("io", "output_io"):
            check_io(node)
            io_id = str(node.get("io_id") or "").strip()
            if _is_storage_io(io_type_of(io_id)):
                return [storage_action(node_id, node, io_id)], False
            power = {"amount": io_amount(node_id, node)}
            if plugged_in(node_id, "mode"):
                # The Mode pin takes a number: 1 gives power, 2 takes it,
                # anything else turns the IO off.
                mode = input_value(node_id, "mode")
                if not _is_number_type(mode["type"]):
                    raise ValueError(
                        "A cable plug IO node needs a number on its Mode "
                        "pin: 1 gives power, 2 takes power.")
                power["mode"] = "choose"
                power["choose"] = mode
            else:
                saved_mode = str(node.get("io_mode") or "").strip().lower()
                if saved_mode not in ("take", "output") \
                        and node.get("kind") == "output_io":
                    saved_mode = "take"     # An old node saved before modes.
                if saved_mode not in ("take", "output"):
                    raise ValueError(
                        "The IO node needs a number on its Mode pin: plug "
                        "in 1 to give power or 2 to take power.")
                power["mode"] = saved_mode
            if keeps_power:
                power["keep"] = True
            return [{"power_set": power}], False
        if kind == "call":
            return [{"call": node.get("value")}], True
        if kind in ("event", "timer"):
            return [], False
        raise ValueError(
            f"The {title_of(node)} node is not an action, so it can't be "
            "chained after the arrow pin. Plug value nodes into "
            "value pins (like an If's condition) instead.")

    def timer_seconds(node):
        """A Timer node's seconds: its Every pin when wired, else its box."""
        node_id = int(node["id"])
        if plugged_in(node_id, "every"):
            seconds = input_value(node_id, "every")
            if not _is_number_type(seconds["type"]):
                raise ValueError(
                    "The Timer node needs a number of seconds on its Every "
                    "pin. Plug in a Value set to a number, or leave the pin "
                    "empty and type the seconds in its box.")
            if "const" in seconds and seconds["const"] <= 0:
                raise ValueError(
                    "The Timer node's Every pin needs a number of seconds "
                    "more than 0.")
            return seconds
        raw = node.get("seconds")
        text = str("5" if raw is None else raw).strip()
        try:
            value = _logic_number(text, "float")
        except ValueError as exc:
            raise ValueError(
                "The Timer node has an invalid number of seconds. Type a "
                "plain number more than 0, like 5 or 0.5.") from exc
        if value <= 0:
            raise ValueError("The Timer node needs more than 0 seconds.")
        return {"const": value, "type": NUMBER_TYPE}

    if validate_io:
        power_links(graph, [{"id": io_id, "type": io_type}
                            for io_id, io_type in known_ios.items()])
    if nodes and all(node.get("kind") == "board" for node in nodes.values()):
        # A Link node is built into the item and has nothing to run.
        return {"ops": [], "tick_ops": [], "prompt": None,
                "switches_unsaved": [], "switches_on": []}

    for node in nodes.values():
        if node.get("kind") in ("setvar", "getvar"):
            variable_info(node)

    use_events = [node for node in nodes.values()
                  if node.get("kind") == "event"
                  and _logic_event_type(node) == "use"]
    tick_events = [node for node in nodes.values()
                   if node.get("kind") == "event"
                   and _logic_event_type(node) == "tick"]
    timer_nodes = sorted(
        (node for node in nodes.values() if node.get("kind") == "timer"),
        key=lambda item: int(item["id"]))
    if not use_events and not tick_events and not timer_nodes:
        raise ValueError(
            "Add an On Use, On Tick or Timer node so the logic knows when "
            "to run.")
    if len(use_events) > 1:
        raise ValueError("There can only be one On Use node.")
    if len(tick_events) > 1:
        raise ValueError("There can only be one On Tick node.")
    ops = exec_chain([use_events[0]["id"], "exec"]) if use_events else []
    timer_ops = [{
        "timer": f"AOYTimer{int(node['id'])}",
        "seconds": timer_seconds(node),
        "then": exec_chain(next_exec(int(node["id"]))),
    } for node in timer_nodes]
    tick_ops = timer_ops + (
        exec_chain([tick_events[0]["id"], "exec"]) if tick_events else [])

    def typed_in(ref, wanted, title):
        value = value_expr(ref)
        if value["type"] != wanted or "const" not in value:
            raise ValueError(
                f"On Use needs a {title} on its '{title}' pin. Plug in a Value "
                f"node set to {title}"
                + (", straight or through an If." if wanted == "str" else "."))
        return str(value["const"]).strip()

    def text_choices(node_id, pin, passed=()):
        """Every text that can reach a pin: ([conditions], text)."""
        if node_id in passed:
            raise ValueError("Some Ifs are wired in a loop.")
        ref = source_of(node_id, pin)
        if nodes[ref[0]]["kind"] != "if":
            return [([], typed_in(ref, "str", "Text"))]
        if not (plugged_in(ref[0], "true") or plugged_in(ref[0], "false")):
            source_of(ref[0], "true")           # Explains what is missing.
        condition = if_condition(ref[0])
        found = []
        for side, test in (("true", condition), (
                "false", {"bool": "not", "a": condition, "type": "bool"})):
            # An empty side shows the usual USE.
            found += [([test] + rest, words) for rest, words in (
                text_choices(ref[0], side, (*passed, node_id))
                if plugged_in(ref[0], side) else [([], "")])]
        return found

    use_id = use_events[0]["id"] if use_events else None
    # The last text needs no conditions: it's what is left without the others.
    *choices, (_tests, text) = (
        text_choices(use_id, "text") if plugged_in(use_id, "text")
        else [([], "")])
    key = (typed_in(source_of(use_id, "key"), "key", "Key")
           if plugged_in(use_id, "key") else None)
    if key is not None and key not in LOGIC_KEYS:
        raise ValueError(
            "On Use has a Key plugged in, but no key was chosen. Click the "
            "button on that node, then press the key you want.")
    prompt = None
    if key and key != USE_KEY:
        def label(words):
            named = f"[{LOGIC_KEYS[key]}] " if key in KEYS_WITHOUT_PICTURE else ""
            return named + (words or "Use")
        prompt = {"text": label(text), "action": f"AOY_{key}"}
        if ops:
            for test in ({"key_pressed": key}, {"looked_at": True},
                         {"local_player": True}):
                ops = [{"if": {**test, "type": "bool"}, "then": ops}]
            tick_ops, ops = tick_ops + ops, []
    elif text or choices:
        def label(words):
            return words or "Use"
        prompt = {"text": label(text), "action": "Use"}
    if choices:
        prompt["choices"] = [label(words) for _tests, words in choices]
        prompt["choices"].append(prompt["text"])
        tick_ops = _prompt_switch(
            [tests for tests, _words in choices]) + tick_ops
    if key and key != USE_KEY:
        # The game finds a prompt's picture by looking its action up in the
        # list of keys. That list isn't saved and is made anew when a player
        # changes a setting, so keep the action in it.
        tick_ops = [{"add_key": key, "action": f"AOY_{key}"}] + tick_ops
    modes = {move["mode"] for move in _find_in([ops, tick_ops], "power_set")}
    if modes:
        both = len(modes) > 1 or "choose" in modes
        # Last, and also when a saved Toggle comes back on after loading.
        tick_ops = tick_ops + [{"power_apply": {
            "both": both, "keep": keeps_power}}]
    return {"ops": ops, "tick_ops": tick_ops, "prompt": prompt,
            "switches_unsaved": [
                f"AOYToggle{node_id}" for node_id, node in nodes.items()
                if node.get("kind") == "toggle"
                and node.get("save_state") is False],
            "switches_on": [f"AOYToggle{node_id}" for node_id, node in
                            nodes.items() if node.get("kind") == "toggle"
                            and node.get("starts_on")]}


def _find_in(value, key: str) -> list:
    """Every value stored under ``key`` anywhere in a logic graph's ops."""
    if isinstance(value, list):
        return [hit for part in value for hit in _find_in(part, key)]
    if not isinstance(value, dict):
        return []
    return ([value[key]] if key in value else []) + [
        hit for part in value.values() for hit in _find_in(part, key)]


def _power_part(body: dict) -> dict:
    """The power component for an item's logic, set up like the game's own.

    A machine there either makes or uses power, has its amount built in and is
    switched on and off.
    """
    everything = [body.get("ops") or [], body.get("tick_ops") or []]
    moves = _find_in(everything, "power_set")
    modes = [move["mode"] for move in moves]
    props = {"ShouldReplicate": True, "Enabled": False,
             "bIsGenerator": bool(modes) and "take" not in modes,
             "bIsLoad": bool(modes) and "output" not in modes,
             "QueryPower": bool(_find_in(everything, "io_input"))
             or bool(_find_in(everything, "power_total"))}
    if modes:
        amounts = [abs(float(number)) for move in moves
                   for number in _find_in(move["amount"], "const")
                   if isinstance(number, (int, float))
                   and not isinstance(number, bool)]
        props["NetPowerOutput"] = (max(amounts, default=0.0) or 1.0) * (
            -1 if modes[0] == "take" else 1)
    return {"name": "Power", "class": "/Script/Astro/PowerComponent",
            "variable": True, "props": [
                {"name": name, "value": value,
                 "type": "bool" if isinstance(value, bool) else "float"}
                for name, value in props.items()]}


def apply_item_logic(workspace_path, class_name: str, graph: dict,
                     root: str | Path | None = None,
                     connectors=None, badge: dict | None = None) -> dict:
    """Compile this item's logic graph into its Blueprint.

    The On Use chain is bound to the clickable component's OnLocalUse event;
    the On Tick chain becomes the actor's ReceiveTick event.
    """
    import tempfile
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    module = _kit_module_name(str(metafile.get("mod_name") or ""))
    rel = (f"Astro/Content/Mods/AOY/{module}/"
           f"{class_name}_BP.uasset")
    staged = mod_game_asset(workspace, rel, root)
    if not staged.is_file():
        raise FileNotFoundError(f"Item blueprint is missing: {rel}")

    ios = None
    io_slots: dict[str, str] = {}
    cut: list[str] = []
    if connectors is not None:
        ios = _item_ios(connectors)
        kinds = {io["id"]: io["type"] for io in ios}
        linked = power_links(graph, ios)
        for index, (_point, _rotation, io_id, *_rest) in enumerate(
                _connector_slot_specs("", connectors)):
            if io_id:
                io_slots[io_id] = _io_slot_name(io_id, index)
            if (io_id not in linked and
                    not _is_storage_io(kinds.get(io_id, CABLE_PLUG))):
                cut.append(_io_slot_name(io_id, index))
    graph = graph or {}
    nodes = graph.get("nodes") or []
    body = (compile_logic_graph(graph, ios) if nodes
            else {"ops": [], "tick_ops": [], "prompt": None})
    use_ops = body.get("ops") or []
    tick_ops = body.get("tick_ops") or []

    uses_power = any(str(node.get("kind")) in ("io", "input_io", "output_io")
                     for node in nodes)
    # A cable socket only joins the power network when its item has a power
    # component, so add one for any item with IOs, even without power logic.
    if uses_power or connectors:
        component_file = None
        component_spec = {"components": [_power_part(body)]}
        if connectors:
            component_spec["components"].append({
                "name": "ActorStreamingPowerNode",
                "class": "/Script/Astro/ActorStreamingPowerNodeComponent",
                "props": [],
            })
        if cut:
            # How the game's Power Switch cuts its cables, but always cut.
            component_spec["components"].append({
                "name": "PowerCut", "variable": True,
                "class": "/Script/Astro/InterruptPowerConnectionComponent",
                "props": [{"name": "bConnectionInterrupted", "type": "bool",
                           "value": True}],
            })
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as handle:
            json.dump(component_spec, handle)
            component_file = Path(handle.name)
        try:
            _aoytrade_json("bp-add-components", staged, component_file,
                           timeout=300)
        finally:
            component_file.unlink(missing_ok=True)
    if connectors:
        # Without this a cable can be plugged in but never carries power.
        _aoytrade_json("bp-add-power-node", staged, timeout=300)

    prompt = body.get("prompt")
    if badge and (prompt or badge.get("chosen")):
        prompt = {**(prompt or {}), "color": badge["color"],
                  "background": badge["background"]}

    def with_file(data, command, *names):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as handle:
            json.dump(data, handle)
            data_file = Path(handle.name)
        try:
            return _aoytrade_json(command, staged, *names, data_file,
                                  timeout=300)
        finally:
            data_file.unlink(missing_ok=True)

    def build_function(name, ops):
        data = {"ops": ops, "switches_on": body.get("switches_on") or [],
                "switches_unsaved": body.get("switches_unsaved") or []}
        if io_slots:
            data["io_slots"] = io_slots
        return with_file(data, "bp-add-function", name)

    if cut:
        # Before the item starts, which is when the part looks at its list.
        with_file({"ops": [{"cut_power": "PowerCut", "slots": cut}]},
                  "bp-add-function", "UserConstructionScript")
    if prompt:
        with_file(prompt, "bp-set-prompt")
    if not use_ops and not tick_ops:
        return {"applied": bool(uses_power or connectors or prompt),
                "reason": "no operations"}

    statements = 0
    if use_ops:
        added = build_function(LOGIC_FUNCTION, use_ops)
        _aoytrade_json("bp-bind-signal", staged, "ItemClickableComponent",
                       "OnLocalUse", LOGIC_FUNCTION,
                       f"Default__{class_name}_BP_C", timeout=300)
        statements += int(added.get("statements") or 0)
    if tick_ops:
        added_tick = build_function(TICK_FUNCTION, tick_ops)
        statements += int(added_tick.get("statements") or 0)
    return {"applied": True, "statements": statements}


MISSION_GAMERULE_TARGETS = (
    "Astro/Content/Globals/AstroGameModeInstance.uasset",
    "Astro/Content/Globals/Astro_Gates_GameMode_Instance.uasset",
    "Astro/Content/U32_Expansion/GW_Astro_Gates_GameMode_Instance.uasset",
)


def apply_mission_gamerules(workspace_path, enabled: bool = True,
                            in_creative: bool = False,
                            root: str | Path | None = None) -> list[str]:
    """Turn missions on or off by teaching the game modes to set the flag.

    The mission manager is a native class with no asset to edit, so the game
    mode blueprints get a small tick function that sets ``bMissionsDisabled``
    on it: always when missions are off, or while creative mode is on when
    they are not allowed there. With both switches at their vanilla defaults
    (missions on, not in creative) the staged game mode files are removed
    again so the game's own files stay.
    """
    import tempfile
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        return []
    package = (workspace / package_name).resolve()
    whole_default = bool(enabled) and not bool(in_creative)
    touched: list[str] = []
    removed: list[str] = []
    for rel in MISSION_GAMERULE_TARGETS:
        game_file = get_extracted_game_path(root) / rel
        if whole_default:
            staged = package / rel
            if staged.is_file():
                for sibling in staged.parent.glob(staged.stem + ".*"):
                    try:
                        sibling.unlink()
                    except OSError:
                        pass
                removed.append(rel)
            continue
        if not game_file.is_file():
            continue
        stage_game_asset(workspace, rel, root)
        staged = mod_game_asset(workspace, rel, root)
        if not staged.is_file():
            continue
        payload = {"ops": [{"missions": {"enabled": bool(enabled),
                                          "in_creative": bool(in_creative)}}]}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as handle:
            json.dump(payload, handle)
            body_file = Path(handle.name)
        try:
            _aoytrade_json("bp-add-function", staged, "ReceiveTick",
                           body_file, timeout=300)
        finally:
            body_file.unlink(missing_ok=True)
        touched.append(rel)
    if removed:
        _unmark_workspace_editor(workspace, "gamerules", removed)
    return touched


def _unmark_workspace_editor(workspace: Path, editor: str,
                             game_rels) -> None:
    path = _workspace_editors_path(workspace)
    data = read_workspace_editors(workspace)
    drop = {str(rel).replace("\\", "/") for rel in game_rels}
    before = data.get(editor) or []
    kept = [rel for rel in before if rel not in drop]
    if len(kept) == len(before):
        return
    if kept:
        data[editor] = kept
    else:
        data.pop(editor, None)
    if data:
        _write_json(path, data)
    else:
        path.unlink(missing_ok=True)


def _find_aoymesh() -> Path | None:
    """Locate the AOYMesh exporter built by the installer."""
    for base in (Path(__file__).resolve().parent / "local" / "AOYMesh",
                 Path(__file__).resolve().parent / "tools" / "AOYMesh"
                 / "bin" / "Release" / "net8.0"):
        exe = base / "AOYMesh.exe"
        if exe.is_file():
            return exe
        dll = base / "AOYMesh.dll"
        if dll.is_file():
            return dll
    return None


def _read_pskx_chunks(path: str | Path) -> dict:
    import struct
    data = Path(path).read_bytes()
    offset = 0
    chunks: dict[str, tuple[bytes, int, int]] = {}
    while offset + 32 <= len(data):
        name = data[offset:offset + 20].split(b"\x00")[0].decode("latin1")
        _type, stride, count = struct.unpack_from("<iii", data, offset + 20)
        offset += 32
        size = stride * count
        if size < 0 or offset + size > len(data):
            break
        chunks[name] = (data[offset:offset + size], stride, count)
        offset += size
    return chunks


def _load_pskx_triangles(path: str | Path):
    """Read points/faces out of an ActorX .pskx export.

    The export is mirrored, so it is turned back into the game's own space.
    """
    import numpy as np
    chunks = _read_pskx_chunks(path)
    if "PNTS0000" not in chunks or "FACE0000" not in chunks:
        raise ValueError("PSKX export has no points or faces.")
    verts = np.frombuffer(chunks["PNTS0000"][0], dtype="<f4").reshape(-1, 3)
    raw = np.frombuffer(chunks["FACE0000"][0], dtype="<u2").reshape(-1, 6)[:, :3]
    if "VTXW0000" in chunks:
        wedges = np.frombuffer(chunks["VTXW0000"][0],
                               dtype="<i4").reshape(-1, 4)[:, 0]
        raw = wedges[raw.astype(np.int64)]
    indices = raw.astype(np.int64)
    if indices.max() >= len(verts):
        raise ValueError("PSKX indices are out of range.")
    return verts[indices] * np.array([1, -1, 1], dtype=verts.dtype)


def _load_pskx_uvs(path: str | Path):
    import numpy as np
    chunks = _read_pskx_chunks(path)
    if not all(k in chunks for k in ("PNTS0000", "FACE0000", "VTXW0000")):
        return None
    verts = np.frombuffer(chunks["PNTS0000"][0], dtype="<f4").reshape(-1, 3)
    wedge_floats = np.frombuffer(chunks["VTXW0000"][0], dtype="<f4").reshape(-1, 4)
    uv = wedge_floats[:, 1:3].copy()                       # U, V (V top-down)
    wedges = np.frombuffer(chunks["VTXW0000"][0],
                           dtype="<i4").reshape(-1, 4)[:, 0]
    faces = np.frombuffer(chunks["FACE0000"][0],
                          dtype="<u2").reshape(-1, 6)[:, :3].astype(np.int64)
    if not len(faces) or not len(wedges):
        return None
    if wedges.max() >= len(verts) or faces.max() >= len(wedges):
        return None
    tri = verts[wedges[faces]]
    uvs = uv[faces]
    return tri, uvs


def _load_obj_uvs(path: str | Path):
    """Triangles and engine UVs from an .obj (first 3 corners, like preview)."""
    import numpy as np
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    verts, uvs, faces, face_uvs = [], [], [], []
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            verts.append([float(v) for v in parts[1:4]])
        elif parts[0] == "vt":
            uvs.append([float(v) for v in parts[1:3]])
        elif parts[0] == "f":
            corners = parts[1:4]
            if len(corners) < 3:
                continue
            faces.append([int(t.split("/")[0]) - 1 for t in corners])
            row = []
            for token in corners:
                bits = token.split("/")
                if len(bits) > 1 and bits[1]:
                    idx = int(bits[1])
                    row.append(idx - 1 if idx > 0 else len(uvs) + idx)
                else:
                    row.append(-1)
            face_uvs.append(row)
    if not uvs or not faces:
        return None
    tri = np.array(verts, dtype=np.float64)[np.array(faces)]
    vt = np.array(uvs, dtype=np.float64)
    # OBJ stores V bottom-up; the engine samples textures with V top-down.
    vt[:, 1] = 1.0 - vt[:, 1]
    idx = np.where(np.array(face_uvs, dtype=np.int64) < 0, 0,
                   np.array(face_uvs, dtype=np.int64))
    if idx.max() >= len(vt):
        return None
    return tri, vt[idx]


def load_mesh_uvs(mesh_path: str | Path, root=None, timeout: int = 900):
    """Triangles and their per-corner UVs for a mesh, or None.

    Accepts .pskx, .obj, .fbx and /Game/ meshes. Returns
    ``(triangles (N,3,3), uvs (N,3,2))`` with engine UVs (V top-down) and the
    same triangle order as ``load_mesh_triangles``.
    """
    text = str(mesh_path or "").strip()
    if not text:
        return None
    if text.lower().endswith(".pskx"):
        return _load_pskx_uvs(text)
    if text.startswith("/Game/"):
        resolved = _resolve_mesh_object_path(text, root)
        if not _game_object_exists(resolved, root):
            return None
        try:
            path = export_mesh_pskx(resolved, root, timeout)
        except (OSError, ValueError, FileNotFoundError):
            try:
                path = _export_object_for_preview(resolved, root, timeout)
            except (OSError, ValueError, FileNotFoundError):
                return None
        if str(path).lower().endswith(".pskx"):
            return _load_pskx_uvs(path)
        return _load_obj_uvs(path)
    path = Path(text)
    suffix = path.suffix.lower()
    if suffix == ".obj":
        return _load_obj_uvs(path) if path.is_file() else None
    if suffix == ".fbx":
        try:
            return _load_obj_uvs(_export_fbx_for_preview(path, root, timeout))
        except (OSError, ValueError, FileNotFoundError):
            return None
    return None


def _paint_baked_path(workspace, class_name: str) -> Path:
    return Path(workspace) / "local" / "paint" / f"{class_name}_Surface.png"


def _is_paint_baked_path(workspace, class_name: str, path_text) -> bool:
    if not path_text:
        return False
    try:
        return (Path(str(path_text)).resolve()
                == _paint_baked_path(workspace, class_name).resolve())
    except OSError:
        return False


def _draw_uv_triangle(image, uv, color_fn, eps: float = 1e-6) -> None:
    """Rasterize one UV triangle (wrapped in tiles -1..1) onto ``image``.

    ``color_fn(w0, w1, w2)`` receives barycentric weights for the covered
    pixels and returns either one RGB colour or an (h, w, 3) colour array.
    Coverage is grown by 1 px so edges bleed instead of showing seams.
    """
    import numpy as np
    H, W = image.shape[:2]
    uv = np.asarray(uv, dtype=np.float64)
    if uv.shape != (3, 2) or not np.isfinite(uv).all():
        return
    for du in (-1.0, 0.0, 1.0):
        for dv in (-1.0, 0.0, 1.0):
            x = (uv[:, 0] + du) * W - 0.5
            y = (uv[:, 1] + dv) * H - 0.5
            if (x.max() < -1.5 or x.min() > W + 0.5 or y.max() < -1.5
                    or y.min() > H + 0.5):
                continue
            x0 = max(0, int(np.floor(x.min())) - 1)
            x1 = min(W - 1, int(np.ceil(x.max())) + 1)
            y0 = max(0, int(np.floor(y.min())) - 1)
            y1 = min(H - 1, int(np.ceil(y.max())) + 1)
            if x1 < x0 or y1 < y0:
                continue
            den = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if abs(den) < 1e-9:
                continue
            gx, gy = np.meshgrid(
                np.arange(x0, x1 + 1, dtype=np.float64),
                np.arange(y0, y1 + 1, dtype=np.float64))
            w0 = ((y[1] - y[2]) * (gx - x[2])
                  + (x[2] - x[1]) * (gy - y[2])) / den
            w1 = ((y[2] - y[0]) * (gx - x[2])
                  + (x[0] - x[2]) * (gy - y[2])) / den
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -eps) & (w1 >= -eps) & (w2 >= -eps)
            if not inside.any():
                # Sub-pixel triangle: keep the pixel nearest its centre.
                cx = int(round(float(x.mean())))
                cy = int(round(float(y.mean())))
                if x0 <= cx <= x1 and y0 <= cy <= y1:
                    inside[cy - y0, cx - x0] = True
                else:
                    continue
            known = inside.copy()
            for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0),
                           (1, 1), (1, -1), (-1, 1), (-1, -1)):
                shifted = np.zeros_like(inside)
                ys = slice(max(0, dy), inside.shape[0] + min(0, dy))
                ys2 = slice(max(0, -dy), inside.shape[0] + min(0, -dy))
                xs = slice(max(0, dx), inside.shape[1] + min(0, dx))
                xs2 = slice(max(0, -dx), inside.shape[1] + min(0, -dx))
                shifted[ys2, xs2] = inside[ys, xs]
                known |= shifted
            colors = color_fn(w0, w1, w2)
            region = image[y0:y1 + 1, x0:x1 + 1]
            if np.ndim(colors) == 1:
                region[known] = colors
            else:
                region[known] = np.asarray(colors)[known]


def bake_item_paint(workspace, class_name: str, mesh: str,
                    base_surface: str = "", low_color=None, high_color=None,
                    split: float = 0.45, paint=None, root=None,
                    timeout: int = 900) -> Path | None:
    """Bake painted face colours into a surface PNG using the mesh UVs.

    The base layer is the uploaded surface PNG when it is a local file, else
    the height-gradient ramp when low/high colours are set, else 0.55 grey.
    Painted faces are rasterized over it with a 1 px pad. Returns the PNG path
    or None when the mesh has no usable UVs / no paint applies.
    """
    import numpy as np
    from PIL import Image
    entries = []
    for item in paint or []:
        try:
            face = int(item[0])
            rgb = np.array([float(c) for c in item[1:4]], dtype=np.float64)
        except (IndexError, TypeError, ValueError):
            continue
        if rgb.size != 3:
            continue
        entries.append((face, np.clip(rgb, 0.0, 1.0)))
    mesh_text = str(mesh or "").strip()
    if not entries or not mesh_text:
        return None
    loaded = load_mesh_uvs(mesh_text, root, timeout)
    if loaded is None:
        return None
    tri, uvs = loaded
    if tri is None or not len(uvs):
        return None
    count = len(uvs)
    valid = [(face, rgb) for face, rgb in entries if 0 <= face < count]
    if not valid:
        return None

    image = None
    base_text = str(base_surface or "").strip()
    if base_text:
        try:
            candidate = Path(base_text)
            if candidate.is_file():
                image = np.asarray(
                    Image.open(candidate).convert("RGB"),
                    dtype=np.float64) / 255.0
        except (OSError, ValueError):
            image = None
    if image is None and low_color is not None and high_color is not None:
        low = np.asarray(low_color, dtype=np.float64).reshape(-1)[:3]
        high = np.asarray(high_color, dtype=np.float64).reshape(-1)[:3]
        if low.size == 3 and high.size == 3:
            low = np.clip(low, 0.0, 1.0)
            high = np.clip(high, 0.0, 1.0)
            image = np.empty((512, 512, 3), dtype=np.float64)
            image[:, :] = low
            tri_f = np.asarray(tri, dtype=np.float64)
            flat = tri_f.reshape(-1, 3)
            zmin, zmax = float(flat[:, 2].min()), float(flat[:, 2].max())
            height = max(zmax - zmin, 1e-6)
            split_value = float(split) if split is not None else 0.45
            split_z = zmin + split_value * height
            blend = max(height * 0.06, 1.0)
            zs = tri_f[:, :, 2]
            for face in range(count):
                z0, z1, z2 = zs[face]

                def ramp(w0, w1, w2, z0=z0, z1=z1, z2=z2):
                    zz = w0 * z0 + w1 * z1 + w2 * z2
                    t = np.clip((zz - split_z) / blend + 0.5, 0.0, 1.0)
                    return (low[None, None, :] * (1.0 - t)[..., None]
                            + high[None, None, :] * t[..., None])

                _draw_uv_triangle(image, uvs[face], ramp)
    if image is None:
        image = np.full((512, 512, 3), 140.0 / 255.0, dtype=np.float64)
    for face, rgb in valid:
        _draw_uv_triangle(image, uvs[face],
                          lambda w0, w1, w2, c=rgb: c)
    out = _paint_baked_path(workspace, class_name)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(image * 255.0 + 0.5, 0, 255).astype("uint8"),
                    "RGB").save(out)
    return out


def export_mesh_pskx(object_path: str, root=None, timeout: int = 600) -> Path:
    """Export a /Game/ StaticMesh to .pskx with AOYMesh (CUE4Parse)."""
    tool = _find_aoymesh()
    if tool is None:
        raise FileNotFoundError("AOYMesh is not installed.")
    cached_dir = _preview_cache_dir() / "pskx"
    cached_dir.mkdir(parents=True, exist_ok=True)
    key = _preview_cache_key(_dot_object_path(str(object_path)))
    out_dir = cached_dir / key
    if out_dir.is_dir():
        for existing in sorted(out_dir.rglob("*.pskx")):
            return existing
    for existing in sorted(cached_dir.glob(key + "*.pskx")):
        return existing
    content = get_extracted_game_path(root) / "Astro"
    out_dir.mkdir(parents=True, exist_ok=True)
    command = [str(tool), "--content", str(content),
               "--object", _dot_object_path(object_path),
               "--out", str(out_dir)]
    if tool.suffix.lower() == ".dll":
        command.insert(0, _dotnet())
    run = _run(command, timeout)
    produced = sorted(out_dir.rglob("*.pskx"))
    if not produced:
        detail = (run.stderr or run.stdout or "").strip().splitlines()
        raise OSError(detail[-1] if detail else "AOYMesh produced no mesh.")
    return produced[0]


def _load_preview_mesh(mesh_path: str | Path):
    """Load triangles (N,3,3) from an .obj or .stl file for previewing."""
    import struct
    import numpy as np
    data = Path(mesh_path).read_bytes()
    if str(mesh_path).lower().endswith(".pskx"):
        return _load_pskx_triangles(mesh_path)
    if str(mesh_path).lower().endswith(".stl"):
        if data[:5].lower() == b"solid" and b"facet" in data[:400].lower():
            verts = []
            for line in data.decode("ascii", "replace").splitlines():
                line = line.strip()
                if line.startswith("vertex"):
                    verts.append([float(v) for v in line.split()[1:4]])
            return np.array(verts, dtype=np.float64).reshape(-1, 3, 3)
        count = struct.unpack_from("<I", data, 80)[0]
        rec = np.frombuffer(data, dtype=np.uint8, count=count * 50,
                            offset=84).reshape(count, 50)
        tri = np.frombuffer(rec[:, 12:48].tobytes(),
                            dtype="<f4").reshape(count, 3, 3)
        return tri.astype(np.float64)
    verts, faces = [], []
    for line in data.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            verts.append([float(v) for v in parts[1:4]])
        elif parts[0] == "f":
            faces.append([int(t.split("/")[0]) - 1 for t in parts[1:4]])
    array = np.array(verts, dtype=np.float64)
    return array[np.array(faces)]


def _preview_cache_dir() -> Path:
    cache = Path(__file__).resolve().parent / "local" / "preview_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _preview_cache_key(source: str) -> str:
    import hashlib
    text = "v5|" + str(source or "")
    stamp = ""
    path = Path(str(source or ""))
    if path.is_file():
        try:
            info = path.stat()
            stamp = f":{info.st_size}:{int(info.st_mtime)}"
        except OSError:
            stamp = ""
    digest = hashlib.sha1((text + stamp).encode("utf-8", "replace")).hexdigest()
    return digest[:20]


def _stand_up_obj(source: Path, target: Path) -> None:
    """Copy a model Unreal exported, which it writes as X, Z, Y."""
    lines = []
    for line in source.read_text("utf-8", "replace").splitlines():
        parts = line.split()
        if parts and parts[0] in ("v", "vn"):
            line = " ".join((parts[0], parts[1], parts[3], parts[2]))
        lines.append(line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _export_fbx_for_preview(mesh_path: str | Path, root=None,
                            timeout: int = 900) -> Path:
    """Import an FBX with the ModdingKit and re-export it as OBJ."""
    import tempfile
    project = _resolve_project(aoy_kit_project(root))
    editor = _resolve_editor(None)
    cached = _preview_cache_dir() / (
        _preview_cache_key(str(mesh_path)) + "-up.obj")
    if cached.is_file():
        return cached
    out_dir = Path(tempfile.mkdtemp(prefix="aoy-preview-"))
    out_obj = out_dir / "preview.obj"
    result_file = out_dir / "result.json"
    package = "/Game/AOYPreview"
    script_text = "\n".join([
        "import json, os, unreal",
        "result = {'ok': False, 'error': ''}",
        "try:",
        "    unreal.AssetRegistryHelpers.get_asset_registry().wait_for_completion()",
        "    at = unreal.AssetToolsHelpers.get_asset_tools()",
        "    task = unreal.AssetImportTask()",
        f"    task.filename = {str(Path(mesh_path).as_posix())!r}",
        f"    task.destination_path = {package!r}",
        "    task.destination_name = 'PreviewMesh'",
        "    task.automated = True; task.save = True; task.replace_existing = True",
        "    at.import_asset_tasks([task])",
        f"    mesh = unreal.load_asset({(package + '/PreviewMesh')!r})",
        "    if mesh is None:",
        "        raise RuntimeError('mesh import produced nothing')",
        "    exp = unreal.AssetExportTask()",
        "    exp.object = mesh",
        f"    exp.filename = {out_obj.as_posix()!r}",
        "    exp.automated = True",
        "    exp.exporter = unreal.StaticMeshExporterOBJ()",
        "    unreal.Exporter.run_asset_export_task(exp)",
        "    result['ok'] = os.path.isfile(" + repr(out_obj.as_posix()) + ")",
        "except Exception as exc:",
        "    result['error'] = repr(exc)",
        f"with open({result_file.as_posix()!r}, 'w', encoding='utf-8') as fh:",
        "    json.dump(result, fh)",
        "os._exit(0)",
        "",
    ])
    script = out_dir / "export_preview.py"
    script.write_text(script_text, encoding="utf-8")
    run = _run_in_unreal(editor, project, script, timeout)
    if not result_file.is_file():
        detail = (run.stdout or "").strip().splitlines()
        raise OSError(f"FBX preview export failed: {detail[-1] if detail else run.returncode}")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise OSError(f"FBX preview export failed: {result.get('error')}")
    _stand_up_obj(out_obj, cached)
    return cached


def _export_object_for_preview(object_path: str, root=None,
                              timeout: int = 900) -> Path:
    """Export a /Game/ StaticMesh to OBJ using the ModdingKit."""
    object_path = _dot_object_path(object_path)
    import tempfile
    project = _resolve_project(aoy_kit_project(root))
    editor = _resolve_editor(None)
    cached = _preview_cache_dir() / (
        _preview_cache_key(str(object_path)) + "-up.obj")
    if cached.is_file():
        return cached
    out_dir = Path(tempfile.mkdtemp(prefix="aoy-preview-"))
    out_obj = out_dir / "preview.obj"
    result_file = out_dir / "result.json"
    script_text = "\n".join([
        "import json, os, unreal",
        "result = {'ok': False, 'error': ''}",
        "try:",
        "    unreal.AssetRegistryHelpers.get_asset_registry().wait_for_completion()",
        f"    mesh = unreal.load_asset({object_path!r})",
        "    if mesh is None:",
        "        raise RuntimeError('mesh not found: " + object_path + "')",
        "    exp = unreal.AssetExportTask()",
        "    exp.object = mesh",
        f"    exp.filename = {out_obj.as_posix()!r}",
        "    exp.automated = True",
        "    exp.exporter = unreal.StaticMeshExporterOBJ()",
        "    unreal.Exporter.run_asset_export_task(exp)",
        "    result['ok'] = os.path.isfile(" + repr(out_obj.as_posix()) + ")",
        "except Exception as exc:",
        "    result['error'] = repr(exc)",
        f"with open({result_file.as_posix()!r}, 'w', encoding='utf-8') as fh:",
        "    json.dump(result, fh)",
        "os._exit(0)",
        "",
    ])
    script = out_dir / "export_preview.py"
    script.write_text(script_text, encoding="utf-8")
    run = _run_in_unreal(editor, project, script, timeout)
    if not result_file.is_file():
        detail = (run.stdout or "").strip().splitlines()
        raise OSError(f"Preview export failed: {detail[-1] if detail else run.returncode}")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise OSError(f"Preview export failed: {result.get('error')}")
    _stand_up_obj(out_obj, cached)
    return cached


def _export_texture_bmp(object_path: str, root=None,
                        timeout: int = 900) -> Path:
    """Export a /Game/ Texture2D to BMP using the ModdingKit."""
    object_path = _dot_object_path(object_path)
    import tempfile
    project = _resolve_project(aoy_kit_project(root))
    editor = _resolve_editor(None)
    out_dir = Path(tempfile.mkdtemp(prefix="aoy-tex-"))
    out_bmp = out_dir / "preview.bmp"
    result_file = out_dir / "result.json"
    script_text = "\n".join([
        "import json, os, unreal",
        "result = {'ok': False, 'error': ''}",
        "try:",
        "    unreal.AssetRegistryHelpers.get_asset_registry().wait_for_completion()",
        f"    texture = unreal.load_asset({object_path!r})",
        "    if texture is None:",
        "        raise RuntimeError('texture not found: " + object_path + "')",
        "    exp = unreal.AssetExportTask()",
        "    exp.object = texture",
        f"    exp.filename = {out_bmp.as_posix()!r}",
        "    exp.automated = True",
        "    exp.exporter = unreal.TextureExporterBMP()",
        "    unreal.Exporter.run_asset_export_task(exp)",
        "    result['ok'] = os.path.isfile(" + repr(out_bmp.as_posix()) + ")",
        "    if not result['ok']:",
        "        result['error'] = 'the exporter wrote nothing (texture may have no platform data)'",
        "except Exception as exc:",
        "    result['error'] = repr(exc)",
        f"with open({result_file.as_posix()!r}, 'w', encoding='utf-8') as fh:",
        "    json.dump(result, fh)",
        "os._exit(0)",
        "",
    ])
    script = out_dir / "export_texture.py"
    script.write_text(script_text, encoding="utf-8")
    run = _run_in_unreal(editor, project, script, timeout)
    if not result_file.is_file():
        detail = (run.stdout or "").strip().splitlines()
        raise OSError(f"Texture export failed: {detail[-1] if detail else run.returncode}")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise OSError(f"Texture export failed: {result.get('error')}")
    return out_bmp


def _texture_cache_key(object_path: str) -> str:
    # The version changes whenever the decoder does, so old images are redone.
    return _preview_cache_key("texture-v6|" + _dot_object_path(str(object_path)))


def preview_library_dir(root=None) -> Path:
    base = Path(__file__).resolve().parent / "local" / "preview_lib"
    base.mkdir(parents=True, exist_ok=True)
    return base


def build_preview_library(mesh_paths, texture_paths=(), root=None,
                          timeout: int = 7200, progress=None) -> dict:
    """Render every mesh and icon into the preview library.

    Textures decode straight from the extracted game content and meshes go
    through AOYMesh (CUE4Parse), so no ModdingKit run is needed.
    """
    from PIL import Image
    meshes = [_dot_object_path(str(p)) for p in mesh_paths
              if str(p).startswith("/Game/")]
    textures = [_dot_object_path(str(p)) for p in texture_paths
                if str(p).startswith("/Game/")]
    library = preview_library_dir(root)
    manifest: dict = {}
    problems: dict = {}

    for path in meshes:
        thumb = library / (_preview_cache_key(path) + ".png")
        if not thumb.is_file():
            try:
                resolved = _resolve_mesh_object_path(path, root)
                if not _game_object_exists(resolved, root):
                    raise FileNotFoundError(f"Game model not found: {path}")
                source = preview_mesh_path(resolved, root, timeout)
                render_mesh_preview(source, thumb, size=256)
            except (OSError, ValueError, FileNotFoundError) as exc:
                problems[path] = str(exc)
                continue
        manifest[path] = str(thumb)
        if progress:
            progress(path)

    for path in textures:
        thumb = library / (_texture_cache_key(path) + ".png")
        if not thumb.is_file():
            try:
                if not _game_object_exists(path, root):
                    raise FileNotFoundError(f"Game picture not found: {path}")
                decode_cooked_texture(path, thumb, root)
            except (OSError, ValueError, FileNotFoundError) as exc:
                # Materials and formats AOY can't decode are listed as
                # problems instead of leaving a gap in the library.
                problems[path] = str(exc)
                continue
        manifest[path] = str(thumb)
        if progress:
            progress(path)

    return {"count": len(manifest), "problems": problems}


def _catalog_preview_sources(workspace_path, root=None) -> tuple[list[str], list[str]]:
    """Collect every /Game/ mesh and icon the item catalog references."""
    try:
        data = item_editor_data(workspace_path, root)
    except (OSError, ValueError):
        data = {}
    meshes: set[str] = set()
    icons: set[str] = set()
    for entry in data.get("items") or []:
        if not isinstance(entry, dict):
            continue
        for key, value in entry.items():
            text = str(value or "").strip()
            if not text.startswith("/Game/"):
                continue
            lowered = str(key).lower()
            if "mesh" in lowered or lowered in ("model", "world_model"):
                meshes.add(text)
            elif "icon" in lowered or "overlay" in lowered:
                icons.add(text)
    return sorted(meshes), sorted(icons)


def render_all_previews(workspace_path, root=None, progress=None) -> dict:
    """Render every catalog mesh and icon into the preview library.

    Mirrors pak_stamp: the PNGs live in local/preview_lib and a stamp file
    records what was rendered and when.
    """
    import time as _time
    meshes, icons = _catalog_preview_sources(workspace_path, root)
    if not meshes and not icons:
        return {"meshes": 0, "icons": 0, "rendered": 0, "problems": {},
                "stamp": str(preview_library_dir(root) / "previews_stamp.json")}
    result = build_preview_library(meshes, icons, root=root, progress=progress)
    stamp = {
        "count": result["count"],
        "requested": len(meshes) + len(icons),
        "meshes": len(meshes),
        "icons": len(icons),
        "rendered_at": _time.strftime("%Y-%m-%dT%H:%M:%S"),
        "folder": str(preview_library_dir(root)),
    }
    _write_json(preview_library_dir(root) / "previews_stamp.json", stamp)
    return {"meshes": len(meshes), "icons": len(icons),
            "rendered": result["count"],
            "skipped": len(result["problems"]),
            "problems": result["problems"], "stamp": stamp}


def cached_texture(object_path: str, root=None) -> str:
    """An already decoded image for a /Game/ texture, or an empty string."""
    name = _texture_cache_key(object_path) + ".png"
    for folder in (_preview_cache_dir(), preview_library_dir(root)):
        if (folder / name).is_file():
            return str(folder / name)
    return ""


def _cooked_texture_bytes(object_path: str, root=None) -> bytes:
    """Raw cooked texture data (header + mips) from the extracted content."""
    rel = _game_rel_from_object_path(object_path)
    if not rel:
        raise ValueError("Texture must be a /Game/ object path.")
    file = get_extracted_game_path(root) / rel
    if not file.is_file():
        raise FileNotFoundError(f"Game texture not found: {rel}")
    exports = file.with_suffix(".uexp")
    return (exports if exports.is_file() else file).read_bytes()


FORMAT_DECODERS = {
    "PF_DXT1": ("bc1", 8),
    "PF_BC1": ("bc1", 8),
    "PF_DXT5": ("bc3", 16),
    "PF_BC3": ("bc3", 16),
    "PF_BC4": ("bc4", 8),
    "PF_BC5": ("bc5", 16),
    "PF_BC7": ("bc7", 16),
    "PF_B8G8R8A8": ("raw", 4),
    "PF_R8G8B8A8": ("raw", 4),
}


def _decode_blocks(payload: bytes, width: int, height: int, fmt: str):
    import numpy as np
    import texture2ddecoder
    fn = {"bc1": texture2ddecoder.decode_bc1,
          "bc3": texture2ddecoder.decode_bc3,
          "bc4": texture2ddecoder.decode_bc4,
          "bc5": texture2ddecoder.decode_bc5,
          "bc7": texture2ddecoder.decode_bc7}[fmt]
    raw = fn(payload, width, height)
    image = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
    if fmt in ("bc4", "bc5"):
        # Single/dual channel: show them as greyscale rather than a colour.
        image = np.stack([image[:, :, 0]] * 3 + [np.full_like(image[:, :, 0], 255)],
                         axis=2)
    return image


def _top_mip_size(width: int, height: int, stride: int, fmt: str) -> int:
    if fmt == "raw":
        return width * height * stride
    return max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * stride


def _inline_mips(data: bytes):
    """Yield (width, height, pixels, format) for the mips stored in ``data``.

    Layout after the pixel format name (UE 4.27): first mip, mip count, then for
    each mip a cooked flag, bulk flags, element count, byte size, a 64-bit file
    offset, the pixels, and the mip's width, height and depth.
    """
    import struct
    marker = data.find(b"PF_")
    while marker >= 4:
        length = struct.unpack_from("<i", data, marker - 4)[0]
        end = marker + length
        if 4 < length < 64 and data[end - 1:end] == b"\0":
            break
        marker = data.find(b"PF_", marker + 1)
    else:
        raise OSError("Cooked texture does not name a pixel format.")
    name = data[marker:end - 1].decode("ascii", "replace")
    try:
        _first, count = struct.unpack_from("<ii", data, end)
        position = end + 8
        for _index in range(min(max(count, 0), 20)):
            _cooked, flags, _elements, size = struct.unpack_from(
                "<iIii", data, position)
            position += 24
            pixels = b""
            if not flags & 0x101:        # not at the file's end or in .ubulk
                pixels = data[position:position + size]
                position += size
                if len(pixels) != size:
                    raise OSError("Cooked texture data is cut short.")
            width, height, _depth = struct.unpack_from("<iii", data, position)
            position += 12
            if pixels:
                yield width, height, pixels, name
    except struct.error as exc:
        raise OSError("Cooked texture data is cut short.") from exc


def decode_texture_payload(data: bytes):
    """Decode the biggest stored mip into an RGBA array."""
    import numpy as np
    best = max(_inline_mips(data), key=lambda mip: mip[0] * mip[1], default=None)
    if best is None:
        raise OSError("Cooked texture stores no readable image.")
    width, height, pixels, name = best
    if name not in FORMAT_DECODERS:
        raise OSError(f"Unsupported texture format: {name}")
    fmt, stride = FORMAT_DECODERS[name]
    if len(pixels) < _top_mip_size(width, height, stride, fmt):
        raise OSError("Cooked texture data is cut short.")
    if fmt == "raw":
        image = np.frombuffer(pixels, dtype=np.uint8,
                              count=width * height * 4).reshape(height, width, 4)
    else:
        image = _decode_blocks(pixels, width, height, fmt)
    return image if name == "PF_R8G8B8A8" else image[:, :, [2, 1, 0, 3]]


def decode_cooked_texture(object_path: str, out_path: str | Path,
                          root=None) -> Path:
    """Decode a cooked game Texture2D straight from the extracted content."""
    from PIL import Image
    image = decode_texture_payload(_cooked_texture_bytes(object_path, root))
    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image.copy()).save(destination)
    return destination


def preview_texture_path(object_path: str, root=None, timeout: int = 900,
                         use_kit: bool = True) -> Path:
    """Export a /Game/ Texture2D and convert it to a PNG for previewing.

    ``use_kit=False`` skips the slow ModdingKit fallback, for small thumbnails.
    """
    from PIL import Image
    found = cached_texture(object_path, root)
    if found:
        return Path(found)
    cached = _preview_cache_dir() / (_texture_cache_key(object_path) + ".png")
    # Reading the extracted game content is ~30x faster than a kit round trip.
    try:
        return decode_cooked_texture(object_path, cached, root)
    except (OSError, ValueError):
        if not use_kit:
            raise
    bmp = _export_texture_bmp(object_path, root, timeout)
    Image.open(bmp).convert("RGBA").save(cached)
    return cached


def preview_mesh_path(mesh_path: str | Path, root=None,
                      timeout: int = 900) -> Path:
    """A previewable (.obj/.stl) path for a mesh, converting via the kit."""
    text = str(mesh_path or "").strip()
    if text.startswith("/Game/"):
        resolved = _resolve_mesh_object_path(text, root)
        if not _game_object_exists(resolved, root):
            raise FileNotFoundError(f"Game model not found: {text}")
        try:
            return export_mesh_pskx(resolved, root, timeout)
        except (OSError, ValueError, FileNotFoundError):
            return _export_object_for_preview(resolved, root, timeout)
    path = Path(text)
    suffix = path.suffix.lower()
    if suffix in (".obj", ".stl"):
        return path
    if suffix == ".fbx":
        return _export_fbx_for_preview(path, root, timeout)
    raise ValueError("Preview needs a /Game/ mesh, .obj, .stl or .fbx.")


def load_mesh_triangles(mesh_path: str | Path, root=None, timeout: int = 900):
    """Triangles for a mesh, resolving /Game/ paths and PSKX/OBJ/STL files."""
    text = str(mesh_path)
    if text.lower().endswith(".pskx"):
        return _load_preview_mesh(text)
    return _load_preview_mesh(preview_mesh_path(text, root, timeout))


def _marker_triangles(marker):
    """Transform a marker mesh (cable plug etc.) into the preview's space."""
    import numpy as np
    triangles = marker.get("triangles") if isinstance(marker, dict) else None
    if triangles is None:
        return None
    tris = np.asarray(triangles, dtype=np.float64)
    if tris.size == 0:
        return None
    verts = tris.reshape(-1, 3)
    if marker.get("centered", True):
        verts = verts - (verts.min(0) + verts.max(0)) / 2.0
    matrix_value = marker.get("matrix")
    if matrix_value is not None:
        matrix = np.asarray(matrix_value, dtype=np.float64).reshape(3, 3)
    else:
        rotation_value = marker.get("rotation")
        rotation = list(rotation_value if rotation_value is not None
                        else (0.0, 0.0, 0.0))
        rotation = (rotation + [0.0, 0.0, 0.0])[:3]
        matrix = rotation_matrix(*rotation)
    point_value = marker.get("point")
    point = np.asarray(point_value if point_value is not None
                       else (0.0, 0.0, 0.0), dtype=np.float64)[:3]
    scale_value = marker.get("scale")
    scale = 1.0 if scale_value is None else float(scale_value)
    return (verts @ matrix.T * scale + point).reshape(-1, 3, 3)


MESH_GRAY = 0.55
MESH_BACKGROUND = 0xFF191C21


def _rasterize(xs, ys, zs, size: int, zbuf, ids, first_id: int) -> None:
    """Draw triangles into a flat depth buffer and face-number buffer.

    Works on every triangle at once: each one is split into the pixel rows it
    covers, then each row into its pixels.
    """
    import numpy as np
    area = ((xs[:, 1] - xs[:, 0]) * (ys[:, 2] - ys[:, 0])
            - (xs[:, 2] - xs[:, 0]) * (ys[:, 1] - ys[:, 0]))
    top = np.maximum(np.ceil(ys.min(1)), 0).astype(np.int64)
    bottom = np.minimum(np.floor(ys.max(1)), size - 1).astype(np.int64)
    keep = np.where((np.abs(area) > 1e-9) & (bottom >= top)
                    & (xs.max(1) >= 0) & (xs.min(1) <= size - 1))[0]
    if not len(keep):
        return
    xs, ys, zs, area = xs[keep], ys[keep], zs[keep], area[keep]
    heights = bottom[keep] - top[keep] + 1
    tri = np.repeat(np.arange(len(keep)), heights)
    row = (np.arange(len(tri)) - np.repeat(np.cumsum(heights) - heights, heights)
           + top[keep][tri])

    # A row is covered between the edges facing left and those facing right.
    left = np.zeros(len(tri))
    right = np.full(len(tri), float(size - 1))
    sign = np.sign(area)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        slope = (-sign * (ys[:, b] - ys[:, a]))[tri]
        offset = (sign * (xs[:, b] - xs[:, a]))[tri] * (row - ys[:, a][tri]) \
            - slope * xs[:, a][tri]
        flat = slope == 0
        cross = -offset / np.where(flat, 1.0, slope)
        left = np.where(slope > 0, np.maximum(left, cross), left)
        right = np.where(slope < 0, np.minimum(right, cross), right)
        right = np.where(flat & (offset < 0), -1.0, right)
    start = np.ceil(left - 1e-6).astype(np.int64)
    widths = np.floor(right + 1e-6).astype(np.int64) - start + 1
    used = np.where(widths > 0)[0]
    if not len(used):
        return
    tri, row, start, widths = tri[used], row[used], start[used], widths[used]

    # Depth is a plane across each triangle.
    dz1, dz2 = zs[:, 1] - zs[:, 0], zs[:, 2] - zs[:, 0]
    step_x = (dz1 * (ys[:, 2] - ys[:, 0]) - dz2 * (ys[:, 1] - ys[:, 0])) / area
    step_y = (dz2 * (xs[:, 1] - xs[:, 0]) - dz1 * (xs[:, 2] - xs[:, 0])) / area
    step = step_x[tri]
    depth = (zs[:, 0][tri] + step * (start - xs[:, 0][tri])
             + step_y[tri] * (row - ys[:, 0][tri]))
    first_pixel = row * size + start
    faces = (keep[tri] + first_id).astype(np.int32)

    # Stay within a few million pixels at a time so huge models can't fill RAM.
    ends = np.cumsum(widths)
    begin = 0
    while begin < len(widths):
        base = ends[begin - 1] if begin else 0
        stop = max(begin + 1, int(np.searchsorted(ends, base + 4_000_000)))
        part = slice(begin, stop)
        count = widths[part]
        offsets = ends[part] - count - base
        along = np.arange(int(ends[stop - 1] - base))
        pixels = np.repeat(first_pixel[part] - offsets, count)
        pixels += along
        z = np.repeat(step[part], count)
        z *= along
        z += np.repeat(depth[part] - step[part] * offsets, count)
        z = z.astype(np.float32)
        np.maximum.at(zbuf, pixels, z)
        won = np.flatnonzero(z >= zbuf[pixels])
        ids[pixels[won]] = np.repeat(faces[part], count)[won]
        begin = stop


class MeshView:
    """Draws one model quickly from any angle.

    The slow part, finding which face covers each pixel, is remembered for the
    current angle, so painting faces and moving IO markers only recolour or add
    to the last result.
    """

    def __init__(self, triangles):
        import numpy as np
        self.triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
        if not len(self.triangles):
            raise ValueError("The mesh has no triangles to preview.")
        flat = self.triangles.reshape(-1, 3)
        self.center = (flat.min(0) + flat.max(0)) / 2.0
        # Fitting the surrounding sphere keeps the model in frame at any angle.
        self.diameter = max(
            2.0 * float(np.linalg.norm(flat - self.center, axis=1).max()), 1e-6)
        self._key = None

    def scale(self, size: int) -> float:
        """Pixels per model unit."""
        return 0.94 * size / self.diameter

    def project(self, points, yaw: float, pitch: float, size: int):
        """Screen x, screen y and depth (larger is nearer) of 3D points."""
        import numpy as np
        a, t = np.radians(float(yaw)), np.radians(float(pitch))
        turn = np.array([[np.cos(a), -np.sin(a), 0],
                         [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        tilt = np.array([[1, 0, 0], [0, np.cos(t), -np.sin(t)],
                         [0, np.sin(t), np.cos(t)]])
        view = ((np.asarray(points, dtype=np.float64) - self.center)
                @ (tilt @ turn).T)
        scale = self.scale(size)
        return (view[..., 0] * scale + size / 2.0,
                -view[..., 2] * scale + size / 2.0, view[..., 1], view)

    @staticmethod
    def _shade(view):
        import numpy as np
        # A lamp above the viewer's left shoulder. Winding differs between mesh
        # files, so turn every normal towards the viewer (+Y) first.
        light = np.array([-0.45, 0.62, 0.64])
        normals = np.cross(view[:, 1] - view[:, 0], view[:, 2] - view[:, 0])
        normals *= np.where(normals[:, 1:2] < 0, -1.0, 1.0)
        lengths = np.maximum(np.linalg.norm(normals, axis=1), 1e-9)
        return 0.38 + 0.82 * np.clip(normals @ light / lengths, 0, 1)

    @staticmethod
    def _pack(colors):
        """RGB rows (0 to 1) as 0xFFRRGGBB numbers."""
        import numpy as np
        rgb = (np.clip(colors, 0, 1) * 255).astype(np.uint32)
        return 0xFF000000 | rgb[:, 0] << 16 | rgb[:, 1] << 8 | rgb[:, 2]

    def _prepare(self, yaw: float, pitch: float, size: int) -> None:
        import numpy as np
        key = (float(yaw), float(pitch), int(size))
        if key == self._key:
            return
        x, y, z, view = self.project(self.triangles, yaw, pitch, size)
        self._depth = np.full(size * size, -np.inf, dtype=np.float32)
        self._ids = np.full(size * size, -1, dtype=np.int32)
        self._light = self._shade(view)
        _rasterize(x, y, z, size, self._depth, self._ids, 0)
        self._key = key

    def faces(self, yaw: float, pitch: float, size: int):
        """The face number under each pixel, or -1 for the background."""
        self._prepare(yaw, pitch, size)
        return self._ids.reshape(size, size)

    def pick(self, yaw: float, pitch: float, size: int, px: float, py: float):
        """The nearest (face number, 3D point) under a pixel, or None."""
        import numpy as np
        x, y, z, _view = self.project(self.triangles, yaw, pitch, size)
        ax, ay = x[:, 1] - x[:, 0], y[:, 1] - y[:, 0]
        bx, by = x[:, 2] - x[:, 0], y[:, 2] - y[:, 0]
        cx, cy = px - x[:, 0], py - y[:, 0]
        area = ax * by - bx * ay
        solid = np.abs(area) > 1e-12
        area = np.where(solid, area, 1.0)
        w1 = (cx * by - bx * cy) / area
        w2 = (ax * cy - cx * ay) / area
        weights = np.stack([1.0 - w1 - w2, w1, w2], axis=1)
        inside = np.where(solid & (weights >= 0).all(axis=1))[0]
        if not len(inside):
            return None
        face = int(inside[np.argmax((weights[inside] * z[inside]).sum(axis=1))])
        return face, weights[face] @ self.triangles[face]

    def render(self, yaw: float, pitch: float, size: int, face_colors=None,
               markers=None, background: int = MESH_BACKGROUND):
        """A (size, size) picture of 0xFFRRGGBB pixels."""
        import numpy as np
        self._prepare(yaw, pitch, size)
        if face_colors is None:
            face_colors = np.full((len(self.triangles), 3), MESH_GRAY)
        # The background is the last entry because its face number is -1.
        palette = [self._pack(np.asarray(face_colors) * self._light[:, None])]
        ids = self._ids
        shapes = [(marker, _marker_triangles(marker)) for marker in markers or []]
        shapes = [(marker, tris) for marker, tris in shapes if tris is not None]
        if shapes:
            ids, depth = ids.copy(), self._depth.copy()
            total = len(self.triangles)
            for marker, tris in shapes:
                x, y, z, view = self.project(tris, yaw, pitch, size)
                _rasterize(x, y, z, size, depth, ids, total)
                total += len(tris)
                color = np.array(marker.get("color") or (0.80, 0.82, 0.88))
                palette.append(self._pack(color * self._shade(view)[:, None]))
        palette.append(np.array([background]))
        table = np.concatenate(palette).astype(np.uint32)
        return table[ids].reshape(size, size)


def render_mesh_preview(mesh_path: str | Path, out_path: str | Path,
                        size: int = 640, yaw: float = 35.0,
                        pitch: float = -22.0, root=None, timeout: int = 900,
                        triangles=None) -> Path:
    """Save a smooth gray picture of a mesh (.obj, .stl, .pskx or /Game/)."""
    import numpy as np
    from PIL import Image
    view = MeshView(triangles if triangles is not None
                    else load_mesh_triangles(mesh_path, root, timeout))
    pixels = view.render(yaw, pitch, size * 2)
    rgb = np.stack([pixels >> shift & 255 for shift in (16, 8, 0)], axis=2)
    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb.astype(np.uint8)).resize(
        (size, size), Image.Resampling.BOX).save(destination)
    return destination


def prune_staged_icons(workspace_path: str | Path, used_object_paths,
                       root: str | Path | None = None) -> list[str]:
    """Remove staged AOYIcons files that no mission refers to."""
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    package_name = metafile.get("package_folder") or ""
    if not package_name:
        return []
    icon_dir = workspace / package_name / "Astro" / "Content" / "AOYIcons"
    if not icon_dir.is_dir():
        return []
    used = set()
    extra_paths = list(used_object_paths or [])
    try:
        item_plan = read_item_plan(workspace, root)
        extra_paths.extend(str(entry.get("icon") or "")
                           for entry in item_plan.get("items") or [])
    except (ValueError, OSError):
        pass
    for path in extra_paths:
        leaf = str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if leaf:
            used.add(leaf)
    removed = []
    for file in sorted(icon_dir.glob("*")):
        if not file.is_file() or file.suffix.lower() not in (".uasset", ".uexp", ".ubulk"):
            continue
        if file.stem in used:
            continue
        file.unlink()
        removed.append(f"Astro/Content/AOYIcons/{file.name}")
    try:
        icon_dir.rmdir()
    except OSError:
        pass
    return removed


def game_mods_dir() -> Path | None:
    """Locate the Astroneer Mod Loader's mods folder, when it can be found.

    Windows: %LOCALAPPDATA%/Astro/Saved/Mods
    Linux:   the same folder inside Steam's Proton prefix.
    Any OS:  $AOY_GAME_MODS, when set.
    """
    override = os.environ.get("AOY_GAME_MODS")
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Astro" / "Saved" / "Mods"
    for library in _steam_libraries():
        saved = (library / "steamapps/compatdata" / ASTRONEER_STEAM_ID
                 / "pfx/drive_c/users/steamuser/AppData/Local/Astro/Saved")
        if saved.is_dir():
            return saved / "Mods"
    return None


def _parse_mod_pak(pak: Path) -> dict | None:
    """Read a mod loader pak file name into mod id, version and priority."""
    match = re.fullmatch(
        r"([0-9]{1,3})-(.+)-([0-9]+\.[0-9]+\.[0-9]+)(?:_P)?\.pak",
        pak.name, re.IGNORECASE)
    if not match:
        return None
    priority = int(match.group(1))
    if priority >= 999:             # 999 is the mod integrator itself.
        return None
    return {"mod_id": match.group(2), "version": match.group(3),
            "priority": priority, "path": pak}


def installed_game_mods(mods_dir: str | Path | None = None,
                        exclude: str = "") -> list[dict]:
    """The mods installed in the mod loader's Mods folder, newest of each.

    Mods are read from the .pak file names, the way the mod loader stores
    them. The integrator and a mod named by ``exclude`` are left out.
    """
    folder = Path(mods_dir) if mods_dir is not None else game_mods_dir()
    if folder is None or not folder.is_dir():
        return []
    newest: dict[str, dict] = {}
    for pak in sorted(folder.glob("*.pak")):
        if not pak.is_file():
            continue
        found = _parse_mod_pak(pak)
        if found is None:
            continue
        key = found["mod_id"].casefold()
        if exclude and key == str(exclude).casefold():
            continue
        have = newest.get(key)
        if have is None or (_version_parts(found["version"]),
                            found["priority"]) > (
                _version_parts(have["version"]), have["priority"]):
            newest[key] = found
    return sorted(newest.values(),
                  key=lambda mod: (mod["priority"], mod["mod_id"].casefold()))


def _mod_paks_by_id(folder) -> dict[str, dict]:
    """The newest pak of each mod in one folder, keyed by mod id in lower case."""
    result: dict[str, dict] = {}
    if folder is None or not Path(folder).is_dir():
        return result
    for pak in sorted(Path(folder).glob("*.pak")):
        if not pak.is_file():
            continue
        found = _parse_mod_pak(pak)
        if found is None:
            continue
        key = found["mod_id"].casefold()
        have = result.get(key)
        if have is None or (_version_parts(found["version"]),
                            found["priority"]) > (
                _version_parts(have["version"]), have["priority"]):
            result[key] = found
    return result


def safe_launch_extra_paks(workspace_path: str | Path,
                           root: str | Path | None = None,
                           paks_dir: str | Path | None = None,
                           mods_dir: str | Path | None = None) -> list[Path]:
    """The pak files of the other mods a Safe Launch has to keep on.

    A needed mod that is already switched on comes from the Paks folder the
    game loads; one that is only installed falls back to the Mods folder.
    Mods that aren't installed at all are skipped (Validate Mod warns).
    """
    workspace = _resolve_workspace(workspace_path, root)
    metafile = read_mod_metafile(workspace, root)
    deps = read_mod_dependencies(workspace, root)
    if not deps:
        return []
    own_id = str(metafile.get("mod_name") or workspace.name).casefold()
    try:
        active = Path(paks_dir) if paks_dir is not None else _game_paks_dir()
    except OSError:
        active = None
    if mods_dir is None:
        mods_dir = game_mods_dir()
    switched_on = _mod_paks_by_id(active)
    installed = _mod_paks_by_id(mods_dir)
    result: list[Path] = []
    for mod_id in deps:
        key = mod_id.casefold()
        if key == own_id:
            continue
        found = switched_on.get(key) or installed.get(key)
        if found is not None:
            path = found["path"].resolve()
            if path not in result:
                result.append(path)
    return result


def install_mod_to_game(pak_path: str | Path,
                        mods_dir: str | Path | None = None) -> Path:
    """Copy an exported mod pak into the game's mod loader folder."""
    archive = Path(pak_path).expanduser().resolve()
    if archive.suffix.lower() != ".pak" or not archive.is_file():
        raise ValueError(f"Not a mod pak: {archive}")
    target = Path(mods_dir).expanduser() if mods_dir is not None else game_mods_dir()
    if target is None:
        raise FileNotFoundError(
            "Could not find the Astroneer Mod Loader folder. "
            "Set AOY_GAME_MODS to its path."
        )
    target.mkdir(parents=True, exist_ok=True)
    destination = target / archive.name
    shutil.copy2(archive, destination)
    return destination


# Safe Launch: the game only loads the mods in Saved/Paks. That whole folder is
# set aside untouched while a temporary one holds just this mod, and is put
# back afterwards. The mod loader's own list and its Mods folder stay as is.
SAFE_KEPT = "Paks (your mods, kept by AOY)"
SAFE_NEW = "Paks (AOY is getting ready)"
SAFE_EXTRA = "Paks (left over from Safe Launch)"
SAFE_MARK = "AOY Safe Launch.txt"
INTEGRATOR_PAK = "999-AstroModIntegrator_P.pak"
_safe_lock = threading.RLock()


def _game_paks_dir() -> Path:
    mods = game_mods_dir()
    if mods is None or not mods.is_dir():
        raise OSError("AOY can't find your mods. Open AstroModLoader Classic "
                      "once, then try again.")
    return mods.parent / "Paks"


def game_running() -> bool:
    """Whether Astroneer is open right now."""
    found = subprocess.run(
        ["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
        errors="replace", timeout=30, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return any(line.lower().startswith(('"astro-', '"astro.exe"'))
               for line in found.stdout.splitlines())


def _integrate_mods(folder: Path) -> None:
    """Let the mod loader's own helper tell the game about these mods."""
    tool = (Path(os.environ.get("LOCALAPPDATA") or "") / "AstroModLoader"
            / "ModIntegrator.exe")
    game = find_game_pak()
    if not tool.is_file():
        raise OSError("Safe Launch needs AstroModLoader Classic. Open it once, "
                      "then try again.")
    if game is None:
        raise OSError("AOY can't find Astroneer. Use File > Locate Game "
                      "Folder first.")
    done = _run([str(tool), "-i", str(folder), "-g", str(game.parent),
                 "--extract_lua"], timeout=300)
    if done.returncode or not (folder / INTEGRATOR_PAK).is_file():
        raise OSError("The mod loader couldn't get this mod ready.\n"
                      + format_process_result(done)[-400:])


def safe_mods_active() -> bool:
    """Whether the user's other mods are set aside right now."""
    try:
        return (_game_paks_dir().parent / SAFE_KEPT).is_dir()
    except OSError:
        return False


def start_safe_mods(pak: str | Path, extra_paks=()) -> None:
    """Make this exported mod, and any mods it needs, the only ones loaded."""
    with _safe_lock:
        paks = _game_paks_dir()
        if game_running():
            raise OSError("Close Astroneer first, then try again.")
        if safe_mods_active() and not end_safe_mods():
            raise OSError("Your other mods couldn't be put back yet. Close "
                          "Astroneer and AstroModLoader, then try again.")
        sources = [Path(pak).expanduser().resolve()]
        for item in extra_paks or ():
            source = Path(item).expanduser().resolve()
            if source.suffix.lower() != ".pak" or not source.is_file():
                raise ValueError(f"Not a mod pak: {source}")
            sources.append(source)
        names = [source.name for source in sources]
        if len(set(names)) != len(names):
            raise ValueError("Two of these mods have the same pak file name.")
        kept, new = paks.parent / SAFE_KEPT, paks.parent / SAFE_NEW
        if new.exists():
            shutil.rmtree(new)          # Ours, from a start that stopped.
        new.mkdir()
        try:
            for source in sources:
                shutil.copy2(source, new / source.name)
            _integrate_mods(new)
            (new / SAFE_MARK).write_text(
                "AOY made this folder for Safe Launch. Your own mods are in "
                f"'{SAFE_KEPT}' and come back when the game closes.\n"
                + "\n".join(names) + "\n",
                encoding="utf-8")
            paks.mkdir(exist_ok=True)
            paks.rename(kept)
            try:
                new.rename(paks)
            except OSError:
                kept.rename(paks)
                raise
        except PermissionError as error:
            raise OSError("Another program is using your mods. Close "
                          "AstroModLoader and try again.") from error
        finally:
            if new.exists():
                shutil.rmtree(new, ignore_errors=True)


def end_safe_mods() -> bool:
    """Put the user's own mods back; False if there is nothing to do yet."""
    with _safe_lock:
        if not safe_mods_active() or game_running():
            return False
        paks = _game_paks_dir()
        kept = paks.parent / SAFE_KEPT
        if paks.exists():
            # Something else may have added files meanwhile. Keep those.
            known = {file.name for file in game_mods_dir().iterdir()}
            known |= {INTEGRATOR_PAK, SAFE_MARK, "UE4SS"}
            try:
                lines = (paks / SAFE_MARK).read_text(
                    encoding="utf-8").splitlines()
                known |= {line.strip() for line in lines[1:] if line.strip()}
            except (OSError, IndexError):
                pass
            extra = [file for file in paks.iterdir()
                     if file.name not in known]
            aside = paks.parent / (SAFE_EXTRA if extra else SAFE_NEW)
            number = 2
            while aside.exists():
                aside = paks.parent / f"{SAFE_EXTRA} {number}"
                number += 1
            paks.rename(aside)
            try:
                kept.rename(paks)
            except OSError:
                aside.rename(paks)
                raise
            if not extra:
                shutil.rmtree(aside, ignore_errors=True)
        else:
            kept.rename(paks)
        return True


def launch_game() -> None:
    """Start Astroneer the way Steam does."""
    os.startfile(f"steam://run/{ASTRONEER_STEAM_ID}")


def wait_for_game(start_within: float = 300, every: float = 2) -> bool:
    """Wait until the game closes, then put the user's mods back.

    Returns whether the game was seen at all. If it never opens, the mods
    come back after ``start_within`` seconds.
    """
    import time
    end, seen, gone = time.monotonic() + start_within, False, 0
    while gone < 2:
        try:
            running = game_running()
        except (OSError, subprocess.SubprocessError):
            running = True                  # Not sure, so leave it all alone.
        if running:
            seen, gone = True, 0
        elif seen or time.monotonic() > end:
            gone += 1
        time.sleep(every)
    for _attempt in range(30):
        try:
            if end_safe_mods() or not safe_mods_active():
                break
        except OSError:
            pass                            # A file is still in use.
        time.sleep(every)
    return seen


def _refuse_crashing_items(package: Path) -> None:
    """Stop before exporting an item that would crash the game."""
    items = package / "Astro/Content/Mods/AOY"
    if not items.is_dir():
        return
    try:
        audit = _aoytrade_json("audit-assets", items, timeout=300)
    except (ValueError, OSError):
        return
    for finding in audit.get("value_issues") or []:
        if finding.get("prop") in ("Logic", "Model"):
            name = Path(str(finding.get("rel"))).stem
            name = name.removesuffix("_BP").removesuffix("Body")
            raise ValueError(f"{name}: {finding.get('message')}")


def pack_pak(input_directory: str | Path, output_pak: str | Path,
             repak_path: str | Path | None = None,
             version: str = "V4",
             compression: str = "Zlib",
             timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    import tempfile
    repak = _find_repak(repak_path)
    source = Path(input_directory).expanduser().resolve()
    destination = Path(output_pak).expanduser().resolve()
    if not repak or not repak.is_file():
        raise FileNotFoundError(f"repak executable not found: {repak or 'repak'}")
    if not source.is_dir():
        raise FileNotFoundError(f"Pak input directory not found: {source}")
    if destination.suffix.lower() != ".pak":
        raise ValueError("output_pak must have a .pak extension")
    _refuse_crashing_items(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aoy-pack-") as tmp:
        clean = Path(tmp) / source.name
        shutil.copytree(source, clean, ignore=shutil.ignore_patterns("*.bak", "*.bak.*", "*~", "versions"),
                         symlinks=False)
        try:
            # Files saved by an older AOY can miss links the game needs.
            _aoytrade_json("link-assets", clean, timeout=1800)
        except (ValueError, OSError):
            pass
        return _run([str(repak.resolve()), "pack", str(clean), str(destination),
                     "--version", version, "--compression", compression], timeout)


def unpack_pak(input_pak: str | Path, output_directory: str | Path,
               repak_path: str | Path | None = None,
               timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    repak = _find_repak(repak_path)
    archive = Path(input_pak).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve()
    if not repak or not repak.is_file():
        raise FileNotFoundError(f"repak executable not found: {repak or 'repak'}")
    if not archive.is_file():
        raise FileNotFoundError(f"Pak file not found: {archive}")
    output.mkdir(parents=True, exist_ok=True)
    return _run([str(repak.resolve()), "unpack", str(archive), "--output", str(output)], timeout)


def import_mod_from_pak(pak_path: str | Path, root: str | Path | None = None,
                        repak_path: str | Path | None = None,
                        timeout: int | None = None) -> Path:
    import tempfile
    archive = Path(pak_path).expanduser().resolve()
    if not archive.is_file() or archive.suffix.lower() != ".pak":
        raise ValueError(f"Select a .pak file: {archive}")
    match = re.fullmatch(r"([0-9]{1,3})-(.+)-([0-9]+\.[0-9]+\.[0-9]+)(?:_P)?", archive.stem)
    if match:
        # Import accepts the full mod range (0-998); 999 is the mod integrator,
        # so anything higher is clamped down rather than rejected outright.
        try:
            priority_value = int(match.group(1))
        except ValueError:
            priority_value = 0
        priority_value = min(max(priority_value, 0), 998)
        mod_id = _validate_mod_id(match.group(2))
        version_value = _validate_mod_version(match.group(3))
    else:
        stem = archive.stem
        for suffix in ("_P", "-P"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        mod_id = _validate_mod_id(stem)
        priority_value = 0
        version_value = "0.1.0"
    workspaces = _workspace_path(root)
    workspaces.mkdir(parents=True, exist_ok=True)
    workspace = workspaces / mod_id
    if workspace.exists():
        raise FileExistsError(f"A workspace named '{mod_id}' already exists.")
    tmpdir = Path(tempfile.mkdtemp(prefix="aoy-import-"))
    try:
        result = unpack_pak(archive, tmpdir, repak_path, timeout)
        if result.returncode != 0:
            detail = format_process_result(result) or f"repak exited with code {result.returncode}"
            raise RuntimeError(detail)
        children = [item for item in tmpdir.iterdir()]
        if not children:
            raise ValueError(f"Nothing inside this .pak: {archive.name}")
        workspace.mkdir(exist_ok=False)
        package = workspace / _package_folder_name(priority_value, mod_id, version_value)
        package.mkdir()
        for item in children:
            shutil.move(str(item), str(package / item.name))
        metadata_path = package / "metadata.json"
        metadata: dict = {}
        if metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}
        metadata.update({
            "schema_version": 2,
            "name": mod_id,
            "mod_id": mod_id,
            "version": version_value,
        })
        _write_json(metadata_path, metadata)
        try:
            (workspace / SELECT_MARKER).touch(exist_ok=True)
        except OSError:
            pass
    except BaseException:
        if workspace.exists():
            shutil.rmtree(workspace, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return workspace.resolve()


def format_process_result(result: subprocess.CompletedProcess[str]) -> str:
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())


if __name__ == "__main__":
    print("This module provides AOY backend functions. Start interface.py to use AOY.")


# ---- Getting ready ahead of time -------------------------------------------
def warm_up() -> None:
    """Read what the editors need, so that opening them later is quick."""
    folder = _game_memory_dir()
    if folder is None or (folder / "warm.json").is_file():
        return
    for read in (item_editor_data, list_item_types, resource_trade_items,
                 recipe_usage_index, list_research_items,
                 list_generators, list_power_devices, list_canister_capacities,
                 list_tappable_plants):
        try:
            read()
        except (OSError, ValueError):
            pass                # The editor will show the problem itself.
    _write_memory(folder / "warm.json", {"done": True})


def start_warm_up() -> None:
    """Warm up in a quiet background process, once per game version."""
    folder = _game_memory_dir()
    if folder is None or (folder / "warm.json").is_file():
        return
    quiet = {}
    if sys.platform == "win32":
        quiet["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                  | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    try:
        subprocess.Popen(
            [sys.executable, "-c", "import core; core.warm_up()"],
            cwd=Path(__file__).resolve().parent, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **quiet)
    except OSError:
        pass
