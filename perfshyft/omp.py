"""PerfShyft's own entries in OMP: a skill, an MCP server, a write hook and a launcher link.

Only those four are ever changed; each existing file is copied to
private/omp-backups/<timestamp>/ first and every other entry is preserved.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
from pathlib import Path

from . import store

LAUNCHED = store.ROOT / "bin" / "perfshyft"
SOURCES = {
    "skill": store.ROOT / "skill" / "perfshyft" / "SKILL.md",
    "hook": store.ROOT / "integrations" / "omp" / "perfshyft-gate.ts",
}
# A line only PerfShyft's own file has, checked before it is removed.
_MARKS = {"skill": "\nname: perfshyft\n", "hook": "PerfShyft gate for OMP"}


class OmpError(Exception):
    pass


def paths() -> dict:
    agent = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp" / "agent")
    return {
        "agent": agent,
        "launcher": Path.home() / ".local" / "bin" / "perfshyft",
        "skill": agent / "skills" / "perfshyft" / "SKILL.md",
        "hook": agent / "hooks" / "pre" / "perfshyft-gate.ts",
        "mcp": agent / "mcp.json",
    }


class _Backups:
    def __init__(self, root: Path | None):
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.folder = (root or store.ROOT / "private" / "omp-backups") / stamp
        self.actions: list[dict] = []

    def keep(self, item: str, path: Path, where: dict) -> None:
        record = {"item": item, "file": str(path), "backup": None}
        if path.is_file() and not path.is_symlink():
            base = where["agent"] if path.is_relative_to(where["agent"]) else path.parent
            copy = self.folder / path.relative_to(base)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)
            record["backup"] = str(copy)
        self.actions.append(record)

    def write_manifest(self) -> None:
        if self.actions:
            store.write_text(self.folder / "manifest.json", json.dumps(self.actions, indent=2) + "\n")


def _owns_launcher(path: Path) -> bool:
    return path.is_symlink() and path.resolve() == LAUNCHED.resolve()


def _owns_file(item: str, path: Path) -> bool:
    return path.is_file() and _MARKS[item] in path.read_text("utf-8")


def _config(path: Path) -> dict:
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def _owns_server(entry, launcher: Path) -> bool:
    if not isinstance(entry, dict) or entry.get("args") != ["mcp"]:
        return False
    command = Path(str(entry.get("command", "")))
    return command == launcher or (command.name == "perfshyft" and command.resolve() == LAUNCHED.resolve())


def _write_config(path: Path, config: dict) -> None:
    mode = path.stat().st_mode if path.exists() else None
    store.write_text(path, json.dumps(config, indent=2) + "\n")
    if mode is not None:
        os.chmod(path, mode)


def install(backup_root: Path | None = None) -> list[dict]:
    """Install or update the four entries; running it again only rewrites what differs."""
    where = paths()
    if not where["agent"].is_dir():
        raise OmpError(f"OMP agent directory not found: {where['agent']}")
    launcher = where["launcher"]
    if (launcher.is_symlink() or launcher.exists()) and not _owns_launcher(launcher):
        raise OmpError(f"{launcher} exists and is not this PerfShyft; move it first")
    backups = _Backups(backup_root)
    for item, source in SOURCES.items():
        dest, text = where[item], source.read_text("utf-8")
        if not dest.exists() or dest.read_text("utf-8") != text:
            backups.keep(item, dest, where)
            store.write_text(dest, text)
    config = _config(where["mcp"])
    entry = {"type": "stdio", "command": str(launcher), "args": ["mcp"]}
    if config.setdefault("mcpServers", {}).get("perfshyft") != entry:
        config["mcpServers"]["perfshyft"] = entry
        backups.keep("mcp", where["mcp"], where)
        _write_config(where["mcp"], config)
    if not launcher.is_symlink():
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.symlink_to(LAUNCHED)
        backups.actions.append({"item": "launcher", "file": str(launcher), "backup": None})
    backups.write_manifest()
    return backups.actions


def uninstall(backup_root: Path | None = None) -> dict:
    """Remove only PerfShyft's own entries; anything that is not ours is kept and reported."""
    where = paths()
    backups = _Backups(backup_root)
    kept: list[str] = []
    for item in SOURCES:
        path = where[item]
        if not path.exists():
            continue
        if not _owns_file(item, path):
            kept.append(f"{path}: not PerfShyft's file")
            continue
        backups.keep(item, path, where)
        path.unlink()
    skill_dir = where["skill"].parent
    if skill_dir.is_dir() and not any(skill_dir.iterdir()):
        skill_dir.rmdir()
    config = _config(where["mcp"])
    entry = config.get("mcpServers", {}).get("perfshyft")
    if entry is not None:
        if _owns_server(entry, where["launcher"]):
            backups.keep("mcp", where["mcp"], where)
            del config["mcpServers"]["perfshyft"]
            _write_config(where["mcp"], config)
        else:
            kept.append(f"{where['mcp']}: the perfshyft entry runs something else")
    launcher = where["launcher"]
    if launcher.is_symlink() or launcher.exists():
        if _owns_launcher(launcher):
            backups.keep("launcher", launcher, where)
            launcher.unlink()
        else:
            kept.append(f"{launcher}: not a link to this PerfShyft")
    backups.write_manifest()
    return {"removed": [a["file"] for a in backups.actions], "kept": kept,
            "backups": str(backups.folder) if backups.actions else None}


def installed() -> dict:
    where = paths()
    return {
        "launcher": _owns_launcher(where["launcher"]),
        "skill": _owns_file("skill", where["skill"]),
        "hook": _owns_file("hook", where["hook"]),
        "mcp": _owns_server(_config(where["mcp"]).get("mcpServers", {}).get("perfshyft"), where["launcher"]),
    }
