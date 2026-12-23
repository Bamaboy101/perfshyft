#!/usr/bin/env python3
"""Proves the Silvermint contract against a running PerfShyft MCP server.

Standalone (standard library only, no PerfShyft imports).
Usage: python3 test_client.py [server command ...]   default: perfshyft mcp
Exit 0 when every check passes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name: str):
    return json.loads((HERE / name).read_text("utf-8"))


class Server:
    def __init__(self, command: list[str]):
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
        self.watchdog = threading.Timer(60, self.proc.kill)
        self.watchdog.start()

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()

    def request(self, message: dict) -> dict:
        self.send(message)
        for line in self.proc.stdout:
            reply = json.loads(line)
            if reply.get("id") == message["id"]:
                return reply
        raise RuntimeError("server closed without answering " + message["method"])

    def close(self) -> int:
        self.proc.stdin.close()
        code = self.proc.wait(timeout=10)
        self.proc.stdout.close()
        self.watchdog.cancel()
        return code


def tool_call(server: Server, request_id: int, name: str, arguments: dict) -> tuple[dict, bool]:
    reply = server.request({"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                            "params": {"name": name, "arguments": arguments}})
    result = reply["result"]
    return json.loads(result["content"][0]["text"]), result["isError"]


def main() -> int:
    command = sys.argv[1:] or ["perfshyft", "mcp"]
    failures = []

    def check(label: str, ok: bool) -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {label}")
        if not ok:
            failures.append(label)

    server = Server(command)
    hello = server.request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "silvermint-contract", "version": "1"}}})["result"]
    check("handshake returns server info and instructions",
          hello["serverInfo"]["name"] == "perfshyft" and "before the first source file" in hello["instructions"])
    server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    tools = server.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    check("tools/list matches tools.json", tools == load("tools.json"))

    short, failed = tool_call(server, 3, "perfshyft_schema", {})
    full_schema, failed_full = tool_call(server, 10, "perfshyft_schema", {"full": True})
    check("perfshyft_schema is compact by default and full=true matches evaluation.schema.json",
          not failed and not failed_full and len(json.dumps(short, separators=(",", ":"))) < 3000
          and full_schema == load("evaluation.schema.json"))

    doctor, failed = tool_call(server, 11, "perfshyft_doctor", {})
    check("perfshyft_doctor reports the build machine and tool results",
          not failed and {"build_machine", "tools"} <= set(doctor))

    request = load("sample_request.json")
    reply = server.request(request)["result"]
    decision = json.loads(reply["content"][0]["text"])
    expected = json.loads(load("sample_response.json")["content"][0]["text"])

    def core(result: dict) -> list:
        # Past results and tool warnings differ between machines; the choice must not.
        return [(c["component"], c["language"], c["runtime"], c["runner_up"], c["rattle"]["status"])
                for c in result["components"]]

    check("sample request returns the sample decision", not reply["isError"] and core(decision) == core(expected))

    full, failed = tool_call(server, 5, "perfshyft_decide",
                             {**request["params"]["arguments"], "full": True})
    check("full=true adds scores and allowed extensions with the same choice",
          not failed and "scores" in full["choices"][0] and "allowed" in full
          and full["choices"][0]["language"] == decision["components"][0]["language"])

    wrong, failed = tool_call(server, 6, "perfshyft_check", {"decision": full, "path": "watch.py"})
    right, failed_too = tool_call(server, 7, "perfshyft_check", {"decision": full, "path": "src/main.rs"})
    check("perfshyft_check blocks a wrong language and allows the chosen one",
          not failed and not failed_too and not wrong["allowed"] and right["allowed"])

    error, failed = tool_call(server, 8, "perfshyft_decide", {"evaluation": {"project": {}}})
    check("an invalid evaluation is a tool error that names the problems",
          failed and "problems" in error)

    unknown = server.request({"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
    check("unsupported methods return JSON-RPC -32601", unknown["error"]["code"] == -32601)
    check("server exits cleanly when stdin closes", server.close() == 0)

    print(f"{len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
