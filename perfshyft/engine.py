"""Deterministic decision engine, limits data and machine facts.

No network and no model calls. The same evaluation and data version give the
same choices; the only date-dependent parts are the date stamp and stale
warnings.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from . import __version__
from .schema import PRIORITIES, clean_path, validate

DATA_DIR = Path(__file__).resolve().parent / "data"
SCORE_NOTE = "Scores are engineering judgement points (0-100), not measurements, probabilities or proof of speed."
# Languages whose own code is slower than a native library they call into.
_MANAGED = {"python", "typescript", "javascript", "java", "kotlin", "csharp", "elixir", "dart"}
# Names a build machine may report, mapped to toolchain ids.
_TOOLCHAINS = {
    "node": "node", "nodejs": "node", "typescript": "node", "javascript": "node", "python": "python",
    "python3": "python", "go": "go", "rust": "rust", "rustc": "rust", "cargo": "rust", "swift": "swift",
    "clang": "clang", "gcc": "clang", "c": "clang", "cpp": "clang", "c++": "clang", "java": "jvm", "jdk": "jvm",
    "kotlin": "jvm", "csharp": "dotnet", "dotnet": "dotnet", "dart": "dart", "flutter": "dart",
    "elixir": "beam", "erlang": "beam", "julia": "julia", "zig": "zig", "rattle": "rattle", "rettle": "rattle",
}


@lru_cache(maxsize=1)
def load_data() -> tuple[dict, dict]:
    languages = json.loads((DATA_DIR / "languages.json").read_text("utf-8"))
    limits = json.loads((DATA_DIR / "limits.json").read_text("utf-8"))
    return languages, limits


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3]) or (0,)


def canonical_language(name: str) -> str:
    data, _ = load_data()
    key = name.strip().lower()
    return data["aliases"]["languages"].get(key, key)


def language_name(lang: str) -> str:
    data, _ = load_data()
    if lang in data["languages"]:
        return data["languages"][lang]["name"]
    if lang in data["supporting"]:
        return data["supporting"][lang]["name"]
    return lang.title()


def extensions_of(lang: str) -> list[str] | None:
    """Source extensions for a canonical language id, or None if unmapped."""
    data, _ = load_data()
    for table in ("languages", "supporting"):
        if lang in data[table]:
            return list(data[table][lang]["extensions"])
    return list(data["other_source"][lang]) if lang in data["other_source"] else None


def _token(name: str) -> str:
    return re.sub(r"[\s_]+", "-", name.strip().lower())


def _library(name: str) -> str:
    data, _ = load_data()
    token = _token(name)
    return data["aliases"]["libraries"].get(token, token)


def _feature(name: str) -> str:
    data, _ = load_data()
    token = _token(name)
    return data["aliases"]["features"].get(token, token.replace("-", "_"))


def _limit(tool: str, key: str) -> dict | None:
    _, limits = load_data()
    return next((e for e in limits["limits"] if e["tool"] == tool and key in e), None)


def _capped(tool: str, old: bool) -> str:
    """Version for a tool: the macOS 12 cap when `old`, else the current line."""
    entry = _limit(tool, "macos_max") if old else _limit(tool, "current")
    return entry["version"] if entry else "current"


def _mac_major(builder: dict) -> int | None:
    return _version(builder["os_version"])[0] if builder["os"] == "macos" else None


def _xcode(builder: dict) -> tuple[int, ...] | None:
    if builder["os"] != "macos":
        return None
    if builder.get("xcode_version"):
        return _version(builder["xcode_version"])
    cap = _limit("xcode", "macos_max")
    if _mac_major(builder) <= cap["macos_max"]:
        return _version(cap["version"])
    return None


def _check_tool(tool: str, builder: dict) -> tuple[str, str]:
    """('yes'|'unknown'|'no', reason) for a tool requirement on a builder."""
    entry = _limit(tool, "min_macos")
    if entry:
        major = _mac_major(builder)
        if major is not None and major < entry["min_macos"]:
            return entry["below"], entry["statement"].rstrip(".")
        return "yes", ""
    entry = _limit(tool, "needs_xcode")
    if entry:
        xcode = _xcode(builder)
        if xcode is None:
            return "unknown", f"the builder's Xcode version is not stated; {entry['statement'].rstrip('.')}"
        if xcode < _version(entry["needs_xcode"]):
            return entry["below"], entry["statement"].rstrip(".")
    return "yes", ""


def _matches(rule: dict, lang: str, kind: str, target: str) -> bool:
    return (
        lang in rule.get("languages", (lang,))
        and kind in rule.get("kinds", (kind,))
        and target in rule.get("targets", (target,))
    )


def _split_status(text: str) -> tuple[str, str]:
    status, _, reason = text.partition(": ")
    return status, reason


def _build_status(lang: str, kind: str, target: str, builders: list[dict]) -> tuple[str, str]:
    """Best result over all builders for building `lang` for `target`."""
    data, _ = load_data()
    if target == "cloud_gpu":
        return "yes", ""
    build = data["build"]
    cross = data["languages"][lang].get("cross", {}).get(target, {})
    best: tuple[str, str] | None = None
    order = {"yes": 2, "unknown": 1, "no": 0}
    for builder in builders:
        status, reason = "yes", ""
        if target in build["apple_targets"] and builder["os"] != build["apple_targets_need"]:
            status, reason = "no", "Apple targets build only on macOS"
        elif builder["os"] in cross:
            status, reason = _split_status(cross[builder["os"]])
        if status != "no":
            for rule in build["needs"]:
                if _matches(rule, lang, kind, target):
                    found, why = _check_tool(rule["tool"], builder)
                    if order[found] < order[status]:
                        status, reason = found, why
        if best is None or order[status] > order[best[0]]:
            best = (status, reason)
    return best


def _target_version(component: dict, target: str, machine: dict) -> str | None:
    if not target.startswith("macos"):
        return None
    if component.get("target_os_version"):
        return component["target_os_version"]
    return machine["os_version"] if machine["os"] == "macos" else None


class _Component:
    """A component with names normalised and its builders resolved."""

    def __init__(self, raw: dict, project: dict):
        data, _ = load_data()
        self.raw = raw
        self.name = raw["name"].strip()
        self.kind = raw["kind"]
        targets = raw["target"] if isinstance(raw["target"], list) else [raw["target"]]
        self.targets = list(dict.fromkeys(targets))
        self.libraries = list(dict.fromkeys(_library(x) for x in raw["required_libraries"]))
        needs = data["kinds"][self.kind].get("needs", [])
        self.features = list(dict.fromkeys([_feature(x) for x in raw["required_platform_features"]] + needs))
        self.required = canonical_language(raw["required_language"]) if raw.get("required_language") else None
        self.experimental = raw.get("experimental", False) or self.required == "rattle"
        machine = project["build_machine"]
        self.machine = machine
        self.builders = [machine] + machine.get("remote_builders", [])
        self.priorities = self.weighted(raw["priorities"])
        self.concurrency_weight = data["weights"]["concurrency"][raw["concurrency"]][0]

    def weighted(self, priorities: dict) -> dict:
        """Priorities as weights, with the large data adjustment applied."""
        data, _ = load_data()
        out = dict(priorities)
        if self.raw["data_scale"] == "large":
            for name, (extra, _why) in data["weights"]["large_data"].items():
                out[name] += extra
        return out

    def native_libraries(self) -> list[str]:
        data, _ = load_data()
        return [x for x in self.libraries if data["libraries"].get(x, {}).get("native")]


def _fit(kind: str, lang: str, target: str):
    data, _ = load_data()
    spec = data["kinds"][kind]
    entry = spec.get("fit_by_target", {}).get(target, {}).get(lang)
    return entry if entry is not None else spec["fit"].get(lang)


def _gates(comp: _Component, lang: str) -> tuple[list[str], list[str], bool]:
    """Removal reasons, unknowns, and whether removal is only a build problem."""
    data, _ = load_data()
    spec = data["languages"][lang]
    removed: list[str] = []
    unknown: list[str] = []
    build_only = True
    for target in comp.targets:
        if lang != "rattle":
            fit = _fit(comp.kind, lang, target)
            if fit is None:
                unknown.append(f"{comp.kind} support")
            elif isinstance(fit, dict):
                removed.append(f"not practical for {comp.kind} on {target}: {fit['no']}")
                build_only = False
        runs = spec["targets"]
        if target in runs.get("no", {}):
            removed.append(f"cannot run on {target}: {runs['no'][target]}")
            build_only = False
            continue
        if target not in runs.get("yes", []):
            unknown.append(f"running on {target}")
        version = _target_version(comp.raw, target, comp.machine)
        if version:
            for rule in data["build"]["runs_needs"]:
                if _matches(rule, lang, comp.kind, target):
                    found, why = _check_tool(rule["tool"], {"os": "macos", "os_version": version})
                    if found == "no":
                        removed.append(f"cannot run on {target} {version}: {why}")
                        build_only = False
                    elif found == "unknown":
                        unknown.append(f"running on {target} {version}: {why}")
        status, why = _build_status(lang, comp.kind, target, comp.builders)
        if status == "no":
            removed.append(f"cannot be built for {target} on the build machine or a remote builder: {why}")
        elif status == "unknown":
            unknown.append(f"building for {target}: {why}")
    for library in comp.libraries:
        entry = data["libraries"].get(library)
        if lang == "rattle":
            removed.append(f"lacks required library {library}: Rattle has no package registry")
            build_only = False
        elif entry is None or (lang not in entry["yes"] and not entry.get("only")):
            unknown.append(f"library {library}")
        elif lang not in entry["yes"]:
            removed.append(f"lacks required library {library}")
            build_only = False
    for feature in comp.features:
        entry = data["features"].get(feature, {})
        if lang in entry.get("no", {}):
            removed.append(f"lacks required feature {feature}: {entry['no'][lang]}")
            build_only = False
        elif lang not in entry.get("yes", []):
            unknown.append(f"feature {feature}")
    return list(dict.fromkeys(removed)), list(dict.fromkeys(unknown)), bool(removed) and build_only


def _score(comp: _Component, lang: str, priorities: dict) -> dict:
    data, _ = load_data()
    spec = data["languages"][lang]["scores"]
    kind = data["kinds"][comp.kind]
    native = lang in _MANAGED and any(
        lang in data["libraries"][x]["yes"] for x in comp.native_libraries()
    )
    parts = {}
    for name in PRIORITIES:
        values = []
        for target in comp.targets:
            entry = (
                kind.get("scores_by_target", {}).get(target, {}).get(lang, {}).get(name)
                or kind.get("scores", {}).get(lang, {}).get(name)
                or spec[name]
            )
            values.append(entry[0])
        parts[name] = min(values)
    if native:
        parts["speed"] = max(parts["speed"], 4)
    fits = [_fit(comp.kind, lang, target) for target in comp.targets] if lang != "rattle" else []
    parts["ecosystem"] = min((f[0] if isinstance(f, list) else 0 for f in fits), default=0)
    parts["maintainability"] = spec["maintainability"][0]
    parts["concurrency"] = spec["concurrency"][0]
    weights = dict(priorities)
    weights["ecosystem"] = kind["ecosystem_weight"][0]
    weights["maintainability"] = data["weights"]["maintainability"][0]
    weights["concurrency"] = comp.concurrency_weight
    total = sum(weights[name] * parts[name] for name in weights)
    parts["score"] = round(100 * total / (5 * sum(weights.values())), 1)
    return parts


def _rank(comp: _Component, eligible: dict, priorities: dict) -> list[tuple[str, dict]]:
    scored = [(lang, _score(comp, lang, priorities)) for lang in eligible]
    return sorted(scored, key=lambda item: (bool(eligible[item[0]]), -item[1]["score"], item[0]))


def _is_close(ranking: list, eligible: dict) -> bool:
    if len(ranking) < 2:
        return False
    (first, a), (second, b) = ranking[0], ranking[1]
    data, _ = load_data()
    same_tier = bool(eligible[first]) == bool(eligible[second])
    return same_tier and a["score"] - b["score"] <= data["weights"]["close_margin"][0] * a["score"]


def _toolchain(lang: str) -> set[str]:
    data, _ = load_data()
    spec = data["languages"].get(lang)
    if not spec:
        return {_TOOLCHAINS.get(lang, lang)}
    return {spec["toolchain"], *spec.get("provides", [])}


def _tie_break(ranking: list, existing: set, used: set, installed: set) -> tuple[str, str]:
    """Pick between the top two when they are close."""
    data, _ = load_data()
    a, b = ranking[0][0], ranking[1][0]
    for test, rule in (
        (lambda x: x in existing, "already used in this project"),
        (lambda x: data["languages"][x]["toolchain"] in used, "adds no new toolchain"),
        (lambda x: data["languages"][x]["toolchain"] in installed, "its toolchain is already installed"),
    ):
        if test(a) != test(b):
            return (a if test(a) else b), rule
    return a, "higher score"


def _rattle(comp: _Component, rust_removed: list[str]) -> dict:
    data, _ = load_data()
    spec = data["rattle"]
    why = spec["unsuited"].get(comp.kind)
    suits = False
    if why is None:
        native = comp.native_libraries()
        if native and comp.kind == "compute_engine":
            why = f"{_list(native)} already {'does' if len(native) == 1 else 'do'} the heavy work"
        else:
            strongest = max(comp.priorities["speed"], comp.priorities["correctness"])
            suits = comp.kind in spec["suited_kinds"] and strongest >= spec["suited_min_priority"]
            suits = suits or comp.priorities["correctness"] >= spec["critical_correctness"]
            if not suits:
                why = "not a compute, systems or correctness critical component"
    removed, unknown, _ = _gates(comp, "rattle")
    blockers = []
    if comp.targets != ["linux_x64"]:
        blockers.append("the target is not linux_x64")
    if not any(
        b["os"] == "linux" and b["arch"] == "x86_64" and "rattle" in map(canonical_language, b.get("toolchains", []))
        for b in comp.builders
    ):
        blockers.append("no working Rattle toolchain on a linux x86_64 builder")
    blockers += [r for r in removed if not r.startswith("cannot run")] + [f"unknown: {u}" for u in unknown]
    if comp.kind in spec["unsuited"] and comp.kind != "automation":
        blockers.append(spec["unsuited"][comp.kind])
    if comp.experimental and not blockers:
        return {"status": "SELECTED", "reason": "experimental linux_x64 build with a working toolchain; all gates pass"}
    if suits and not rust_removed:
        if not comp.experimental:
            blockers.append(spec["maturity"])
        return {"status": "READY_LATER", "reason": "; ".join(blockers), "advice": spec["advice"]}
    if suits:
        why = f"Rust, the port source, is not eligible: {rust_removed[0]}"
    elif comp.experimental and blockers:
        why = "; ".join(dict.fromkeys([why, *blockers]))
    return {"status": "NOT_SUITABLE", "reason": why}


def _framework(comp: _Component, lang: str) -> str | None:
    data, _ = load_data()
    kind = data["kinds"][comp.kind]
    named = [
        x for x in comp.libraries
        if data["libraries"].get(x, {}).get("framework") and lang in data["libraries"][x]["yes"]
    ]
    if named:
        base = " + ".join(named)
    else:
        single = comp.targets[0] if len(comp.targets) == 1 else None
        base = kind.get("framework_by_target", {}).get(single, {}).get(lang) or kind.get("framework", {}).get(lang)
    extras = []
    for feature in comp.features:
        via = data["features"].get(feature, {}).get("via", {}).get(lang)
        if via and via not in (base or ""):
            extras.append(f"{via} for {feature}")
    return "; ".join(([base] if base else []) + extras) or None


def _runtime(comp: _Component, lang: str) -> str:
    data, _ = load_data()
    spec = data["languages"].get(lang, {}).get("runtime")
    if not spec:
        return "current stable release"
    cap = _limit("xcode", "macos_max")["macos_max"]
    major = _mac_major(comp.machine)
    build_old = major is not None and major <= cap
    parts = []
    for target in comp.targets:
        key = target.split("_")[0] if target.startswith(("macos", "linux", "windows")) else target
        version = _target_version(comp.raw, target, comp.machine)
        old = version is not None and _version(version)[0] <= cap
        # Apple builds use the newest Xcode among the stated builders.
        xcode = max((_xcode(b) or () for b in comp.builders), default=())
        old_xcode = bool(xcode) and xcode < (15,)
        values = {
            "node": _capped("node", old),
            "node_build": _capped("node", build_old),
            "go": _capped("go", build_old or old),
            "swift": _capped("swift", True) if old_xcode else "6",
            "xcode": ".".join(map(str, xcode[:2])) if xcode else "26",
            "clang": "14" if old_xcode else "current",
        }
        text = spec.get(key, data["languages"][lang]["name"])
        if lang == "python" and target == "macos_x64" and "pytorch" in comp.libraries:
            torch = _limit("pytorch", "python_max")
            text = (f"CPython {torch['python_max']} with PyTorch {torch['version']} "
                    f"and NumPy {_limit('pytorch', 'numpy')['numpy']}")
        parts.append(text.format(**values))
    return " / ".join(dict.fromkeys(parts))


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _fit_reason(comp: _Component, lang: str) -> str:
    fit = _fit(comp.kind, lang, comp.targets[0])
    return fit[1] if isinstance(fit, list) else "no ecosystem data"


def _strengths(comp: _Component, parts: dict) -> str:
    strong = sorted(
        (n for n in PRIORITIES if comp.priorities[n] >= 4 and parts[n] >= 4),
        key=lambda n: -comp.priorities[n],
    )[:3]
    return f"; strong on {_list([n.replace('_', ' ') for n in strong])}" if strong else ""


class _Plan:
    """Gates, ranking and forced choices for one component."""

    def __init__(self, raw: dict, project: dict):
        data, _ = load_data()
        comp = self.comp = _Component(raw, project)
        self.eligible: dict[str, list[str]] = {}
        self.removed: dict[str, str] = {}
        self.build_blocked: list[str] = []
        for lang in data["languages"]:
            if lang == "rattle":
                continue
            removed, unknown, build_only = _gates(comp, lang)
            if removed:
                self.removed[lang] = "; ".join(removed)
                if build_only:
                    self.build_blocked.append(lang)
            else:
                self.eligible[lang] = unknown
        self.ranking = _rank(comp, self.eligible, comp.priorities)
        rust_removed = self.removed.get("rust")
        self.rattle = _rattle(comp, [rust_removed] if rust_removed else [])
        self.choice: str | None = None
        self.forced: str | None = None
        self.close = False
        if comp.required:
            self.choice, self.forced = comp.required, "USER_REQUIRED"
        elif self.rattle["status"] == "SELECTED":
            self.choice, self.forced = "rattle", "SELECTED"
        elif self.rattle["status"] == "READY_LATER":
            port = data["rattle"]["port_language"]
            self.choice = port
            if self.ranking[0][0] != port:
                self.forced = "READY_LATER"
            else:
                self.close = _is_close(self.ranking, self.eligible)
        elif self.ranking:
            self.close = _is_close(self.ranking, self.eligible)
            if not self.close:
                self.choice = self.ranking[0][0]

    def runner_up(self) -> str | None:
        return next((lang for lang, _ in self.ranking if lang != self.choice), None)

    def scores(self) -> dict:
        out = {}
        for lang, parts in self.ranking:
            out[lang] = dict(parts)
            if self.eligible[lang]:
                out[lang]["unknown"] = self.eligible[lang]
        if self.choice and self.choice not in out and self.choice in load_data()[0]["languages"]:
            out[self.choice] = _score(self.comp, self.choice, self.comp.priorities)
        return out

    def unknowns(self) -> list[str]:
        if self.choice in self.eligible:
            return self.eligible[self.choice]
        if self.choice in load_data()[0]["languages"]:
            return _gates(self.comp, self.choice)[1]
        return ["PerfShyft has no data for this language"] if self.choice else []


def _other_toolchains(plan: _Plan, plans: list[_Plan], existing: set) -> set:
    """Toolchains the project needs apart from this component."""
    used = set().union(*(_toolchain(x) for x in existing), set())
    for other in plans:
        if other is not plan and other.choice:
            used |= _toolchain(other.choice)
    return used


def _changes_if(plan: _Plan, existing: set, used: set, installed: set) -> str:
    comp = plan.comp
    top = plan.ranking[0][0] if plan.ranking else None
    if plan.forced == "USER_REQUIRED":
        other = language_name(top) if top and top != plan.choice else "none"
        return f"Only if the user drops the {language_name(plan.choice)} requirement; top scoring alternative: {other}."
    if plan.forced == "SELECTED":
        fallback = language_name(top) if top else "no language"
        return f"Without the experimental requirement PerfShyft would choose {fallback}."
    if plan.rattle["status"] == "READY_LATER":
        return "An experimental linux_x64 build with a working Rattle toolchain would make Rattle SELECTED."
    data, _ = load_data()
    rust_removed = [plan.removed["rust"]] if "rust" in plan.removed else []
    flips = []
    for index, name in enumerate(PRIORITIES):
        current = comp.raw["priorities"][name]
        for value in range(6):
            if value == current:
                continue
            variant = copy.copy(comp)
            variant.priorities = comp.weighted({**comp.raw["priorities"], name: value})
            if _rattle(variant, rust_removed)["status"] == "READY_LATER":
                pick = data["rattle"]["port_language"]
            else:
                ranking = _rank(variant, plan.eligible, variant.priorities)
                pick = (_tie_break(ranking, existing, used, installed)[0]
                        if _is_close(ranking, plan.eligible) else ranking[0][0])
            if pick != plan.choice:
                flips.append((abs(value - current), index, name, value, current, pick))
    if flips:
        _, _, name, value, current, pick = min(flips)
        text = (f"{language_name(pick)} if {name.replace('_', ' ')} priority were {value} "
                f"instead of {current}")
    else:
        text = "No single priority change flips it; a new target, main operation or required library would"
    chosen = next((parts["score"] for lang, parts in plan.ranking if lang == plan.choice), 0)
    blocked = [x for x in plan.build_blocked if _score(comp, x, comp.priorities)["score"] > chosen]
    if blocked:
        text += f"; a remote builder would bring back {_list([language_name(x) for x in blocked])}"
    return text + "."


def _reason(plan: _Plan, rule: str | None) -> str:
    comp = plan.comp
    name = language_name(plan.choice)
    if plan.forced == "USER_REQUIRED":
        problems = []
        if plan.choice in plan.removed:
            problems.append(plan.removed[plan.choice])
        elif plan.choice == "rattle":
            removed, unknown, _ = _gates(comp, "rattle")
            problems += removed + [f"UNKNOWN {u}" for u in unknown]
        elif plan.unknowns():
            problems.append("UNKNOWN " + ", ".join(plan.unknowns()))
        if plan.choice == "rattle":
            problems.append(load_data()[0]["rattle"]["maturity"])
        tail = f"Conflict: {'; '.join(problems)}." if problems else "No conflict found."
        return f"USER_REQUIRED {name}. {tail}"
    if plan.forced == "SELECTED":
        return "Experimental Rattle build: linux_x64, working toolchain, all gates pass."
    parts = plan.scores()[plan.choice]
    what = " ".join(w.upper() if w in ("ui", "api", "cli") else w for w in comp.kind.split("_"))
    if plan.rattle["status"] == "READY_LATER":
        text = f"{name} now, so this part can be ported to Rattle later{_strengths(comp, parts)}"
    elif len(plan.eligible) == 1:
        libs = f" with {_list(comp.libraries)}" if comp.libraries else ""
        text = f"Only {name} passes the gates{libs}: {_fit_reason(comp, plan.choice)}"
    elif rule:
        runner = language_name(plan.runner_up())
        text = f"Close with {runner}; {name} {rule}: {_fit_reason(comp, plan.choice)}{_strengths(comp, parts)}"
    else:
        text = f"{name} scores highest for this {what}: {_fit_reason(comp, plan.choice)}{_strengths(comp, parts)}"
    if comp.kind == "model_training" and "macos_x64" in comp.targets:
        text += "; run real training on a cloud GPU, this Intel Mac has no CUDA GPU"
    unknown = plan.unknowns()
    if unknown:
        text += f". UNKNOWN, verify before coding: {', '.join(unknown)}"
    return text + "."


def _component_path(comp: _Component, count: int) -> str:
    if "path" in comp.raw:
        return clean_path(comp.raw["path"])
    if count == 1:
        return "."
    return re.sub(r"[^a-z0-9]+", "-", comp.name.lower()).strip("-") or "."


def _allowed(plans: list[_Plan], choices: list[dict], existing: list[str]) -> list[dict]:
    data, _ = load_data()
    entries: dict[str, dict] = {}

    def add(path: str, extensions: list[str], who: str) -> None:
        entry = entries.setdefault(path, {"path": path, "extensions": [], "components": []})
        entry["extensions"] = sorted(set(entry["extensions"]) | set(extensions))
        if who not in entry["components"]:
            entry["components"].append(who)

    for plan, choice in zip(plans, choices):
        if not plan.choice:
            continue
        add(choice["path"], choice["extensions"], plan.comp.name)
        dirs = data["kinds"][plan.comp.kind].get("platform_dirs", {}).get(plan.choice, {})
        for folder, extensions in dirs.items():
            path = folder if choice["path"] == "." else f"{choice['path']}/{folder}"
            add(path, extensions, plan.comp.name)
    for lang in existing:
        extensions = extensions_of(lang)
        add(".", extensions if extensions else ["*"], f"existing {language_name(lang)}")
    return sorted(entries.values(), key=lambda e: e["path"])


def _stale_warnings(today: dt.date) -> list[str]:
    _, limits = load_data()
    days = limits["stale_after_days"]
    stale = [e["id"] for e in limits["limits"] if (today - dt.date.fromisoformat(e["checked"])).days > days]
    return [f"Stale limit data, checked more than {days} days ago: {', '.join(stale)}."] if stale else []


def decide(evaluation: dict, today: dt.date | None = None) -> dict:
    """Return the full decision for a valid evaluation."""
    validate(evaluation)
    data, _ = load_data()
    today = today or dt.date.today()
    project = evaluation["project"]
    result = {
        "perfshyft": __version__,
        "data_version": data["data_version"],
        "date": today.isoformat(),
        "status": "OK",
        "evaluation": evaluation,
        "choices": [],
        "allowed": [],
        "score_note": SCORE_NOTE,
        "warnings": _stale_warnings(today),
    }
    if not evaluation["components"]:
        result["status"] = "NOT_NEEDED"
        result["reason"] = "No code component, so no language is needed."
        return result

    existing = [canonical_language(x) for x in project["existing_languages"]]
    existing_set = set(existing)
    installed = {
        _TOOLCHAINS.get(t.strip().lower(), t.strip().lower())
        for t in project["build_machine"].get("toolchains", [])
    }
    plans = [_Plan(raw, project) for raw in evaluation["components"]]

    # Clear and forced choices are already set, so close calls can reuse their toolchains.
    rules: list[str | None] = [None] * len(plans)
    for index, plan in enumerate(plans):
        if plan.choice is None and plan.ranking:
            others = _other_toolchains(plan, plans, existing_set)
            plan.choice, rules[index] = _tie_break(plan.ranking, existing_set, others, installed)

    for plan, rule in zip(plans, rules):
        comp = plan.comp
        assumptions = list(comp.raw["assumptions"])
        for target in comp.targets:
            version = _target_version(comp.raw, target, comp.machine)
            if version and not comp.raw.get("target_os_version"):
                assumptions.append(f"PerfShyft: the target runs macOS {version}, like the build machine.")
        choice = {
            "component": comp.name,
            "language": language_name(plan.choice) if plan.choice else None,
            "runtime": _runtime(comp, plan.choice) if plan.choice else None,
        }
        framework = _framework(comp, plan.choice) if plan.choice else None
        if framework:
            choice["framework"] = framework
        runner = plan.runner_up()
        if plan.choice:
            others = _other_toolchains(plan, plans, existing_set)
            margin = "USER_REQUIRED" if plan.forced == "USER_REQUIRED" else (
                "fixed" if plan.forced else ("close" if plan.close else "clear"))
            choice.update(
                runner_up=language_name(runner) if runner else None,
                clear_or_close=margin,
                reason=_reason(plan, rule),
                rattle=plan.rattle,
                assumptions=assumptions,
                changes_if=_changes_if(plan, existing_set, others, installed),
                path=_component_path(comp, len(plans)),
                extensions=extensions_of(plan.choice) or ["*"],
                unknown=plan.unknowns(),
            )
        else:
            result["status"] = "NO_LANGUAGE"
            blockers = list(dict.fromkeys(plan.removed.values()))[:3]
            choice.update(
                runner_up=None,
                clear_or_close=None,
                reason=f"No language passes the gates, for example: {' | '.join(blockers)}.",
                rattle=plan.rattle,
                assumptions=assumptions,
                changes_if="State a remote builder, or change the target or a required library.",
                path=_component_path(comp, len(plans)),
                extensions=[],
                unknown=[],
            )
        choice["language_id"] = plan.choice
        choice["scores"] = plan.scores()
        choice["removed"] = plan.removed
        result["choices"].append(choice)
        if "pytorch" in comp.libraries and "macos_x64" in comp.targets:
            result["warnings"].append(f"{comp.name}: {_limit('pytorch', 'python_max')['statement']}")
        if comp.kind == "mobile_app" and "ios" in comp.targets:
            store = _limit("app-store", "needs_xcode")
            if not any((_xcode(b) or (0,)) >= _version(store["needs_xcode"]) for b in comp.builders):
                result["warnings"].append(f"{comp.name}: {store['statement']}")
    result["allowed"] = _allowed(plans, result["choices"], existing)
    return result


_DEFAULT_FIELDS = (
    "component", "language", "runtime", "framework", "runner_up", "clear_or_close", "reason", "rattle",
    "assumptions", "changes_if",
)


def summarize(result: dict) -> dict:
    """The default short view of a full decision: no scores or removal table."""
    out = {"status": result["status"]}
    if "reason" in result:
        out["reason"] = result["reason"]
    out["components"] = [{k: c[k] for k in _DEFAULT_FIELDS if k in c} for c in result["choices"]]
    if result["warnings"]:
        out["warnings"] = result["warnings"]
    return out


# --- machine facts -------------------------------------------------------

_TOOLS = (
    ("python3", ["--version"]), ("node", ["--version"]), ("bun", ["--version"]), ("go", ["version"]),
    ("rustc", ["--version"]), ("cargo", ["--version"]), ("swift", ["--version"]), ("clang", ["--version"]),
    ("zig", ["version"]), ("javac", ["-version"]), ("kotlinc", ["-version"]), ("dotnet", ["--version"]),
    ("dart", ["--version"]), ("flutter", None), ("elixir", ["--version"]), ("julia", ["--version"]),
    ("rattle", None), ("git", ["--version"]), ("gh", ["--version"]),
)
# Apple stubs in /usr/bin open an install dialog when the tools are missing.
_APPLE_STUBS = {"python3", "swift", "clang", "git", "javac"}


def _run(argv: list[str]) -> str | None:
    # Version probes must not fetch toolchains, check for updates or send telemetry.
    env = {**os.environ, "GOTOOLCHAIN": "local", "RUSTUP_AUTO_INSTALL": "0", "GH_NO_UPDATE_NOTIFIER": "1",
           "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=20, env=env, cwd="/",
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (proc.stdout or proc.stderr).strip() if proc.returncode == 0 else None


def _probe(entry: tuple, stubs_ok: bool) -> tuple[str, str] | None:
    name, args = entry
    path = shutil.which(name)
    if not path:
        return None
    if path.startswith("/usr/bin/") and name in _APPLE_STUBS and platform.system() == "Darwin":
        if not stubs_ok or (name == "javac" and _run(["/usr/libexec/java_home"]) is None):
            return None
    if args is None:
        return name, "installed"
    output = _run([path, *args])
    if output is None:
        return None
    found = re.search(r"\d+\.\d+(?:\.\d+)?", output)
    return name, found.group(0) if found else output.splitlines()[0][:80]


def _machine() -> dict:
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system(), platform.system())
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)
    version = platform.mac_ver()[0] if system == "macos" else platform.release()
    facts = {"os": system, "os_version": version, "arch": arch, "cpus_logical": os.cpu_count()}
    if system == "macos":
        for key, name in (("cpu", "machdep.cpu.brand_string"), ("cores_physical", "hw.physicalcpu"),
                          ("ram_gb", "hw.memsize")):
            value = _run(["/usr/sbin/sysctl", "-n", name])
            if value:
                facts[key] = value if key == "cpu" else int(value) // (1024 ** 3 if key == "ram_gb" else 1)
    return facts


def doctor(today: dt.date | None = None) -> dict:
    """This machine, its installed tools and the limits that apply."""
    today = today or dt.date.today()
    data, limits = load_data()
    facts = _machine()
    stubs_ok, developer_dir, clt = True, None, None
    if facts["os"] == "macos":
        developer_dir = _run(["/usr/bin/xcode-select", "-p"])
        stubs_ok = developer_dir is not None
        info = _run(["/usr/sbin/pkgutil", "--pkg-info=com.apple.pkg.CLTools_Executables"])
        found = re.search(r"version: (\d+\.\d+)", info or "")
        clt = found.group(1) if found else None
    with ThreadPoolExecutor(max_workers=8) as pool:
        tools = dict(filter(None, pool.map(lambda e: _probe(e, stubs_ok), _TOOLS)))
    build_machine = {k: facts[k] for k in ("os", "os_version", "arch")}
    if developer_dir and "Xcode" in developer_dir:
        found = re.search(r"Xcode (\d+\.\d+(?:\.\d+)?)", _run(["/usr/bin/xcodebuild", "-version"]) or "")
        if found:
            build_machine["xcode_version"] = found.group(1)
    names = {"python3": ["python"], "node": ["typescript", "javascript"], "go": ["go"], "rustc": ["rust"],
             "swift": ["swift"], "clang": ["c", "cpp"], "zig": ["zig"], "javac": ["java"], "kotlinc": ["kotlin"],
             "dotnet": ["csharp"], "dart": ["dart"], "flutter": ["dart"], "elixir": ["elixir"], "julia": ["julia"],
             "rattle": ["rattle"]}
    toolchains = [lang for tool in tools for lang in names.get(tool, [])]
    build_machine["toolchains"] = list(dict.fromkeys(toolchains))
    notes = []
    major = _version(facts["os_version"])[0] if facts["os"] == "macos" else None
    cap = _limit("xcode", "macos_max")["macos_max"]
    if major is not None and major <= cap:
        for tool in ("node", "go"):
            official = _version(_capped(tool, True))
            if tool in tools and _version(tools[tool])[:len(official)] > official:
                notes.append(f"{tool} {tools[tool]} is newer than the official macOS {major} line "
                             f"({_capped(tool, True)}); PerfShyft proposes the official line.")
        bun = _limit("bun", "min_macos")
        if "bun" in tools and major < bun["min_macos"]:
            notes.append(f"bun {tools['bun']}: {bun['statement']}")
    if facts["os"] == "macos" and "xcode_version" not in build_machine:
        notes.append(f"Full Xcode is not installed (Command Line Tools {clt or 'missing'}); "
                     "iOS builds need Xcode from Apple's developer downloads.")
    if facts["os"] != "linux" or facts["arch"] != "x86_64":
        notes.append("Rattle cannot run on this machine; it needs x86-64 Linux with AVX2.")
    return {
        "perfshyft": __version__,
        "data_version": data["data_version"],
        "python": platform.python_version(),
        "build_machine": build_machine,
        "hardware": {k: v for k, v in facts.items() if k not in ("os", "os_version", "arch")},
        "tools": tools,
        "notes": notes,
        "limits": [
            {**e, "stale": (today - dt.date.fromisoformat(e["checked"])).days > limits["stale_after_days"]}
            for e in limits["limits"]
        ],
    }
