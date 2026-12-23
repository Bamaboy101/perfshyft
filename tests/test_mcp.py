import json
import subprocess
import unittest
from pathlib import Path

from perfshyft.mcp_client import SERVER, call

from .cases import CASES

ROOT = Path(__file__).resolve().parent.parent
CLI = str(ROOT / "bin" / "perfshyft")
WATCHER = next(ev for cid, ev, _e, _w in CASES if cid == "helper-mac-watcher")


class Client(unittest.TestCase):
    def test_handshake_and_every_tool(self):
        template, failed = call("perfshyft_schema", {})
        self.assertFalse(failed)
        self.assertEqual(set(template), {"project", "components"})
        schema, failed = call("perfshyft_schema", {"full": True})
        self.assertFalse(failed)
        self.assertEqual(schema["required"], ["project", "components"])

        short, failed = call("perfshyft_decide", {"evaluation": WATCHER})
        self.assertFalse(failed, short)
        full, failed = call("perfshyft_decide", {"evaluation": WATCHER, "full": True})
        self.assertFalse(failed, full)
        self.assertNotIn('"scores"', json.dumps(short))
        self.assertIn("scores", full["choices"][0])
        self.assertEqual(short["components"][0]["language"], full["choices"][0]["language"])

        blocked, failed = call("perfshyft_check", {"decision": full, "path": "watch.py"})
        self.assertEqual((failed, blocked["allowed"]), (False, False))
        allowed, failed = call("perfshyft_check", {"decision": full, "path": "src/main.rs"})
        self.assertEqual((failed, allowed["allowed"]), (False, True))
        error, failed = call("perfshyft_check", {"decision": short, "path": "watch.py"})
        self.assertTrue(failed)
        self.assertIn("full", error["error"])

        report, failed = call("perfshyft_doctor", {})
        self.assertFalse(failed)
        self.assertIn("build_machine", report)

    def test_invalid_evaluation_is_a_tool_error(self):
        error, failed = call("perfshyft_decide", {"evaluation": {"project": {}}})
        self.assertTrue(failed)
        self.assertIn("evaluation: missing field 'components'", error["problems"])

    def test_cli_call(self):
        ok = subprocess.run([CLI, "call", "perfshyft_decide", json.dumps({"evaluation": WATCHER})],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertEqual(json.loads(ok.stdout)["components"][0]["language"], "Rust")
        bad = subprocess.run([CLI, "call", "perfshyft_nope", "{}"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)


class Protocol(unittest.TestCase):
    def exchange(self, *lines: str) -> list[dict]:
        proc = subprocess.run(SERVER, input="".join(line + "\n" for line in lines), capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.splitlines()
        for line in out:
            self.assertEqual(line, json.dumps(json.loads(line), separators=(",", ":"), ensure_ascii=False))
        return [json.loads(line) for line in out]

    def test_messages(self):
        replies = self.exchange(
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}',
            '{"jsonrpc":"2.0","method":"notifications/initialized"}',
            '{"jsonrpc":"2.0","id":2,"method":"server/discover"}',
            '{"jsonrpc":"2.0","id":3,"method":"tools/list"}',
            '{"jsonrpc":"2.0","id":4,"method":"ping"}',
            "not json",
            '{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"perfshyft_nope"}}',
        )
        self.assertEqual([r.get("id") for r in replies], [1, 2, 3, 4, None, 5])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("before the first source file", replies[0]["result"]["instructions"])
        self.assertEqual(replies[1]["error"]["code"], -32601)
        tools = replies[2]["result"]["tools"]
        self.assertEqual([t["name"] for t in tools],
                         ["perfshyft_schema", "perfshyft_decide", "perfshyft_check", "perfshyft_doctor"])
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        self.assertEqual(replies[4]["error"]["code"], -32700)
        self.assertEqual(replies[5]["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
