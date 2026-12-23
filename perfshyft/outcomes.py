"""Learning from past results (not model training), kept without private details.

A record holds only a random project id, the component kind, target, language,
whether size, memory and startup limits were met, the measured values, whether
the language was later changed and a reason code. Never names, paths, summaries
or code.
"""

from __future__ import annotations

import math
import secrets

from . import store
from .engine import canonical_language, load_data
from .gate import GateError, _directory, read_decision, write_decision

REASONS = ("none", "performance", "memory", "startup", "package_size", "correctness", "library_gap",
           "platform_gap", "tooling", "team_preference", "other")
FILE = "outcomes.json"
# (evaluation limit, record key, measured key)
MEASURES = (("max_package_mb", "package", "package_mb"), ("max_memory_mb", "memory", "memory_mb"),
            ("max_startup_ms", "startup", "startup_ms"))


def _parts(decision: dict, component: str | None, detailed: bool) -> list[int]:
    names = [c["component"] for c in decision["choices"]]
    if component is not None:
        if component not in names:
            raise GateError(f"no component '{component}' in this decision (has: {', '.join(names)})")
        return [names.index(component)]
    if detailed and len(names) > 1:
        raise GateError(f"give --component for measurements or a change (one of: {', '.join(names)})")
    return list(range(len(names)))


def _key(entry: dict) -> tuple:
    """A project has one record per kind, target and language it used."""
    return entry["id"], entry["kind"], entry["target"], entry["language"]


def record(project: str, component: str | None = None, measured: dict | None = None,
           changed_from: str | None = None, reason: str = "none") -> dict:
    """Add or update the result of a working project; running it again never counts twice."""
    measured = {key: value for key, value in (measured or {}).items() if value is not None}
    for key, value in measured.items():
        if not math.isfinite(value) or value < 0:
            raise GateError(f"{key} must be a number of 0 or more")
    if reason not in REASONS:
        raise GateError(f"reason must be one of: {', '.join(REASONS)}")
    if changed_from is not None:
        changed_from = canonical_language(changed_from)
        if changed_from not in load_data()[0]["languages"]:
            raise GateError("--changed-from must name a language PerfShyft knows")
        if reason == "none":
            raise GateError("a changed language needs a --reason code")
    root = _directory(project)
    decision = read_decision(root)
    parts = _parts(decision, component, bool(measured) or changed_from is not None)
    if "id" not in decision:
        decision = {"id": secrets.token_hex(12), **decision}
        write_decision(root, decision)
    records = store.read_json(FILE, [])
    added = []
    for part in parts:
        spec = decision["evaluation"]["components"][part]
        targets = spec["target"] if isinstance(spec["target"], list) else [spec["target"]]
        language = changed_from or decision["choices"][part]["language_id"]
        limits = {}
        for field, key, name in MEASURES:
            if field not in spec:
                limits[key] = "no_limit"
            elif name not in measured:
                limits[key] = "unknown"
            else:
                limits[key] = "yes" if measured[name] <= spec[field] else "no"
        entry = {
            "id": decision["id"], "kind": spec["kind"], "target": "+".join(sorted(set(targets))),
            "language": language, "limits": limits,
            "measured": {name: measured.get(name, "unknown") for _, _, name in MEASURES},
            "changed": changed_from is not None, "reason": reason,
        }
        records = [r for r in records if _key(r) != _key(entry)]
        records.append(entry)
        added.append(entry)
    store.write_json(FILE, records)
    return {"recorded": added, "projects": len({r["id"] for r in records})}


def show() -> dict:
    records = store.read_json(FILE, [])
    minimum = load_data()[0]["weights"]["results_min_projects"][0]
    groups: dict[str, set] = {}
    for entry in records:
        groups.setdefault(f"{entry['kind']} on {entry['target']}", set()).add(entry["id"])
    return {
        "projects": len({r["id"] for r in records}),
        "groups": {key: {"projects": len(ids), "adjusts_scores": len(ids) >= minimum}
                   for key, ids in sorted(groups.items())},
        "records": records,
    }


def reset() -> dict:
    count = len(store.read_json(FILE, []))
    (store.data_dir() / FILE).unlink(missing_ok=True)
    return {"removed": count}
