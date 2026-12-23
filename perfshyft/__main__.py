"""Command line: exit 0 success or allowed, 2 blocked or not allowed, 1 error."""

from __future__ import annotations

import argparse
import json
import signal
import sys

from . import __version__, omp, outcomes, store
from .engine import summarize
from .gate import GateError, audit, gate, save, show
from .machine import decide_here, doctor
from .mcp_client import ClientError, call
from .mcp_server import compact, serve
from .schema import EVALUATION_SCHEMA, EvaluationError, compact_schema
from .validate import problems

OK, ERROR, BLOCKED = 0, 1, 2
# The OMP hook waits 2 seconds; the gate answers or gives up before that.
GATE_SECONDS = 1.5


class _Deadline(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse exits 2, which would read as "blocked"
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(ERROR)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--text", action="store_true", help="readable tables instead of compact JSON")
    parser = _Parser(prog="perfshyft", description="Choose the language before code is written.")
    parser.add_argument("--version", action="version", version=f"perfshyft {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        return commands.add_parser(name, help=help_text, parents=[common])

    sub = command("schema", "the evaluation to fill in")
    sub.add_argument("--full", action="store_true", help="the JSON Schema")
    sub = command("decide", "choose languages; writes nothing")
    sub.add_argument("source", nargs="?", help="evaluation JSON file, or - for stdin")
    sub.add_argument("--full", action="store_true", help="include all scores and removed languages")
    sub = command("save", "recalculate from the evaluation and save the full decision into a project")
    sub.add_argument("source", nargs="?", help="evaluation (or decide --full output), or - for stdin")
    sub.add_argument("--project", required=True)
    sub.add_argument("--approve", action="store_true",
                     help="replace a different saved decision, only after the user approved the difference")
    command("show", "show the saved decision").add_argument("--project", required=True)
    sub = command("gate", "allow or block one source file")
    sub.add_argument("--project", required=True)
    sub.add_argument("--file", required=True)
    command("audit", "list source files the decision does not allow").add_argument("--project", required=True)
    sub = command("outcome", "record how a working project turned out")
    sub.add_argument("--project", required=True)
    sub.add_argument("--component", help="needed for measurements when there are several components")
    sub.add_argument("--package-mb", type=float, help="measured shipped size")
    sub.add_argument("--memory-mb", type=float, help="measured idle memory")
    sub.add_argument("--startup-ms", type=float, help="measured start time")
    sub.add_argument("--changed-from", help="the language first used, if it was later changed")
    sub.add_argument("--reason", default="none", choices=outcomes.REASONS)
    command("outcomes", "show or reset recorded results").add_argument("action", choices=("show", "reset"))
    command("off", "stop all blocking now")
    command("on", "block again")
    command("status", "whether blocking is on and what is installed")
    command("uninstall", "remove PerfShyft's OMP entries and launcher link")
    sub = command("doctor", "this machine, tested tools and limits")
    sub.add_argument("--full", action="store_true", help="paths, errors, hardware and limits")
    sub.add_argument("--retest", action="store_true", help="test every tool again")
    command("validate-data", "check the language and limits data")
    commands.add_parser("mcp", help="run the MCP server on stdio")
    sub = command("call", "call one MCP tool")
    sub.add_argument("tool")
    sub.add_argument("arguments", nargs="?", default="{}", help="JSON object, or - for stdin")
    return parser


def _read_json(source: str | None):
    if source in (None, "-"):
        if source is None and sys.stdin.isatty():
            raise GateError("give a JSON file or pipe it on stdin")
        text = sys.stdin.read()
    else:
        with open(source, encoding="utf-8") as handle:
            text = handle.read()
    return json.loads(text)


def _gate_in_time(project: str, file: str) -> dict:
    """The gate verdict, or an allow with a warning if it cannot answer in time."""
    if not hasattr(signal, "setitimer"):
        return gate(project, file)

    def expire(*_):
        raise _Deadline

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, GATE_SECONDS)
    try:
        return gate(project, file)
    except _Deadline:
        warning = f"PerfShyft could not check {file} within {GATE_SECONDS:g} s, so it was allowed unchecked"
        return {"allowed": True, "reason": warning, "warning": True}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(r[i])) for r in [headers, *rows]) for i in range(len(headers))]
    lines = [headers, ["-" * w for w in widths], *rows]
    return "\n".join("  ".join(str(cell).ljust(w) for cell, w in zip(line, widths)).rstrip() for line in lines)


def _decision_text(decision: dict) -> str:
    items = decision.get("choices", decision.get("components", []))
    out = [f"Status: {decision['status']}"]
    if "reason" in decision:
        out.append(decision["reason"])
    if items:
        rows = [[c["component"], c["language"] or "-", c["runtime"] or "-", c["runner_up"] or "-",
                 c["clear_or_close"] or "-", c["basis"], c["rattle"]["status"], c["reason"]] for c in items]
        out.append(_table(["Component", "Language", "Runtime", "Runner up", "Choice", "Basis", "Rattle", "Why"], rows))
    for c in items:
        out.append(f"\n{c['component']}:")
        if c.get("framework"):
            out.append(f"  framework: {c['framework']}")
        if c.get("build_note"):
            out.append(f"  build: {c['build_note']}")
        out.append(f"  rattle: {c['rattle']['reason']}")
        if c["rattle"].get("advice"):
            out.append(f"  advice: {c['rattle']['advice']}")
        out.extend(f"  assumption: {a}" for a in c["assumptions"])
        out.append(f"  would change: {c['changes_if']}")
        if "scores" in c:
            criteria = ["score", "speed", "memory", "startup", "package_size", "correctness", "development_speed",
                        "ecosystem", "maintainability", "concurrency", "daily"]
            rows = [[lang, *[parts[k] for k in criteria]] for lang, parts in c["scores"].items()]
            out.append(_table(["language", *criteria], rows))
            out.extend(f"  removed {lang}: {why}" for lang, why in c["removed"].items())
    out.extend(f"warning: {w}" for w in decision.get("warnings", []))
    if "score_note" in decision:
        out.append(decision["score_note"])
    return "\n".join(out)


