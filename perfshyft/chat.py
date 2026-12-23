"""Chat app versions of the skill, generated from the language, limit and schema data.

`python3 -m perfshyft.chat` writes dist/perfshyft-chat.skill (a zip holding
perfshyft/SKILL.md) and dist/perfshyft-chat.txt. Both work without the CLI or MCP.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from . import store
from .engine import load_data
from .schema import LIMITS, compact_schema

NOT_CHECKED = "Judgement, not checked by the PerfShyft engine."
_DESCRIPTION = (
    "Chooses the programming language before any code is written. Use when the user plans, designs or starts an "
    "app, website, system, tool, bot, model or new component, or says things like \"let's build\", \"start "
    "coding\", \"create an app\" or \"what should I use\". Not for bug fixes, text edits or unrelated questions."
)
_COLUMNS = ("speed", "memory", "startup", "package_size", "correctness", "development_speed", "maintainability",
            "concurrency")


def _languages(data: dict) -> list[str]:
    head = "| Language | " + " | ".join(c.replace("_size", "").replace("development_speed", "dev") for c in _COLUMNS)
    lines = [head + " | runs on | maturity | floor MB/MB/ms |", "|" + "---|" * (len(_COLUMNS) + 4)]
    for lang, spec in data["languages"].items():
        scores = " | ".join(str(spec["scores"][c][0]) for c in _COLUMNS)
        floor = spec.get("footprint", {}).get("native") or spec.get("footprint", {}).get("browser")
        floor_text = "/".join(f"{x:g}" for x in floor) if floor else "unknown"
        lines.append(f"| {spec['name']} | {scores} | {', '.join(spec['targets']['yes'])} | {spec['maturity'][0]} "
                     f"| {floor_text} |")
    return lines


def _kinds(data: dict) -> list[str]:
    names = {lang: spec["name"] for lang, spec in data["languages"].items()}
    lines = []
    for kind, spec in data["kinds"].items():
        fits = sorted(((v[0], lang) for lang, v in spec["fit"].items() if isinstance(v, list)), key=lambda x: -x[0])
        never = [names[lang] for lang, v in spec["fit"].items() if isinstance(v, dict)]
        line = f"- **{kind}** (ecosystem weight {spec['ecosystem_weight'][0]}): "
        line += ", ".join(f"{names[lang]} {score}" for score, lang in fits)
        if never:
            line += f". Not practical: {', '.join(never)}"
        for target, table in spec.get("fit_by_target", {}).items():
            line += f". On {target}: " + ", ".join(
                f"{names[lang]} {v[0] if isinstance(v, list) else 'not practical'}" for lang, v in table.items())
        lines.append(line)
    return lines


def _build_hosts(data: dict) -> list[str]:
    reasons: dict[str, list[str]] = {}
    for spec in data["languages"].values():
        for target, hosts in spec.get("cross", {}).items():
            for host, text in hosts.items():
                status, _, why = text.partition(": ")
                reasons.setdefault(f"{target} from {host}: {why} ({status})", []).append(spec["name"])
    return [f"- {', '.join(names)}: {reason}" for reason, names in reasons.items()]


def body() -> str:
    data, limits = load_data()
    rattle = data["rattle"]
    lines = [
        f"# PerfShyft, chat version (data {data['data_version']})",
        "",
        "Apply these rules whenever someone plans or starts an app, website, system, tool, bot, model or new "
        "component, before any code. There is no PerfShyft engine here: start every recommendation with "
        f"**\"{NOT_CHECKED}\"**",
        "",
        "## 1. Evaluate first",
        "",
        "Fill this in from the conversation before naming a language. `?` marks optional fields. List every "
        "inference in assumptions. Ask one short question only if the target is unknown and would change the "
        "result. If no code is needed (for example a purely visual design), answer NOT_NEEDED.",
        "",
        "```json",
        json.dumps(compact_schema(), separators=(",", ":")),
        "```",
        "",
        "## 2. Remove languages, and say why",
        "",
        "- cannot run on the target, or cannot be built on the build machine or a stated remote builder "
        "(Apple targets build only on macOS; an iOS app without a macOS builder is not removed for that: answer "
        "NEEDS_CHECK and say a cloud build service with macOS and Xcode 26+ is needed);",
        "- lacks a required library or platform feature;",
        "- its floor below exceeds " + ", ".join(f"{field} ({unit})" for field, _, unit in LIMITS) + ";",
        "- anything not stated here is UNKNOWN: never choose an UNKNOWN language while a confirmed one passes; "
        "if nothing confirmed passes, answer NEEDS_CHECK and name the fact to verify.",
        "",
        *_build_hosts(data),
        "",
        "## 3. Score and choose",
        "",
        "Score each remaining language with the weighted average of its 0-5 scores below: the component's "
        "priorities (large data adds 1 to speed and memory), the kind's ecosystem fit with its weight, "
        f"maintainability (weight {data['weights']['maintainability'][0]}) and concurrency (weight "
        + ", ".join(f"{k} {v[0]}" for k, v in data["weights"]["concurrency"].items())
        + "). Within 5 percent, prefer a language already in the project, then one adding no new toolchain. Use as "
        "few languages as practical. Keep a language the user requires (USER_REQUIRED) and state any serious "
        "conflict once. In an existing project keep its languages, evaluate only new components and never start "
        "a rewrite. Scores are engineering judgement, not measurements or probabilities.",
        "",
        "Daily development is a separate check from final building: a remote builder or cloud build service covers "
        "final building and signing only. Mark each choice YES, UNSUPPORTED or UNKNOWN for daily development on the "
        "build machine, from the \"Daily development\" limits below (anything not stated is UNKNOWN). If the highest "
        "score is not YES and another language that passes is YES, choose the best YES one and show the higher "
        "scoring one as runner up, with the reason. If none is YES, keep the best score: when it is UNSUPPORTED "
        "say that daily development needs another machine; when it is UNKNOWN say it is not confirmed on this Mac, "
        "run a quick test first, and name the test. Never fix the answer to one language.",
        "",
        "## Languages",
        "",
        *_languages(data),
        "",
        "## Ecosystem fit by kind",
        "",
        *_kinds(data),
        "",
        "## Version and platform limits",
        "",
        *[f"- {e['statement']}" + (f" Quick test: {e['quick_test']}." if "quick_test" in e else "")
          + f" (checked {e['checked']}; treat as stale after {limits['stale_after_days']} days)"
          for e in limits["limits"]],
        "",
        "## Rattle (also written Rettle, anthropics/rattle)",
        "",
        "Report it for every component. It never changes the language scoring picks.",
        "- SELECTED only if the user explicitly wants an experimental build, the target is linux_x64, a working "
        "Rattle toolchain exists and every gate passes. Never on macOS.",
        f"- READY_LATER when it suits a {', '.join(rattle['suited_kinds'])} or correctness critical part "
        f"(correctness priority {rattle['critical_correctness']}) but platform, toolchain or maturity prevents it. "
        f"If Rust won, add: \"{rattle['advice']}\" Otherwise it is information only.",
        "- Otherwise NOT_SUITABLE, with the reason. " + rattle["maturity"] + ".",
        "",
        "## Answer",
        "",
        "Show only this table (more detail if asked), then the assumptions and what would change the choice:",
        "",
        "| Component | Language | Why | Rattle status |",
        "|---|---|---|---|",
        "",
        "When coding starts, follow the choice without asking the user to pick a language, and decide again only "
        "if the target, the main operation or a required library changes.",
    ]
    return "\n".join(lines) + "\n"


def skill_text() -> str:
    return f"---\nname: perfshyft\ndescription: {_DESCRIPTION}\n---\n\n{body()}"


def paste_text() -> str:
    return f"Follow these instructions for this conversation.\n\n{body()}"


def skill_zip() -> bytes:
    out = io.BytesIO()
    info = zipfile.ZipInfo("perfshyft/SKILL.md", date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(info, skill_text())
    return out.getvalue()


def build(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    skill, text = folder / "perfshyft-chat.skill", folder / "perfshyft-chat.txt"
    skill.write_bytes(skill_zip())
    text.write_text(paste_text(), "utf-8")
    return [skill, text]


if __name__ == "__main__":
    for path in build(store.ROOT / "dist"):
        print(path.relative_to(store.ROOT))
