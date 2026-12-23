"""Deterministic decision engine and limits data.

No network and no model calls. A decision is a function of the evaluation, the
language data, the recorded results and, for this machine, which installed
tools failed their test; build notes also use which tools are installed. Only
the date stamp and stale warnings use the date.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
from functools import lru_cache
from pathlib import Path

from . import __version__
from .schema import LIMITS, PRIORITIES, clean_path, validate

DATA_DIR = Path(__file__).resolve().parent / "data"
SCORE_NOTE = "Scores are engineering judgement points (0-100), not measurements, probabilities or proof of speed."
# Languages whose own code is slower than a native library they call into.
_MANAGED = {"python", "typescript", "javascript", "java", "kotlin", "csharp", "elixir", "dart", "php", "ruby", "r"}
# Names a build machine may report, mapped to toolchain ids.
_TOOLCHAINS = {
    "node": "node", "nodejs": "node", "bun": "node", "typescript": "node", "javascript": "node",
    "python": "python", "python3": "python", "go": "go", "rust": "rust", "rustc": "rust", "cargo": "rust",
    "swift": "swift", "clang": "clang", "gcc": "clang", "c": "clang", "cpp": "clang", "c++": "clang",
    "java": "jvm", "jdk": "jvm", "kotlin": "jvm", "csharp": "dotnet", "dotnet": "dotnet", "dart": "dart",
    "flutter": "dart", "elixir": "beam", "erlang": "beam", "julia": "julia", "zig": "zig", "php": "php",
    "ruby": "ruby", "r": "r", "rscript": "r", "mojo": "mojo", "rattle": "rattle", "rettle": "rattle",
}
# How build notes name tools and systems, and where limit entries use another tool name.
_TOOL_NAMES = {
    "android-sdk": "Android SDK", "beam": "Elixir", "dotnet": ".NET SDK", "flutter": "Flutter", "jvm": "JDK",
    "node": "Node.js", "php": "PHP",
}
_TOOL_LIMITS = {"beam": "elixir", "jvm": "jdk"}
_OS_NAMES = {"macos": "macOS", "linux": "Linux", "windows": "Windows"}
_TARGET_NAMES = {"ios": "iOS", "android": "Android"}
# Kinds whose iOS build is an App Store upload.
_STORE_APPS = ("mobile_app", "game")
_WORST = {"YES": 0, "UNKNOWN": 1, "UNSUPPORTED": 2}


@lru_cache(maxsize=1)
def load_data() -> tuple[dict, dict]:
    languages = json.loads((DATA_DIR / "languages.json").read_text("utf-8"))
    limits = json.loads((DATA_DIR / "limits.json").read_text("utf-8"))
    return languages, limits


def version_tuple(text: str) -> tuple[int, ...]:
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


def limit_entry(tool: str, key: str) -> dict | None:
    _, limits = load_data()
    return next((e for e in limits["limits"] if e["tool"] == tool and key in e), None)


def _capped(tool: str, old: bool) -> str:
    """Version for a tool: the macOS 12 cap when `old`, else the current line."""
    entry = limit_entry(tool, "macos_max") if old else limit_entry(tool, "current")
    return entry["version"] if entry else "current"


def _mac_major(builder: dict) -> int | None:
    return version_tuple(builder["os_version"])[0] if builder["os"] == "macos" else None


def _xcode(builder: dict) -> tuple[int, ...] | None:
    if builder["os"] != "macos":
        return None
    if builder.get("xcode_version"):
        return version_tuple(builder["xcode_version"])
    cap = limit_entry("xcode", "macos_max")
    if _mac_major(builder) <= cap["macos_max"]:
        return version_tuple(cap["version"])
    return None


def _check_tool(tool: str, builder: dict) -> tuple[str, str]:
    """('yes'|'unknown'|'no', reason) for a tool requirement on a builder."""
    entry = limit_entry(tool, "min_macos")
    if entry and builder["os"] == "macos":
        too_old = version_tuple(builder["os_version"])[:2] < version_tuple(str(entry["min_macos"]))
        arch = entry.get("macos_arch")
        if too_old or (arch and builder.get("arch", arch) != arch):
            return entry["below"], entry["statement"].rstrip(".")
    entry = limit_entry(tool, "needs_xcode")
    if entry:
        xcode = _xcode(builder)
        if xcode is None:
            return "unknown", f"the builder's Xcode version is not stated; {entry['statement'].rstrip('.')}"
        if xcode < version_tuple(entry["needs_xcode"]):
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


def _build_status(lang: str, kind: str, target: str, builders: list[dict], broken: set) -> tuple[str, str]:
    """Best result over all builders; `broken` toolchains are unavailable on the first (local) one."""
    data, _ = load_data()
    if target == "cloud_gpu":
        return "yes", ""
    build = data["build"]
    spec = data["languages"][lang]
    cross = spec.get("cross", {}).get(target, {})
    best: tuple[str, str] | None = None
    order = {"yes": 2, "unknown": 1, "no": 0}
    for index, builder in enumerate(builders):
        status, reason = "yes", ""
        if target in build["apple_targets"] and builder["os"] != build["apple_targets_need"]:
            status, reason = "no", "Apple targets build only on macOS"
        elif builder["os"] in cross:
            status, reason = _split_status(cross[builder["os"]])
        if status != "no" and index == 0 and spec["toolchain"] in broken:
            status, reason = "no", f"the installed {spec['name']} toolchain failed its test on this machine"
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


def _verdict_of(record: dict) -> str:
    """What one recorded project says about its language; unknown is never a pass."""
    if record["changed"] or "no" in record["limits"].values():
        return "bad"
    measured = any(isinstance(v, (int, float)) for v in record["measured"].values())
    if "unknown" in record["limits"].values() or not measured:
        return "neutral"
    return "good"


def adjustments(results, kind: str, targets: list[str]) -> tuple[int, dict[str, float]]:
    """(projects counted, score change per language) from past results of this kind and target."""
    data, _ = load_data()
    minimum = data["weights"]["results_min_projects"][0]
    cap = data["weights"]["results_max_adjustment"][0]
    target = "+".join(sorted(targets))
    records = [r for r in results if r["kind"] == kind and r["target"] == target]
    projects = {r["id"] for r in records}
    if len(projects) < minimum:
        return 0, {}
    seen: dict[str, dict[str, set]] = {}
    for record in records:
        seen.setdefault(record["language"], {}).setdefault(record["id"], set()).add(_verdict_of(record))
    deltas = {}
    for lang, per_project in seen.items():
        bad = sum("bad" in v for v in per_project.values())
        good = sum("good" in v and "bad" not in v for v in per_project.values())
        if good != bad:
            deltas[lang] = cap * (good - bad) / max(minimum, len(per_project))
    return len(projects), deltas


class _Component:
    """A component with names normalised, its builders and the past results for it."""

    def __init__(self, raw: dict, project: dict, broken: set, results):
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
        self.limits = {field: raw[field] for field, _, _ in LIMITS if field in raw}
        machine = project["build_machine"]
        self.machine = machine
        self.builders = [machine, *project.get("remote_builders", [])]
        self.broken = broken
        self.priorities = self.weighted(raw["priorities"])
        self.concurrency_weight = data["weights"]["concurrency"][raw["concurrency"]][0]
        self.results_count, self.adjust = adjustments(results, self.kind, self.targets)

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


def _family(target: str) -> str:
    return "browser" if target == "browser" else "mobile" if target in ("ios", "android") else "native"


def _footprint(comp: _Component, lang: str, target: str) -> list | None:
    """[package MB, memory MB, startup ms] floor, with library and kind overrides."""
    data, _ = load_data()
    family = _family(target)
    for library in comp.libraries:
        floor = data["libraries"].get(library, {}).get("footprint", {}).get(family, {}).get(lang)
        if floor:
            return floor
    floor = data["kinds"][comp.kind].get("footprint", {}).get(family, {}).get(lang)
    return floor or data["languages"][lang].get("footprint", {}).get(family)


def _ios_builder(comp: _Component, answers: tuple = ("yes",)) -> bool:
    """Is a builder that can (or, with "unknown" accepted, might) upload to the App Store stated?"""
    return any(b["os"] == "macos" and _check_tool("app-store", b)[0] in answers for b in comp.builders)


def _cloud_builder() -> dict:
    """A current cloud build service: arm64 macOS with the newest Xcode any tool needs."""
    _, limits = load_data()
    xcode = max((e["needs_xcode"] for e in limits["limits"] if "needs_xcode" in e), key=version_tuple)
    return {"os": "macos", "os_version": f"{version_tuple(xcode)[0]}.0", "arch": "arm64", "xcode_version": xcode}


def _cloud_fact() -> str:
    xcode = limit_entry("app-store", "needs_xcode")["needs_xcode"]
    return f"a cloud build service (macOS with Xcode {xcode}+) is needed"


def _gates(comp: _Component, lang: str) -> tuple[list[str], list[str], str | None]:
    """Removal reasons, unknowns, and 'build' or 'limit' if that alone removed it."""
    data, _ = load_data()
    spec = data["languages"][lang]
    removed: list[str] = []
    unknown: list[str] = []
    causes: set[str] = set()

    def remove(reason: str, cause: str = "other") -> None:
        removed.append(reason)
        causes.add(cause)

    for target in comp.targets:
        if lang != "rattle":
            fit = _fit(comp.kind, lang, target)
            if fit is None:
                unknown.append(f"{comp.kind} support")
            elif isinstance(fit, dict):
                remove(f"not practical for {comp.kind} on {target}: {fit['no']}")
        runs = spec["targets"]
        if target in runs.get("no", {}):
            remove(f"cannot run on {target}: {runs['no'][target]}")
            continue
        if target not in runs.get("yes", []):
            unknown.append(f"running on {target}")
        version = _target_version(comp.raw, target, comp.machine)
        if version:
            for rule in data["build"]["runs_needs"]:
                if _matches(rule, lang, comp.kind, target):
                    found, why = _check_tool(rule["tool"], {"os": "macos", "os_version": version})
                    if found == "no":
                        remove(f"cannot run on {target} {version}: {why}")
                    elif found == "unknown":
                        unknown.append(f"running on {target} {version}: {why}")
        status, why = _build_status(lang, comp.kind, target, comp.builders, comp.broken)
        if (status == "no" and target == "ios" and comp.kind in _STORE_APPS and not _ios_builder(comp)
                and _build_status(lang, comp.kind, target, [_cloud_builder()], set())[0] == "yes"):
            status, why = "unknown", _cloud_fact()  # A service can be arranged: a fact to verify.
        if status == "no":
            remove(f"cannot be built for {target} on the build machine or a remote builder: {why}", "build")
        elif status == "unknown":
            unknown.append(f"building for {target}: {why}")
        if comp.limits:
            floor = _footprint(comp, lang, target)
            if floor is None:
                unknown.append(f"whether it can meet the size, memory or startup limits on {target}")
                continue
            for (field, what, unit), value in zip(LIMITS, floor):
                if field in comp.limits and value > comp.limits[field]:
                    remove(f"cannot meet {field} {comp.limits[field]:g} on {target}: a minimal {spec['name']} "
                           f"program needs about {value:g} {unit} of {what} (judgement)", "limit")
    for library in comp.libraries:
        entry = data["libraries"].get(library)
        if lang == "rattle":
            remove(f"lacks required library {library}: Rattle has no package registry")
        elif entry is None or (lang not in entry["yes"] and not entry.get("only")):
            unknown.append(f"library {library}")
        elif lang not in entry["yes"]:
            remove(f"lacks required library {library}")
    for feature in comp.features:
        entry = data["features"].get(feature, {})
        if lang in entry.get("no", {}):
            remove(f"lacks required feature {feature}: {entry['no'][lang]}")
        elif lang not in entry.get("yes", []):
            unknown.append(f"feature {feature}")
    only = causes.pop() if len(causes) == 1 else None
    return list(dict.fromkeys(removed)), list(dict.fromkeys(unknown)), only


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
    delta = comp.adjust.get(lang)
    if delta:
        parts["score"] = round(min(100.0, parts["score"] * (1 + delta)), 1)
        parts["results_percent"] = round(100 * delta, 2)
    return parts


def _rank(comp: _Component, eligible: dict, priorities: dict) -> list[tuple[str, dict]]:
    """Confirmed languages first, then by score; unknown ones can never lead."""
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
        (lambda x: x in existing, "is already used in this project"),
        (lambda x: data["languages"][x]["toolchain"] in used, "adds no new toolchain"),
        (lambda x: data["languages"][x]["toolchain"] in installed, "has its toolchain installed"),
    ):
        if test(a) != test(b):
            return (a if test(a) else b), rule
    return a, "scores higher"


def _rattle(comp: _Component) -> dict:
    """Rattle's status for a component. It never changes the other choice."""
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
    if suits:
        if not comp.experimental:
            blockers.append(spec["maturity"])
        return {"status": "READY_LATER", "reason": "; ".join(blockers)}
    if comp.experimental and blockers:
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


