"""Check that the language and limits data are complete and consistent (no network)."""

from __future__ import annotations

import datetime as dt
import re

from .engine import load_data
from .schema import KINDS, PRIORITIES, TARGETS

_SCORES = (*PRIORITIES, "maintainability", "concurrency")
_MATURITY = ("stable", "young", "preview")
_FAMILIES = ("native", "browser", "mobile")


def _scored(value) -> bool:
    """[integer 0 to 5, one line reason]."""
    return (isinstance(value, list) and len(value) == 2 and type(value[0]) is int and 0 <= value[0] <= 5
            and isinstance(value[1], str) and bool(value[1].strip()) and "\n" not in value[1])


def _sourced(source) -> bool:
    if not isinstance(source, dict) or not str(source.get("url", "")).startswith("https://"):
        return False
    try:
        dt.date.fromisoformat(source.get("checked", ""))
    except (TypeError, ValueError):
        return False
    return True


def _floor(value) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(
        type(x) in (int, float) and x > 0 for x in value)


def problems(languages: dict | None = None, limits: dict | None = None) -> list[str]:
    """Every problem found in the data; an empty list means it is usable."""
    if languages is None or limits is None:
        loaded = load_data()
        languages, limits = languages or loaded[0], limits or loaded[1]
    found: list[str] = []
    if not languages.get("data_version"):
        found.append("languages.json: data_version is missing")
    names = languages.get("languages", {})
    kinds = languages.get("kinds", {})
    ranked = [lang for lang in names if lang != "rattle"]

    for lang, spec in names.items():
        where = f"language {lang}"
        for key in ("name", "toolchain", "extensions", "scores", "targets", "runtime", "maturity", "sources"):
            if not spec.get(key):
                found.append(f"{where}: '{key}' is missing")
        for criterion in _SCORES:
            if not _scored(spec.get("scores", {}).get(criterion)):
                found.append(f"{where}: score '{criterion}' needs [0-5, one line reason]")
        maturity = spec.get("maturity")
        if maturity and not (isinstance(maturity, list) and len(maturity) == 2 and maturity[0] in _MATURITY):
            found.append(f"{where}: maturity needs [{'|'.join(_MATURITY)}, reason]")
        if not all(_sourced(s) for s in spec.get("sources", [])):
            found.append(f"{where}: every source needs an https url and a checked date")
        if any(not ext.startswith(".") or ext != ext.lower() for ext in spec.get("extensions", [])):
            found.append(f"{where}: extensions must be lowercase and start with '.'")
        targets = spec.get("targets", {})
        yes, no = targets.get("yes", []), targets.get("no", {})
        for target in [*yes, *no]:
            if target not in TARGETS:
                found.append(f"{where}: unknown target '{target}'")
        if set(yes) & set(no):
            found.append(f"{where}: a target is both yes and no")
        for target in yes:
            family = target.split("_")[0] if target.startswith(("macos", "linux", "windows")) else target
            if family not in spec.get("runtime", {}) and family != "cloud_gpu":
                found.append(f"{where}: no runtime for target {target}")
        for family, floor in spec.get("footprint", {}).items():
            if family not in _FAMILIES or not _floor(floor):
                found.append(f"{where}: footprint '{family}' needs [package MB, memory MB, startup ms] > 0")

    for kind in KINDS:
        spec = kinds.get(kind)
        if not spec:
            found.append(f"kind {kind}: missing")
            continue
        weight = spec.get("ecosystem_weight")
        if not (isinstance(weight, list) and len(weight) == 2 and type(weight[0]) is int and weight[0] > 0 and weight[1]):
            found.append(f"kind {kind}: ecosystem_weight needs [positive number, reason]")
        missing = sorted(set(ranked) - set(spec.get("fit", {})))
        if missing:
            found.append(f"kind {kind}: no fit for {', '.join(missing)}")
        tables = [spec.get("fit", {}), *spec.get("fit_by_target", {}).values()]
        for table in tables:
            for lang, entry in table.items():
                if lang not in ranked:
                    found.append(f"kind {kind}: fit for unknown language '{lang}'")
                elif isinstance(entry, dict):
                    if set(entry) != {"no"} or not entry["no"]:
                        found.append(f"kind {kind}: {lang} 'no' needs a reason")
                elif not _scored(entry):
                    found.append(f"kind {kind}: fit for {lang} needs [0-5, one line reason]")
        overrides = [spec.get("scores", {}), *spec.get("scores_by_target", {}).values()]
        for table in overrides:
            for lang, values in table.items():
                if lang not in ranked or not all(c in PRIORITIES and _scored(v) for c, v in values.items()):
                    found.append(f"kind {kind}: score override for {lang} is invalid")
        for lang in spec.get("framework", {}):
            if lang not in ranked:
                found.append(f"kind {kind}: framework for unknown language '{lang}'")
    for kind in sorted(set(kinds) - set(KINDS)):
        found.append(f"kind {kind}: not in the schema")

    for table, key in (("libraries", "yes"), ("features", "yes")):
        for name, entry in languages.get(table, {}).items():
            unknown = sorted(set(entry.get(key, [])) | set(entry.get("no", {}))) if table == "features" \
                else sorted(set(entry.get(key, [])))
            unknown = [lang for lang in unknown if lang not in names]
            if unknown:
                found.append(f"{table} {name}: unknown language(s) {', '.join(unknown)}")
    for alias, lang in languages.get("aliases", {}).get("languages", {}).items():
        if lang not in names and lang not in languages.get("supporting", {}) \
                and lang not in languages.get("other_source", {}):
            found.append(f"alias {alias}: unknown language {lang}")
    overlap = sorted(set(languages.get("other_source", {})) & set(names))
    if overlap:
        found.append(f"other_source repeats languages: {', '.join(overlap)}")

    seen: set[str] = set()
    for entry in limits.get("limits", []):
        ident = entry.get("id", "?")
        if ident in seen:
            found.append(f"limit {ident}: duplicate id")
        seen.add(ident)
        if not entry.get("tool") or not entry.get("statement"):
            found.append(f"limit {ident}: needs tool and statement")
        if not _sourced({"url": entry.get("source"), "checked": entry.get("checked")}):
            found.append(f"limit {ident}: needs an https source and a checked date")

    daily = {e["daily"]: e for e in limits.get("limits", []) if "daily" in e}
    needed = {spec.get("toolchain") for spec in names.values()} - {None}
    needed |= {"xcode-ios", "android-studio", "swift-6", *languages.get("framework_daily", {}).values()}
    for record in sorted(needed - set(daily)):
        found.append(f"daily development: no record for {record}")
    for record, entry in daily.items():
        floor = str(entry.get("daily_macos", "0"))
        if (not entry.get("label") or not isinstance(entry.get("systems"), list)
                or set(entry["systems"]) - {"linux", "windows"}
                or not (floor == "no" or re.fullmatch(r"\d+(\.\d+)?", floor))):
            found.append(f"daily development {record}: needs a label, systems (linux, windows) "
                         "and a macOS version or 'no'")
        if "daily_macos" not in entry and not entry.get("quick_test"):
            found.append(f"daily development {record}: without a macOS version it needs a quick_test")
    return found
