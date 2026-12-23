"""Minimal MCP client: start the server, handshake, call one tool, close it."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from . import __version__
from .mcp_server import PROTOCOL_VERSIONS, compact

# Run this exact copy of the package, never one found in the current directory.
BOOTSTRAP = ("import sys; sys.path[0] = sys.argv.pop(1); from perfshyft.__main__ import main; "
             "sys.exit(main(sys.argv[1:]))")
SERVER = [sys.executable, "-c", BOOTSTRAP, str(Path(__file__).resolve().parent.parent), "mcp"]


class ClientError(Exception):
    pass


def call(tool: str, arguments: dict, timeout: float = 60.0, command: list[str] | None = None) -> tuple[dict, bool]:
    """Call one tool over MCP; returns (payload, is_error)."""
    proc = subprocess.Popen(command or SERVER, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    watchdog = threading.Timer(timeout, proc.kill)
    watchdog.start()

    def send(message: dict) -> None:
        proc.stdin.write(compact(message).encode() + b"\n")
        proc.stdin.flush()

    def request(request_id: int, method: str, params: dict) -> dict:
        send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        for line in proc.stdout:
            message = json.loads(line)
            if message.get("id") == request_id:
                if "error" in message:
                    raise ClientError(message["error"]["message"])
                return message["result"]
        raise ClientError(f"server closed or timed out during {method}")

    try:
        request(1, "initialize", {
            "protocolVersion": PROTOCOL_VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": "perfshyft-cli", "version": __version__},
        })
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        result = request(2, "tools/call", {"name": tool, "arguments": arguments})
        return json.loads(result["content"][0]["text"]), result.get("isError", False)
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise ClientError(f"MCP exchange failed: {type(error).__name__}") from error
    finally:
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
        proc.stdout.close()
        watchdog.cancel()