def daily_record(name: str) -> dict | None:
    _, limits = load_data()
    return next((e for e in limits["limits"] if e.get("daily") == name), None)


def record_status(name: str, machine: dict) -> tuple[str, str]:
    """(YES, UNSUPPORTED or UNKNOWN, why) for daily development with one record on this build machine."""
    entry = daily_record(name)
    if entry is None:
        return "UNKNOWN", f"no record covers {name}"
    label, system = entry["label"], machine["os"]
    if system != "macos":
        if system in entry["systems"]:
            return "YES", ""
        if entry.get("only"):  # the source says it runs nowhere else
            return "UNSUPPORTED", f"{label} does not run on {_OS_NAMES.get(system, system)}"
        return "UNKNOWN", f"no stated {_OS_NAMES.get(system, system)} support for {label}"
    floor = entry.get("daily_macos")
    if floor is None:
        return "UNKNOWN", f"no stated macOS support for {label}"
    if floor == "no":
        return "UNSUPPORTED", f"{label} does not run on macOS"
    if version_tuple(machine["os_version"])[:2] < version_tuple(floor):
        return "UNSUPPORTED", f"{label} needs macOS {floor}+"
    if entry.get("daily_arch", machine["arch"]) != machine["arch"]:
        return "UNSUPPORTED", f"{label} needs Apple silicon"
    return "YES", ""


