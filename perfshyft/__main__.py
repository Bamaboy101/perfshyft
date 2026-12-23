"""Command line: exit 0 success or allowed, 2 blocked, 1 error."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .engine import decide, doctor, summarize
from .gate import GateError, gate, save, show
from .mcp_client import ClientError, call
from .mcp_server import compact, serve
from .schema import EVALUATION_SCHEMA, EvaluationError

OK, ERROR, BLOCKED = 0, 1, 2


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

    command("schema", "print the evaluation schema")
    sub = command("decide", "choose languages; writes nothing")
    sub.add_argument("source", nargs="?", help="evaluation JSON file, or - for stdin")
    sub.add_argument("--full", action="store_true", help="include all scores and removed languages")
    sub = command("save", "save a full decision into a project")
    sub.add_argument("source", nargs="?", help="decide --full output, or - for stdin")
    sub.add_argument("--project", required=True)
    sub.add_argument("--approve", action="store_true",
                     help="replace a different saved decision, only after the user approved the difference")
    command("show", "show the saved decision").add_argument("--project", required=True)
    sub = command("gate", "allow or block one source file")
    sub.add_argument("--project", required=True)
    sub.add_argument("--file", required=True)
    command("doctor", "this machine, installed tools and limits")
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
                 c["clear_or_close"] or "-", c["rattle"]["status"], c["reason"]] for c in items]
        out.append(_table(["Component", "Language", "Runtime", "Runner up", "Choice", "Rattle", "Why"], rows))
    for c in items:
        out.append(f"\n{c['component']}:")
        if c.get("framework"):
            out.append(f"  framework: {c['framework']}")
        out.append(f"  rattle: {c['rattle']['reason']}")
        if c["rattle"].get("advice"):
            out.append(f"  advice: {c['rattle']['advice']}")
        out.extend(f"  assumption: {a}" for a in c["assumptions"])
        out.append(f"  would change: {c['changes_if']}")
        if "scores" in c:
            criteria = ["score", "speed", "memory", "startup", "package_size", "correctness", "development_speed",
                        "ecosystem", "maintainability", "concurrency"]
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
    out.append("Hardware: " + compact(report["hardware"]))
    out.append(_table(["tool", "version"], [[k, v] for k, v in report["tools"].items()]))
    out.extend(f"note: {n}" for n in report["notes"])
    out.append(_table(["limit", "checked", "stale", "statement"],
                      [[e["id"], e["checked"], "STALE" if e["stale"] else "-", e["statement"]]
                       for e in report["limits"]]))
    return "\n".join(out)


def _render(value: dict) -> str:
    if "limits" in value and "tools" in value:
        return _doctor_text(value)
    if "status" in value and ("components" in value or "choices" in value):
        return _decision_text(value)
    if "allowed" in value and isinstance(value["allowed"], bool):
        return f"{'ALLOW' if value['allowed'] else 'BLOCK'}  {value['reason']}"
    return json.dumps(value, indent=2, ensure_ascii=False)


def _emit(value: dict, text: bool, render=_render) -> None:
    print(render(value) if text else compact(value))


def _schema_text(schema: dict, prefix: str = "") -> str:
    lines = []
    for name, spec in schema.get("properties", {}).items():
        required = "required" if name in schema.get("required", []) else "optional"
        kind = spec.get("type", "string or list")
        detail = " | ".join(spec["enum"]) if "enum" in spec else spec.get("description", "")
        if "anyOf" in spec:
            detail = f"{' | '.join(spec['anyOf'][0]['enum'])} (or a list); {spec.get('description', '')}"
        lines.append(f"{prefix}{name} ({kind}, {required}) {detail}".rstrip())
        inner = spec.get("items", spec)
        if inner.get("properties"):
            lines.append(_schema_text(inner, prefix + "  "))
    return "\n".join(lines)


def _save_text(value: dict) -> str:
    if value.get("saved"):
        rows = [[c["component"], c["language"], c["path"]] for c in value["components"]]
        return f"saved {value['file']}\n" + _table(["component", "language", "path"], rows)
    if value.get("unchanged"):
        return f"unchanged {value['file']}"
    return "\n".join([("BLOCKED: " if value.get("blocked") else "") + value["reason"], *value.get("difference", [])])


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "mcp":
        return serve()
    try:
        if args.command == "schema":
            _emit(EVALUATION_SCHEMA, args.text, _schema_text)
        elif args.command == "decide":
            result = decide(_read_json(args.source))
            _emit(result if args.full else summarize(result), args.text)
        elif args.command == "save":
            result = save(_read_json(args.source), args.project, approve=args.approve)
            _emit(result, args.text, _save_text)
            return BLOCKED if result.get("blocked") else OK
        elif args.command == "show":
            _emit(show(args.project), args.text, _decision_text)
        elif args.command == "gate":
            result = gate(args.project, args.file)
            _emit(result, args.text)
            return OK if result["allowed"] else BLOCKED
        elif args.command == "doctor":
            _emit(doctor(), args.text)
        elif args.command == "call":
            arguments = _read_json("-") if args.arguments == "-" else json.loads(args.arguments)
            if not isinstance(arguments, dict):
                raise GateError("arguments must be a JSON object")
            payload, is_error = call(args.tool, arguments)
            _emit(payload, args.text, _schema_text if args.tool == "perfshyft_schema" else _render)
            if is_error:
                return ERROR
            return BLOCKED if payload.get("allowed") is False else OK
        return OK
    except EvaluationError as error:
        _emit({"error": "invalid evaluation", "problems": error.errors}, args.text)
    except (GateError, ClientError) as error:
        _emit({"error": str(error)}, args.text)
    except (OSError, ValueError) as error:
        _emit({"error": f"{type(error).__name__}: {error}"}, args.text)
    return ERROR


if __name__ == "__main__":
    sys.exit(main())
