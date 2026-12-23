"""The decision file and the per-file gate that enforces it."""

from __future__ import annotations

import datetime as dt
import difflib
import fnmatch
import json
import os
import tempfile
from pathlib import Path

from .engine import decide, language_name, load_data
from .schema import clean_path

DECISION_FILE = "perfshyft.decision.json"
# Never gated or counted: installed dependencies and compiler output.
VENDORED = {"node_modules", "vendor", "venv", ".venv", "__pycache__", "target", "Pods", "DerivedData", "zig-out"}
SCAN_SKIP = VENDORED | {"build", "dist"}
SCAN_LIMIT = 5000


class GateError(Exception):
    """PerfShyft cannot judge this request."""


def source_language(path: str) -> str | None:
    """Language id of a source file; None for docs, config, data and supporting languages."""
    data, _ = load_data()
    name = os.path.basename(path).lower()
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in data["config_patterns"]):
        return None
    ext = os.path.splitext(name)[1]
    for lang, spec in data["languages"].items():
        if ext in spec["extensions"]:
            return lang
    return next((lang for lang, exts in data["other_source"].items() if ext in exts), None)


def _verdict(allowed: bool, reason: str, **extra) -> dict:
    return {"allowed": allowed, "reason": reason, **extra}


def _depth(path: str) -> int:
    return 0 if path == "." else path.count("/") + 1


def evaluate_path(decision: dict, rel: str) -> dict:
    """Judge a project-relative source path against a full decision."""
    if not isinstance(decision, dict) or not isinstance(decision.get("allowed"), list):
        raise GateError("not a full PerfShyft decision: pass decide --full output or the saved file")
    rel = clean_path(rel)
    if rel is None or rel == ".":
        raise GateError("give a file path relative to the project root")
    if os.path.basename(rel) == DECISION_FILE:
        return _verdict(False, f"{DECISION_FILE} records the decision; change it only with perfshyft save.")
    lang = source_language(rel)
    if lang is None:
        return _verdict(True, "documentation, configuration, data or a supporting language")
    parts = rel.split("/")
    if VENDORED.intersection(parts[:-1]):
        return _verdict(True, "vendored or generated directory")
    entries = decision["allowed"]
    inside = [e for e in entries if e["path"] == "." or rel.startswith(e["path"] + "/")]
    if inside:
        deepest = max(_depth(e["path"]) for e in inside)
        inside = [e for e in inside if _depth(e["path"]) == deepest]
    else:
        inside = entries
    extensions = sorted({x for e in inside for x in e["extensions"]})
    ext = os.path.splitext(parts[-1])[1].lower()
    scope = ", ".join(sorted({e["path"] for e in inside}))
    scope = "this project" if scope == "." else scope
    if "*" in extensions or ext in extensions:
        return _verdict(True, f"{language_name(lang)} is allowed in {scope}", language=language_name(lang))
    who = {name for e in inside for name in e.get("components", [])}
    uses = sorted({c["language"] for c in decision.get("choices", []) if c.get("component") in who and c.get("language")}
                  | {name.removeprefix("existing ") for name in who if name.startswith("existing ")})
    return _verdict(
        False,
        f"PerfShyft blocked {rel}: {language_name(lang)} ({ext}) is not allowed in {scope}. "
        f"The decision uses {', '.join(uses) or 'no source language'} there (allowed: {', '.join(extensions)}). "
        f"Write it in an allowed language. Do not edit {DECISION_FILE}; if the target, main operation or a "
        "required library changed, decide again and save with the user's approval.",
        language=language_name(lang),
    )


def _shared_folders() -> set[Path]:
    home = Path.home().resolve()
    folders = [home, Path("/"), Path("/tmp"), Path(tempfile.gettempdir()), home / "Desktop",
               home / "Documents", home / "Downloads"]
    return {f.resolve() for f in folders}


def _scratch_or_tool_config(path: Path) -> bool:
    """Temporary files and tool configuration are not projects."""
    temp = [Path("/tmp"), Path("/var/folders"), Path(tempfile.gettempdir())]
    if any(path.is_relative_to(root.resolve()) for root in temp):
        return True
    home = Path.home().resolve()
    if not path.is_relative_to(home):
        return False
    parts = path.relative_to(home).parts[:-1]
    return bool(parts) and (parts[0] == "Library" or any(part.startswith(".") for part in parts))


def _ancestors(folder: Path):
    """The folder and its parents, stopping below the home directory and the filesystem root."""
    home = Path.home().resolve()
    for current in (folder, *folder.parents):
        if current == home or current == current.parent:
            return
        yield current


def _source_files(root: Path):
    """Source files under root; yields None if the scan is too large to finish."""
    seen = 0
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SCAN_SKIP and not d.startswith(".")]
        seen += len(dirs) + len(files)
        for name in files:
            if source_language(name):
                yield Path(folder, name)
        if seen > SCAN_LIMIT:
            yield None
            return


def _project_root(project: Path, target: Path) -> Path:
    for folder in _ancestors(target.parent):
        if (folder / ".git").exists():
            return folder
    return project if target.is_relative_to(project) else target.parent


def _directory(path: str) -> Path:
    folder = Path(path).expanduser()
    if not folder.is_dir():
        raise GateError(f"project folder not found: {path}")
    return folder.resolve()