def _framework_records(framework: str | None, lang: str) -> list[str]:
    """Daily development records a framework string adds beyond its language's toolchain."""
    data, _ = load_data()
    table = data["framework_daily"]
    chunks = (c.strip().lower() for part in (framework or "").split(";") for c in part.split(" + "))
    return list(dict.fromkeys(x for x in (table.get(f"{lang}:{c}") or table.get(c) for c in chunks) if x))


def _with_toolchain(toolchain: str, extra: list[str]) -> list[str]:
    """The language toolchain plus framework records, unless a framework brings its own (Flutter, Unity)."""
    if any(daily_record(n).get("own_toolchain") for n in extra):
        return extra
    return list(dict.fromkeys([toolchain, *extra]))


def _daily_names(comp: _Component, lang: str, framework: str | None) -> list[str]:
    """Records for daily development of this choice: toolchain, framework and platform tools."""
    data, _ = load_data()
    names = _framework_records(framework, lang)
    toolchain = data["languages"][lang]["toolchain"]
    if toolchain == "swift" and not set(comp.targets) <= set(data["build"]["apple_targets"]):
        toolchain = "swift-6"  # Apple's Swift for macOS 12 only serves Apple apps.
    names = _with_toolchain(toolchain, names)
    if "expo" not in names:  # Expo needs no local Xcode or Android SDK.
        names += [r for t, r in (("ios", "xcode-ios"), ("android", "android-studio")) if t in comp.targets]
    return names


