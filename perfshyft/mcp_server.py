"""MCP server over stdio: newline delimited JSON-RPC 2.0.

Every tool is read only and stateless: nothing reads project files, keeps a
brief or logs content. Only protocol messages are written to stdout.
"""

from __future__ import annotations

import json
import sys

from . import __version__
from .engine import decide, doctor, summarize
from .gate import GateError, evaluate_path
from .schema import EVALUATION_SCHEMA, EvaluationError

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "PerfShyft chooses the programming language before code is written. Call perfshyft_schema and "
    "perfshyft_decide before the first source file is written in a new project or component. These tools "
    "never write files; when coding starts, save the full result with `perfshyft save` and follow it."
)
_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}


def _tool(name: str, description: str, schema: dict) -> dict:
    return {"name": name, "description": description, "inputSchema": schema, "annotations": _READ_ONLY}


TOOLS = [
    _tool("perfshyft_schema", "The typed evaluation to fill in before choosing a language.", _NO_ARGS),
    _tool(
        "perfshyft_decide",
        "Choose a language per component from an evaluation. Short result by default; full=true adds all "
        "scores, removed languages and allowed file extensions (needed to save or check).",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["evaluation"],
            "properties": {
                "evaluation": {"type": "object", "description": "matches the perfshyft_schema result"},
                "full": {"type": "boolean", "default": False},
            },
        },
    ),
    _tool(
        "perfshyft_check",
        "Whether a proposed source file path is allowed by a full decision.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["decision", "path"],
            "properties": {
                "decision": {"type": "object", "description": "full decision or saved perfshyft.decision.json"},
                "path": {"type": "string", "description": "path relative to the project root"},
            },
        },
    ),
    _tool("perfshyft_doctor", "This machine, installed tools and version limits.", _NO_ARGS),
]


def compact(value) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def call_tool(name: str, arguments: dict) -> tuple[dict, bool]:
    """Run one tool; returns (payload, is_error)."""
    spec = next(t for t in TOOLS if t["name"] == name)["inputSchema"]
    unknown = sorted(set(arguments) - set(spec["properties"]))
    missing = [k for k in spec.get("required", []) if k not in arguments]
    if unknown or missing:
        return {"error": f"bad arguments: missing {missing}, unknown {unknown}"}, True
    try:
        if name == "perfshyft_schema":
            return EVALUATION_SCHEMA, False
        if name == "perfshyft_doctor":
            return doctor(), False
        if name == "perfshyft_check":
            if not isinstance(arguments["path"], str):
                return {"error": "path must be a string"}, True
            return evaluate_path(arguments["decision"], arguments["path"]), False
        full = arguments.get("full", False)
        if not isinstance(full, bool):
            return {"error": "full must be true or false"}, True
        result = decide(arguments["evaluation"])
        return (result if full else summarize(result)), False
    except EvaluationError as error:
        return {"error": "invalid evaluation", "problems": error.errors}, True
    except GateError as error:
        return {"error": str(error)}, True
    except Exception as error:  # never crash the server or echo its input
        return {"error": f"internal error: {type(error).__name__}"}, True


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle(message) -> dict | None:
    """Answer one JSON-RPC message, or None for notifications and responses."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "invalid request")
    method = message.get("method")
    if method is None or "id" not in message:
        return None
    request_id = message["id"]
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(request_id, -32602, "params must be an object")
    if method == "initialize":
        requested = params.get("protocolVersion")
        result = {
            "protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "perfshyft", "version": __version__},
            "instructions": INSTRUCTIONS,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in [t["name"] for t in TOOLS] or not isinstance(arguments, dict):
            return _error(request_id, -32602, "unknown tool or invalid arguments")
        payload, is_error = call_tool(name, arguments)
        result = {"content": [{"type": "text", "text": compact(payload)}], "isError": is_error}
    else:
        return _error(request_id, -32601, f"method not found: {method}")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve() -> int:
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # a stray print must never corrupt the protocol
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            response = handle(json.loads(line))
        except ValueError:
            response = _error(None, -32700, "parse error")
        if response is not None:
            out.write(compact(response).encode() + b"\n")
            out.flush()
    return 0