def read_decision(project: Path) -> dict:
    path = project / DECISION_FILE
    try:
        decision = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        raise GateError(f"no {DECISION_FILE} in {project}") from None
    except (OSError, ValueError) as error:
        raise GateError(f"cannot read {path}: {error}") from None
    if not isinstance(decision, dict) or not isinstance(decision.get("allowed"), list):
        raise GateError(f"{path} is not a PerfShyft decision file")
    return decision


def gate(project: str, file: str) -> dict:
    """Allow or block writing one file in a project."""
    root = _directory(project)
    target = Path(file).expanduser()
    target = Path(os.path.realpath(target if target.is_absolute() else root / target))
    owner = next((f for f in _ancestors(target.parent) if (f / DECISION_FILE).is_file()), None)
    if target.name == DECISION_FILE:
        if target.is_file():
            return _verdict(False, f"{DECISION_FILE} records the decision; change it only with perfshyft save.")
        return _verdict(True, "new decision file")
    if owner:
        return {**evaluate_path(read_decision(owner), target.relative_to(owner).as_posix()), "project": str(owner)}
    if source_language(target.name) is None:
        return _verdict(True, "documentation, configuration, data or a supporting language")
    if not target.is_relative_to(root) and _scratch_or_tool_config(target):
        return _verdict(True, "scratch or tool configuration outside the project")
    project_root = _project_root(root, target)
    if project_root in _shared_folders():
        return _verdict(True, "not a project folder")
    if project_root.is_dir() and next(_source_files(project_root), False) is not False:
        return _verdict(True, "existing project without a PerfShyft decision", project=str(project_root))
    return _verdict(
        False,
        f"PerfShyft blocked {target.name}: this is a new project with no decision yet. Call perfshyft_schema and "
        f"perfshyft_decide (or `perfshyft decide`), save the result with `perfshyft save` to {project_root}, "
        "then write the code in the chosen language.",
        project=str(project_root),
    )


def _view(decision: dict) -> list[str]:
    """What a user needs to compare: inputs, choices and allowed files."""
    view = {
        "evaluation": decision.get("evaluation"),
        "choices": [{k: c.get(k) for k in ("component", "language", "runtime", "path")}
                    for c in decision.get("choices", [])],
        "allowed": decision.get("allowed"),
    }
    return json.dumps(view, indent=2, ensure_ascii=False, sort_keys=True).splitlines()


def _comparable(decision: dict) -> dict:
    return {k: v for k, v in decision.items() if k not in ("date", "warnings")}


_CHECKED = ("component", "language", "runtime", "runner_up", "clear_or_close", "path", "extensions")


def save(decision: dict, project: str, approve: bool = False, today: dt.date | None = None) -> dict:
    """Write a full decision into the project; never silently replace one."""
    root = _directory(project)
    if root in _shared_folders():
        raise GateError(f"{project} is not a project folder: keep the decision in the reply; nothing was written")
    choices = decision.get("choices") if isinstance(decision, dict) else None
    if not isinstance(decision, dict) or "evaluation" not in decision or not isinstance(choices, list) or any(
        "scores" not in c for c in choices
    ):
        raise GateError("save needs the full result: run `perfshyft decide --full`")
    if decision.get("status") == "NOT_NEEDED":
        return {"saved": False, "reason": "no code is needed, so there is nothing to save"}
    data, _ = load_data()
    if decision.get("data_version") != data["data_version"]:
        raise GateError(f"decision made with data {decision.get('data_version')}; current is "
                        f"{data['data_version']}: decide again")
    fresh = decide(decision["evaluation"], today=today)
    if fresh["status"] != "OK":
        raise GateError("a component has no language; fix that before saving")
    if [{k: c.get(k) for k in _CHECKED} for c in choices] != [{k: c.get(k) for k in _CHECKED} for c in fresh["choices"]]:
        raise GateError("the decision does not match the engine's result for its evaluation; decide again, "
                        "do not edit decisions by hand")
    path = root / DECISION_FILE
    old = read_decision(root) if path.exists() else None
    if old is None:
        kept = sorted({f.suffix.lower() for f in _source_files(root)
                       if f and not evaluate_path(fresh, f.relative_to(root).as_posix())["allowed"]})
    else:
        kept = old.get("kept_existing", [])
    if kept:
        entry = next((e for e in fresh["allowed"] if e["path"] == "."), None)
        if entry is None:
            entry = {"path": ".", "extensions": [], "components": []}
            fresh["allowed"].insert(0, entry)
        entry["extensions"] = sorted(set(entry["extensions"]) | set(kept))
        entry["components"].append("existing code")
        fresh["kept_existing"] = kept
    if old is not None:
        if _comparable(old) == _comparable(fresh):
            return {"saved": False, "unchanged": True, "file": str(path)}
        if not approve:
            return {
                "saved": False,
                "blocked": True,
                "reason": "a different decision already exists: show the user this difference and, "
                          "only after they approve, run save again with --approve",
                "difference": list(difflib.unified_diff(_view(old), _view(fresh), "saved decision",
                                                        "new decision", lineterm="", n=2)),
            }
    scratch = path.with_name(f".{DECISION_FILE}.tmp")
    scratch.write_text(json.dumps(fresh, indent=2, ensure_ascii=False) + "\n", "utf-8")
    os.replace(scratch, path)
    out = {"saved": True, "file": str(path),
           "components": [{"component": c["component"], "language": c["language"], "path": c["path"]}
                          for c in fresh["choices"]]}
    if kept:
        out["kept_existing"] = kept
    if fresh["warnings"]:
        out["warnings"] = fresh["warnings"]
    return out


def show(project: str) -> dict:
    return read_decision(_directory(project))