def _worst(names: list[str], machine: dict) -> tuple[str, str]:
    return max((record_status(n, machine) for n in names), key=lambda s: _WORST[s[0]])


def _daily(comp: _Component, lang: str) -> tuple[str, str]:
    """Can `lang` be developed day to day on the build machine? Remote builders do not count."""
    data, _ = load_data()
    if lang not in data["languages"]:
        return "UNKNOWN", f"no data for {lang}"
    spec = data["languages"][lang]
    if spec["toolchain"] in comp.broken:
        return "UNSUPPORTED", f"the installed {spec['name']} toolchain failed its test"
    return _worst(_daily_names(comp, lang, _framework(comp, lang)), comp.machine)


def daily_table(machine: dict, broken: set = frozenset()) -> dict:
    """Daily development on this build machine for every language and framework PerfShyft knows."""
    data, _ = load_data()

    def row(toolchain: str, extra: list[str]) -> dict:
        names = _with_toolchain(toolchain, extra)
        status, why = (("UNSUPPORTED", "the installed toolchain failed its test") if toolchain in broken
                       else _worst(names, machine))
        return {"status": status, **({"why": why} if why else {}), "records": names}

    languages = {s["name"]: row(s["toolchain"], []) for s in data["languages"].values()}
    frameworks = {}
    for kind in data["kinds"].values():
        for table in [kind.get("framework", {}), *kind.get("framework_by_target", {}).values()]:
            for lang, framework in table.items():
                frameworks.setdefault(framework, row(data["languages"][lang]["toolchain"],
                                                     _framework_records(framework, lang)))
    listed = {name.lower() for name in frameworks}
    for name, entry in data["libraries"].items():
        if entry.get("framework") and name not in listed:
            lang = entry["yes"][0]
            frameworks[name] = row(data["languages"][lang]["toolchain"], _framework_records(name, lang))
    platforms = {daily_record(n)["label"]: row(n, []) for n in ("xcode-ios", "android-studio", "swift-6")}
    return {"languages": languages, "frameworks": frameworks, "platforms": platforms}


def _runtime(comp: _Component, lang: str) -> str:
    data, _ = load_data()
    spec = data["languages"].get(lang, {}).get("runtime")
    if not spec:
        return "current stable release"
    cap = limit_entry("xcode", "macos_max")["macos_max"]
    major = _mac_major(comp.machine)
    build_old = major is not None and major <= cap
    parts = []
    for target in comp.targets:
        key = target.split("_")[0] if target.startswith(("macos", "linux", "windows")) else target
        version = _target_version(comp.raw, target, comp.machine)
        old = version is not None and version_tuple(version)[0] <= cap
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
            torch = limit_entry("pytorch", "python_max")
            text = (f"CPython {torch['python_max']} with PyTorch {torch['version']} "
                    f"and NumPy {limit_entry('pytorch', 'numpy')['numpy']}")
        parts.append(text.format(**values))
    return " / ".join(dict.fromkeys(parts))


def _host(machine: dict) -> str:
    return f"{_OS_NAMES.get(machine['os'], machine['os'])} {machine['os_version']}"