def _doctor_text(report: dict) -> str:
    out = [f"PerfShyft {report['perfshyft']} (data {report['data_version']}), Python {report['python']}"]
    out.append("Build machine: " + compact(report["build_machine"]))
    out.append(_table(["tool", "version", "official", "test", "status"],
                      [[k, v.get("version", "-"), v.get("official", "-"), v.get("test", "-"), v["status"]]
                       for k, v in report["tools"].items()]))
    out.extend(f"warning: {w}" for w in report["warnings"])
    out.extend(f"note: {n}" for n in report["notes"])
    if "limits" in report:
        out.append("Hardware: " + compact(report.get("hardware", {})))
        out.append(_table(["limit", "checked", "stale", "statement"],
                          [[e["id"], e["checked"], "STALE" if e["stale"] else "-", e["statement"]]
                           for e in report["limits"]]))
    if "daily_development" in report:
        out.append(_table(["kind", "name", "daily development", "why"],
                          [[group.removesuffix("s"), name, row["status"], row.get("why", "")]
                           for group, rows in report["daily_development"].items() for name, row in rows.items()]))
    return "\n".join(out)


def _render(value: dict) -> str:
    if "tools" in value and "build_machine" in value:
        return _doctor_text(value)
    if "status" in value and ("components" in value or "choices" in value):
        return _decision_text(value)
    if "allowed" in value and isinstance(value["allowed"], bool):
        return f"{'ALLOW' if value['allowed'] else 'BLOCK'}  {value['reason']}"
    return json.dumps(value, indent=2, ensure_ascii=False)


def _emit(value: dict, text: bool, render=_render) -> None:
    print(render(value) if text else compact(value))


def _save_text(value: dict) -> str:
    if value.get("saved"):
        rows = [[c["component"], c["language"], c["path"]] for c in value["components"]]
        notes = [f"{c['component']}: {c['build_note']}" for c in value["components"] if "build_note" in c]
        return "\n".join([f"saved {value['file']}", _table(["component", "language", "path"], rows), *notes])
    if value.get("unchanged"):
        return f"unchanged {value['file']}"
    return "\n".join([("BLOCKED: " if value.get("blocked") else "") + value["reason"], *value.get("difference", [])])


def _audit_text(value: dict) -> str:
    head = f"{'OK' if value['ok'] else 'NOT ALLOWED'}: {value['not_allowed']} of {value['checked']} source files"
    return "\n".join([head, *(f"  {f['path']} ({f['language']})" for f in value["files"])])


def _status() -> dict:
    return {
        "enabled": not store.is_off(),
        "omp": omp.installed(),
        "data": str(store.data_dir()),
        "results": len(store.read_json(outcomes.FILE, [])),
    }


def _run(args) -> int:
    text = args.text
    if args.command == "schema":
        _emit(EVALUATION_SCHEMA if args.full else compact_schema(), text,
              lambda value: json.dumps(value, indent=2))
    elif args.command == "decide":
        result = decide_here(_read_json(args.source))
        _emit(result if args.full else summarize(result), text)
    elif args.command == "save":
        result = save(_read_json(args.source), args.project, approve=args.approve)
        _emit(result, text, _save_text)
        return BLOCKED if result.get("blocked") else OK
    elif args.command == "show":
        _emit(show(args.project), text, _decision_text)
    elif args.command == "gate":
        result = _gate_in_time(args.project, args.file)
        _emit(result, text)
        return OK if result["allowed"] else BLOCKED
    elif args.command == "audit":
        result = audit(args.project)
        _emit(result, text, _audit_text)
        return OK if result["ok"] else BLOCKED
    elif args.command == "outcome":
        measured = {"package_mb": args.package_mb, "memory_mb": args.memory_mb, "startup_ms": args.startup_ms}
        _emit(outcomes.record(args.project, args.component, measured, args.changed_from, args.reason), text)
    elif args.command == "outcomes":
        _emit(outcomes.show() if args.action == "show" else outcomes.reset(), text)
    elif args.command in ("off", "on"):
        store.set_off(args.command == "off")
        _emit(_status(), text)
    elif args.command == "status":
        _emit(_status(), text)
    elif args.command == "uninstall":
        _emit(omp.uninstall(), text)
    elif args.command == "doctor":
        _emit(doctor(full=args.full, retest=args.retest), text)
    elif args.command == "validate-data":
        found = problems()
        _emit({"ok": not found, "problems": found}, text)
        return OK if not found else ERROR
    elif args.command == "call":
        arguments = _read_json("-") if args.arguments == "-" else json.loads(args.arguments)
        if not isinstance(arguments, dict):
            raise GateError("arguments must be a JSON object")
        payload, is_error = call(args.tool, arguments)
        _emit(payload, text)
        if is_error:
            return ERROR
        return BLOCKED if payload.get("allowed") is False else OK
    return OK


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "mcp":
        return serve()
    try:
        return _run(args)
    except EvaluationError as error:
        _emit({"error": "invalid evaluation", "problems": error.errors}, args.text)
    except (GateError, ClientError, omp.OmpError) as error:
        _emit({"error": str(error)}, args.text)
    except (OSError, ValueError) as error:
        _emit({"error": f"{type(error).__name__}: {error}"}, args.text)
    return ERROR


if __name__ == "__main__":
    sys.exit(main())
