#!/usr/bin/env python3
"""Install PerfShyft into OMP: one skill, one MCP entry, one hook, and a launcher link.

Every OMP file that changes is first copied to private/omp-backups/<timestamp>/.
Other entries are preserved. Running it again only rewrites what differs.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AGENT = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp" / "agent")
LAUNCHER = Path.home() / ".local" / "bin" / "perfshyft"
FILES = {
    "skill": (REPO / "skill" / "perfshyft" / "SKILL.md", AGENT / "skills" / "perfshyft" / "SKILL.md"),
    "hook": (REPO / "integrations" / "omp" / "perfshyft-gate.ts", AGENT / "hooks" / "pre" / "perfshyft-gate.ts"),
}
MCP = AGENT / "mcp.json"


def mcp_update() -> str | None:
    """New mcp.json text, or None when the entry is already current."""
    config = json.loads(MCP.read_text("utf-8")) if MCP.exists() else {}
    servers = config.setdefault("mcpServers", {})
    entry = {"type": "stdio", "command": str(LAUNCHER), "args": ["mcp"]}
    if servers.get("perfshyft") == entry:
        return None
    servers["perfshyft"] = entry
    return json.dumps(config, indent=2) + "\n"


def main() -> int:
    if not AGENT.is_dir():
        print(f"OMP agent directory not found: {AGENT}", file=sys.stderr)
        return 1
    target = REPO / "bin" / "perfshyft"
    if LAUNCHER.is_symlink() or LAUNCHER.exists():
        if not (LAUNCHER.is_symlink() and LAUNCHER.resolve() == target.resolve()):
            print(f"{LAUNCHER} already exists and is not this PerfShyft; move it first", file=sys.stderr)
            return 1
    changes = {name: source.read_text("utf-8") for name, (source, dest) in FILES.items()
               if not dest.exists() or dest.read_text("utf-8") != source.read_text("utf-8")}
    mcp_text = mcp_update()
    if mcp_text is not None:
        changes["mcp"] = mcp_text
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backups = REPO / "private" / "omp-backups" / stamp
    actions = []
    for name, text in changes.items():
        dest = MCP if name == "mcp" else FILES[name][1]
        record = {"item": name, "file": str(dest), "backup": None}
        if dest.exists():
            copy = backups / dest.relative_to(AGENT)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, copy)
            record["backup"] = str(copy)
        dest.parent.mkdir(parents=True, exist_ok=True)
        scratch = dest.with_name(dest.name + ".perfshyft-tmp")
        scratch.write_text(text, "utf-8")
        if dest.exists():
            shutil.copymode(dest, scratch)
        os.replace(scratch, dest)
        actions.append(record)
    if not LAUNCHER.is_symlink():
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        LAUNCHER.symlink_to(target)
        actions.append({"item": "launcher", "file": str(LAUNCHER), "backup": None})
    if actions:
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "manifest.json").write_text(json.dumps(actions, indent=2) + "\n", "utf-8")
    print(json.dumps({"changed": actions}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