def _developable(ranking: list, eligible: dict, daily: dict) -> list:
    """Confirmed languages that can be developed on the build machine; the whole ranking if none can."""
    return [x for x in ranking if not eligible[x[0]] and daily[x[0]][0] == "YES"] or ranking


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

    def __init__(self, comp: _Component):
        data, _ = load_data()
        self.comp = comp
        self.eligible: dict[str, list[str]] = {}
        self.removed: dict[str, str] = {}
        self.blocked: dict[str, list[str]] = {"build": [], "limit": []}
        for lang in data["languages"]:
            if lang == "rattle":
                continue
            removed, unknown, only = _gates(comp, lang)
            if removed:
                self.removed[lang] = "; ".join(removed)
                if only in self.blocked:
                    self.blocked[only].append(lang)
            else:
                self.eligible[lang] = unknown
        self.ranking = _rank(comp, self.eligible, comp.priorities)
        self.daily = {lang: _daily(comp, lang) for lang in [*data["languages"], *filter(None, [comp.required])]}
        self.pool = _developable(self.ranking, self.eligible, self.daily)
        self.rattle = _rattle(comp)
        self.choice: str | None = None
        self.forced: str | None = None
        self.close = False
        self.needs_check = False
        if comp.required:
            self.choice, self.forced = comp.required, "USER_REQUIRED"
        elif self.rattle["status"] == "SELECTED":
            self.choice, self.forced = "rattle", "SELECTED"
        elif self.ranking:
            if self.eligible[self.ranking[0][0]]:  # nothing confirmed passes
                self.needs_check = True
            else:
                self.close = _is_close(self.pool, self.eligible)
                if not self.close:
                    self.choice = self.pool[0][0]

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
        for lang, parts in out.items():
            parts["daily"] = self.daily[lang][0]
        return out

    def unknowns(self) -> list[str]:
        if self.choice in self.eligible:
            return self.eligible[self.choice]
        if self.choice in load_data()[0]["languages"]:
            return _gates(self.comp, self.choice)[1]
        return ["PerfShyft has no data for this language"] if self.choice else []

    def passed_over(self) -> str | None:
        """The top scorer, when it lost only because it cannot be developed on the build machine."""
        if self.forced or not self.choice or self.daily[self.choice][0] != "YES":
            return None
        top = self.ranking[0][0]
        return top if top != self.choice and self.daily[top][0] != "YES" and not self.eligible[top] else None

    def verify(self) -> list[dict]:
        ranked = [lang for lang, _ in self.ranking]
        shown = [x for x in ranked if self.daily[x][0] == "YES"] or ranked  # only options we could choose
        return [{"language": language_name(lang), "facts": self.eligible[lang]} for lang in shown[:2]]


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
    flips = []
    for index, name in enumerate(PRIORITIES):
        current = comp.raw["priorities"][name]
        for value in range(6):
            if value == current:
                continue
            variant = copy.copy(comp)
            variant.priorities = comp.weighted({**comp.raw["priorities"], name: value})
            ranking = _developable(_rank(variant, plan.eligible, variant.priorities), plan.eligible, plan.daily)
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
    for cause, change in (("build", "a remote builder"), ("limit", "looser size, memory or startup limits")):
        back = [x for x in plan.blocked[cause] if _score(comp, x, comp.priorities)["score"] > chosen
                and (plan.daily[x][0] == "YES" or plan.daily[plan.choice][0] != "YES")]
        if back:
            text += f"; {change} would bring back {_list([language_name(x) for x in back])}"
    if passed := plan.passed_over():
        text += f"; daily development support for {language_name(passed)} here would make it the choice"
    if plan.rattle["status"] == "READY_LATER":
        text += "; an experimental linux_x64 build with a working Rattle toolchain would make Rattle SELECTED"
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
        status, why = plan.daily[plan.choice]
        if status != "YES" and plan.choice in load_data()[0]["languages"]:
            state = "unsupported" if status == "UNSUPPORTED" else "not confirmed"
            problems.append(f"daily development is {state} on {_host(comp.machine)} ({why})")
        if plan.choice == "rattle":
            problems.append(load_data()[0]["rattle"]["maturity"])
        tail = f"Conflict: {'; '.join(problems)}." if problems else "No conflict found."
        return f"USER_REQUIRED {name}. {tail}"
    if plan.forced == "SELECTED":
        return "Experimental Rattle build: linux_x64, working toolchain, all gates pass."
    parts = plan.scores()[plan.choice]
    what = " ".join(w.upper() if w in ("ui", "api", "cli", "llm") else w for w in comp.kind.split("_"))
    if len(plan.eligible) == 1:
        libs = f" with {_list(comp.libraries)}" if comp.libraries else ""
        text = f"Only {name} passes the gates{libs}: {_fit_reason(comp, plan.choice)}"
    elif rule:
        other = language_name(next(lang for lang, _ in plan.pool[:2] if lang != plan.choice))
        text = f"Close with {other}; chose {name}, which {rule}: {_fit_reason(comp, plan.choice)}{_strengths(comp, parts)}"
    else:
        lead = (f"is the best choice for this {what} that can be developed here" if plan.passed_over()
                else f"scores highest for this {what}")
        text = f"{name} {lead}: {_fit_reason(comp, plan.choice)}{_strengths(comp, parts)}"
    if comp.kind == "model_training" and "macos_x64" in comp.targets:
        text += "; run real training on a cloud GPU, this Intel Mac has no CUDA GPU"
    if passed := plan.passed_over():
        status, why = plan.daily[passed]
        state = "unsupported" if status == "UNSUPPORTED" else "not confirmed"
        text = (f"{language_name(passed)} scores higher, but its daily development is {state} on "
                f"{_host(comp.machine)} ({why}). {text}")
    return text + "."


def _required_tools(comp: _Component, lang: str, names: list[str], android_here: bool) -> list[str]:
    """Tools needed on the build machine: the toolchain or Flutter, Android tools where used, Rust for Tauri."""
    data, _ = load_data()
    tools = ["flutter" if "flutter" in names else data["languages"][lang]["toolchain"]]
    if "android" in comp.targets and ("expo" not in names or android_here):
        tools += ["jvm", "android-sdk"]
    if "tauri" in comp.libraries:
        tools.append("rust")
    return list(dict.fromkeys(tools))


def _unconfirmed(tool: str, machine: dict) -> str | None:
    """What current releases of `tool` need when this macOS is not confirmed for them."""
    entry = limit_entry(_TOOL_LIMITS.get(tool, tool), "min_macos")
    if not entry or machine["os"] != "macos":
        return None
    needs = []
    if version_tuple(machine["os_version"])[:2] < version_tuple(str(entry["min_macos"])):
        needs.append(f"macOS {entry['min_macos']}+")
    if entry.get("macos_arch", machine["arch"]) != machine["arch"]:
        needs.append("Apple silicon")
    return "needs " + " on ".join(needs) if needs else None


def _last_supported(tool: str, machine: dict) -> str | None:
    """The last version of `tool` for this older macOS, if newer ones need a newer system."""
    cap = limit_entry(_TOOL_LIMITS.get(tool, tool), "macos_max")
    major = _mac_major(machine)
    return cap["version"] if cap and major is not None and major <= cap["macos_max"] else None


def _tool_notes(comp: _Component, tools: list[str], local: dict | None) -> list[str]:
    """The 'not installed' and 'not confirmed' parts of a build note, for the build machine."""
    machine = comp.machine
    listed = {t.strip().lower() for t in machine.get("toolchains", [])}
    listed |= {_TOOLCHAINS.get(t, t) for t in listed}
    found = (local or {}).get("installed", {})
    unsupported = (local or {}).get("unsupported", {})
    missing, unconfirmed = [], []
    for tool in tools:
        name = _TOOL_NAMES.get(tool, tool.title())
        installed = True if tool in listed else found.get(tool)
        # A stated toolchain list names the language tools that work there.
        if installed is None and "toolchains" in machine and tool in _TOOLCHAINS.values():
            installed = False
        cap = _last_supported(tool, machine)
        if installed and tool in unsupported:
            hint = f"; {name} {cap} is supported" if cap else ""
            unconfirmed.append(f"{unsupported[tool]} (WORKS_UNSUPPORTED{hint})")
        elif need := _unconfirmed(tool, machine):
            unconfirmed.append(f"{name} ({need})")
        if installed is False:
            missing.append(f"{name} {cap}" if cap else name)
    parts = [f"not installed: {', '.join(missing)}"] if missing else []
    if unconfirmed:
        parts.append(f"not confirmed on {_host(machine)}: {', '.join(unconfirmed)}")
    return parts


def _quick_test(comp: _Component, names: list[str], stack: str) -> str:
    """What is not confirmed on this machine, and the test to run before relying on it."""
    unknown = [daily_record(n) for n in names if record_status(n, comp.machine)[0] == "UNKNOWN"]
    tests = [e.get("quick_test", f"create a new {stack} project and run it") for e in unknown]
    here = "this Mac" if comp.machine["os"] == "macos" else "this machine"
    return (f"daily development with {_list([e['label'] for e in unknown])} not confirmed on {here}, "
            f"run a quick test first: {' and then '.join(tests)}")


def _build_note(comp: _Component, lang: str | None, framework: str | None, local: dict | None,
                daily: tuple[str, str] | None) -> str | None:
    """Only what is needed: daily development elsewhere or a test first, tools, remote builders."""
    data, _ = load_data()
    xcode = limit_entry("app-store", "needs_xcode")["needs_xcode"]
    store_app = comp.kind in _STORE_APPS and "ios" in comp.targets
    ios_needs = f"iOS needs a cloud build service (macOS with Xcode {xcode}+)"
    if lang not in data["languages"]:
        return ios_needs if store_app and not _ios_builder(comp, ("yes", "unknown")) else None
    names = _daily_names(comp, lang, framework)
    status, why = daily
    remote: dict[str, list[str]] = {}
    without: list[str] = []
    android_here = False
    for target in comp.targets:
        here = ("no" if lang == "rattle" and comp.machine["os"] != "linux"  # Rattle compiles only on Linux.
                else _build_status(lang, comp.kind, target, [comp.machine], comp.broken)[0])
        builder = next((b for b in comp.builders[1:]
                        if _build_status(lang, comp.kind, target, [b], set())[0] == "yes"), None)
        # A toolchain that does not run here cannot build here. An Expo app's cloud build covers
        # Android too, so no local Android SDK is needed then.
        if builder and (here != "yes" or status == "UNSUPPORTED" or "expo" in names and target == "android"):
            remote.setdefault(builder["os"], []).append(target)
            continue
        android_here |= target == "android" and here != "no"
        if here == "no":
            without.append(target)
    if status == "UNSUPPORTED":
        parts = [f"daily development needs another machine ({why})"]
    elif status == "UNKNOWN":
        parts = [_quick_test(comp, names, framework or data["languages"][lang]["name"])]
    else:
        parts = _tool_notes(comp, _required_tools(comp, lang, names, android_here), local)
        if "expo" in names and store_app and record_status("xcode-ios", comp.machine)[0] != "YES":
            parts.append("test iOS on an iPhone with Expo Go from the App Store and a free Expo account (no paid "
                         "Apple Developer subscription; a development build needs one), as "
                         f"{_host(comp.machine)} has no current iOS Simulator")
    for os_name, targets in remote.items():
        labels = _list([_TARGET_NAMES.get(t, t) for t in targets])
        need = f" (iOS needs Xcode {xcode}+)" if store_app and "ios" in targets else ""
        parts.append(f"build {labels} on the remote {_OS_NAMES.get(os_name, os_name)} builder{need}")
    parts += [ios_needs if store_app and t == "ios" else f"{t} needs a remote builder" for t in without]
    return "; ".join(parts) or None


def _component_path(comp: _Component, count: int) -> str:
    if "path" in comp.raw:
        return clean_path(comp.raw["path"])
    if count == 1:
        return "."
    return re.sub(r"[^a-z0-9]+", "-", comp.name.lower()).strip("-") or "."


def _framework_rules(framework: str | None, libraries: list[str]) -> list[dict]:
    """File rules of the frameworks a choice uses (native folders, required entry files)."""
    data, _ = load_data()
    names = set(libraries)
    for chunk in (framework or "").split(";"):
        names.update(part.strip() for part in chunk.split(" + "))
    return [rule for rule in data["frameworks"].values() if names.intersection(rule["match"])]


def _allowed(plans: list[_Plan], choices: list[dict], existing: list[str]) -> list[dict]:
    entries: dict[str, dict] = {}

    def add(path: str, extensions: list[str], who: str, files: list[str] = ()) -> None:
        entry = entries.setdefault(path, {"path": path, "extensions": [], "components": []})
        entry["extensions"] = sorted(set(entry["extensions"]) | set(extensions))
        if files:
            entry["files"] = sorted(set(entry.get("files", [])) | set(files))
        if who not in entry["components"]:
            entry["components"].append(who)

    for plan, choice in zip(plans, choices):
        if not plan.choice:
            continue
        base = choice["path"]
        add(base, choice["extensions"], plan.comp.name)
        for rule in _framework_rules(choice.get("framework"), plan.comp.libraries):
            add(base, [], plan.comp.name, rule.get("files", []))
            for folder, extensions in rule.get("folders", {}).items():
                path = folder if base == "." else f"{base}/{folder}"
                add(path, [*choice["extensions"], *extensions], plan.comp.name)
    for lang in existing:
        extensions = extensions_of(lang)
        add(".", extensions if extensions else ["*"], f"existing {language_name(lang)}")
    return sorted(entries.values(), key=lambda e: e["path"])


def _stale_warnings(today: dt.date) -> list[str]:
    _, limits = load_data()
    days = limits["stale_after_days"]
    stale = [e["id"] for e in limits["limits"] if (today - dt.date.fromisoformat(e["checked"])).days > days]
    return [f"Stale limit data, checked more than {days} days ago: {', '.join(stale)}."] if stale else []


def _same_machine(machine: dict, local: dict) -> bool:
    return (machine["os"] == local["os"] and machine["arch"] == local["arch"]
            and version_tuple(machine["os_version"])[:2] == version_tuple(local["os_version"])[:2])


def decide(evaluation: dict, today: dt.date | None = None, results=(), local: dict | None = None) -> dict:
    """Return the full decision for a valid evaluation.

    `results` are past outcome records. `local` describes the machine PerfShyft
    runs on ({os, arch, os_version, broken, unsupported}); it applies only when
    the evaluation's build machine is that machine.
    """
    validate(evaluation)
    data, _ = load_data()
    today = today or dt.date.today()
    project = evaluation["project"]
    here = local is not None and _same_machine(project["build_machine"], local)
    broken = set(local["broken"]) if here else set()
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
    if broken:
        result["broken_toolchains"] = sorted(broken)
        result["warnings"].append(f"Toolchain(s) {', '.join(sorted(broken))} failed their test on this machine "
                                  "and are treated as unavailable (perfshyft doctor --full).")
    if not evaluation["components"]:
        result["status"] = "NOT_NEEDED"
        result["reason"] = "No code component, so no language is needed."
        return result

    existing = [canonical_language(x) for x in project["existing_languages"]]
    existing_set = set(existing)
    installed = {
        _TOOLCHAINS.get(t.strip().lower(), t.strip().lower())
        for t in project["build_machine"].get("toolchains", [])
    } - broken
    plans = [_Plan(_Component(raw, project, broken, results)) for raw in evaluation["components"]]

    # Clear and forced choices are already set, so close calls can reuse their toolchains.
    rules: list[str | None] = [None] * len(plans)
    for index, plan in enumerate(plans):
        if plan.choice is None and plan.ranking and not plan.needs_check:
            others = _other_toolchains(plan, plans, existing_set)
            plan.choice, rules[index] = _tie_break(plan.pool, existing_set, others, installed)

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
        rattle = plan.rattle
        if plan.choice:
            framework = _framework(comp, plan.choice)
            if framework:
                choice["framework"] = framework
            if rattle["status"] == "READY_LATER" and plan.choice == data["rattle"]["port_language"]:
                rattle = {**rattle, "advice": data["rattle"]["advice"]}
            others = _other_toolchains(plan, plans, existing_set)
            runner = plan.runner_up()
            margin = "USER_REQUIRED" if plan.forced == "USER_REQUIRED" else (
                "fixed" if plan.forced else ("close" if plan.close else "clear"))
            adjusted = any(lang in plan.eligible for lang in comp.adjust)
            choice.update(
                runner_up=language_name(runner) if runner else None,
                clear_or_close=margin,
                reason=_reason(plan, rule),
                basis=f"adjusted by {comp.results_count} results" if adjusted else "rules only",
                rattle=rattle,
                assumptions=assumptions,
                changes_if=_changes_if(plan, existing_set, others, installed),
                path=_component_path(comp, len(plans)),
                extensions=extensions_of(plan.choice) or ["*"],
                unknown=plan.unknowns(),
            )
        else:
            if plan.needs_check:
                verify = plan.verify()
                status = "NEEDS_CHECK"
                cloud = f"building for ios: {_cloud_fact()}"
                if any(cloud in v["facts"] for v in verify):
                    others = list(dict.fromkeys(f for v in verify for f in v["facts"] if f != cloud))
                    reason = (f"NEEDS_CHECK: {_cloud_fact()} to build and sign the iOS app, and none is stated."
                              + (f" Also verify: {', '.join(others)}." if others else ""))
                    change = "State the cloud build service as a remote builder."
                else:
                    facts = "; or ".join(f"for {v['language']}: {', '.join(v['facts'])}" for v in verify)
                    reason = f"NEEDS_CHECK: nothing confirmed passes. Verify {facts}."
                    change = "Confirm the named fact (state the builder or version), or change that requirement."
            else:
                verify = None
                status = "NO_LANGUAGE"
                blockers = list(dict.fromkeys(plan.removed.values()))[:3]
                reason = f"No language passes the gates, for example: {' | '.join(blockers)}."
                change = "State a remote builder, or change the target, a limit or a required library."
            if result["status"] != "NO_LANGUAGE":
                result["status"] = status
            choice.update(
                runner_up=None,
                clear_or_close=None,
                reason=reason,
                basis="rules only",
                rattle=rattle,
                assumptions=assumptions,
                changes_if=change,
                path=_component_path(comp, len(plans)),
                extensions=[],
                unknown=[],
            )
            if verify:
                choice["verify"] = verify
        note = _build_note(comp, plan.choice, choice.get("framework"), local if here else None,
                           plan.daily.get(plan.choice))
        if note:
            choice["build_note"] = note
        choice["language_id"] = plan.choice
        choice["scores"] = plan.scores()
        choice["removed"] = plan.removed
        result["choices"].append(choice)
        if "pytorch" in comp.libraries and "macos_x64" in comp.targets:
            result["warnings"].append(f"{comp.name}: {limit_entry('pytorch', 'python_max')['statement']}")
    if any(plan.comp.limits for plan in plans):
        result["warnings"].append("Limits are checked against judged floors, not measurements: measure after building.")
    result["allowed"] = _allowed(plans, result["choices"], existing)
    return result


_DEFAULT_FIELDS = (
    "component", "language", "runtime", "framework", "runner_up", "clear_or_close", "reason", "basis", "rattle",
    "build_note", "verify", "assumptions", "changes_if",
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
