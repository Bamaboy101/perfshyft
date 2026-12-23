"""Saving, audit, framework files, past results, the off switch, gate timeout and uninstall."""

import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from perfshyft import __main__ as cli
from perfshyft import omp, outcomes, store
from perfshyft.engine import decide, summarize
from perfshyft.gate import DECISION_FILE, GateError, audit, gate, save, show
from perfshyft.mcp_server import call_tool

from .cases import CASES, MACOS_CI, component, evaluation
from .test_gate import CLI, HOOK, ROOT, _js_runtime

WATCHER = next(ev for cid, ev, _e, _w in CASES if cid == "helper-mac-watcher")


def mobile(library: str) -> dict:
    return evaluation(component("app", "mobile_app", ["ios", "android"], required_libraries=[library]),
                      builders=[MACOS_CI])


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "proj"
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {"PERFSHYFT_DATA_DIR": str(Path(tmp.name) / "data")})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, rel: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")
        return path

    def check(self, rel: str) -> bool:
        return gate(str(self.root), rel)["allowed"]


class Saving(Project):
    def test_a_short_result_is_rejected_and_the_evaluation_is_recalculated(self):
        with self.assertRaisesRegex(GateError, "short decision cannot be saved"):
            save(summarize(decide(WATCHER)), str(self.root))
        self.assertFalse((self.root / DECISION_FILE).exists())
        self.assertTrue(save(WATCHER, str(self.root))["saved"])
        saved = show(str(self.root))
        self.assertIn("scores", saved["choices"][0])
        self.assertIn("removed", saved["choices"][0])

    def test_the_random_project_id_survives_an_approved_change(self):
        save(WATCHER, str(self.root))
        first = show(str(self.root))["id"]
        other = evaluation(component("watcher", "cli_or_helper", "macos_x64", required_language="go"))
        self.assertTrue(save(other, str(self.root))["blocked"])
        save(other, str(self.root), approve=True)
        self.assertEqual(show(str(self.root))["id"], first)

    def test_a_component_without_a_confirmed_language_is_not_saved(self):
        ev = evaluation(component("tool", "cli_or_helper", "macos_x64", required_libraries=["frobnicator"]))
        with self.assertRaisesRegex(GateError, "NEEDS_CHECK"):
            save(ev, str(self.root))


class Audit(Project):
    def test_a_file_created_in_the_terminal_is_caught(self):
        save(WATCHER, str(self.root))
        subprocess.run("printf 'print(1)\\n' > helper.py && mkdir -p src && printf 'fn main() {}\\n' > src/main.rs",
                       shell=True, cwd=self.root, check=True)
        result = audit(str(self.root))
        self.assertEqual(result["files"], [{"path": "helper.py", "language": "Python"}])
        proc = subprocess.run([CLI, "audit", "--project", "."], capture_output=True, text=True, cwd=self.root)
        self.assertEqual(proc.returncode, 2)

    def test_dependency_and_build_folders_are_ignored(self):
        save(WATCHER, str(self.root))
        for rel in ("node_modules/a/index.js", "target/gen.py", "build/x.py", "dist/y.js", ".venv/z.py",
                    "vite.config.js", "run.sh", "notes.md"):
            self.write(rel)
        self.assertTrue(audit(str(self.root))["ok"])

    def test_react_native_platform_folders_are_allowed(self):
        save(mobile("react-native"), str(self.root))
        for rel in ("index.js", "App.tsx", "ios/App/AppDelegate.swift", "ios/App/main.m",
                    "android/app/src/main/java/com/app/MainActivity.kt", "babel.config.js"):
            self.write(rel)
            with self.subTest(rel):
                self.assertTrue(self.check(rel))
        self.assertTrue(audit(str(self.root))["ok"])
        self.write("src/native.swift")
        self.assertFalse(self.check("src/native.swift"))
        self.assertEqual([f["path"] for f in audit(str(self.root))["files"]], ["src/native.swift"])

    def test_flutter_platform_folders_are_allowed(self):
        save(mobile("flutter"), str(self.root))
        for rel in ("lib/main.dart", "ios/Runner/AppDelegate.swift", "android/app/src/main/kotlin/Main.kt",
                    "windows/runner/main.cpp", "linux/runner/main.cc", "web/index.html"):
            with self.subTest(rel):
                self.assertTrue(self.check(rel))
        self.assertFalse(self.check("lib/helper.swift"))


class PastResults(Project):
    def test_records_hold_no_private_details(self):
        ev = evaluation(component("secret-billing-name", "cli_or_helper", "macos_x64", max_memory_mb=50,
                                  main_operation="SECRET-OPERATION", assumptions=["SECRET-ASSUMPTION"]),
                        summary="SECRET-SUMMARY")
        save(ev, str(self.root))
        outcomes.record(str(self.root), measured={"package_mb": 1.5})
        text = (store.data_dir() / outcomes.FILE).read_text()
        for secret in ("secret", "SECRET", self.root.name, str(Path.home()), "Users"):
            self.assertNotIn(secret, text)
        entry = json.loads(text)[0]
        self.assertEqual(set(entry), {"id", "kind", "target", "language", "limits", "measured", "changed", "reason"})
        self.assertEqual(entry["limits"], {"package": "no_limit", "memory": "unknown", "startup": "no_limit"})
        self.assertEqual(entry["measured"]["memory_mb"], "unknown")

    def test_recording_again_counts_once_and_a_change_needs_a_reason(self):
        save(WATCHER, str(self.root))
        outcomes.record(str(self.root))
        outcomes.record(str(self.root), measured={"startup_ms": 4.0})
        self.assertEqual(outcomes.show()["projects"], 1)
        self.assertEqual(len(outcomes.show()["records"]), 1)
        with self.assertRaisesRegex(GateError, "--reason"):
            outcomes.record(str(self.root), changed_from="python")
        outcomes.record(str(self.root), changed_from="python", reason="performance")
        self.assertEqual([r["changed"] for r in outcomes.show()["records"]], [False, True])
        self.assertEqual(outcomes.show()["projects"], 1)
        self.assertEqual(outcomes.reset(), {"removed": 2})
        self.assertEqual(outcomes.show()["records"], [])

    def test_an_older_decision_gets_an_id_without_other_changes(self):
        decision = decide(WATCHER)
        (self.root / DECISION_FILE).write_text(json.dumps(decision))
        proc = subprocess.run([CLI, "outcome", "--project", ".", "--memory-mb", "2"], capture_output=True,
                              text=True, cwd=self.root)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        saved = show(str(self.root))
        self.assertEqual({k: v for k, v in saved.items() if k != "id"}, decision)
        shown = subprocess.run([CLI, "outcomes", "show"], capture_output=True, text=True)
        self.assertEqual(json.loads(shown.stdout)["records"][0]["id"], saved["id"])


class Switch(Project):
    def test_off_stops_all_blocking_at_once_and_on_restores_it(self):
        save(WATCHER, str(self.root))
        self.assertFalse(self.check("helper.py"))
        off = subprocess.run([CLI, "off"], capture_output=True, text=True)
        self.assertFalse(json.loads(off.stdout)["enabled"])
        self.assertTrue(self.check("helper.py"))
        verdict, _ = call_tool("perfshyft_check", {"decision": show(str(self.root)), "path": "helper.py"})
        self.assertTrue(verdict["allowed"])
        subprocess.run([CLI, "on"], capture_output=True, check=True)
        self.assertFalse(self.check("helper.py"))


class Timeout(Project):
    def test_a_slow_gate_allows_the_write_with_a_warning(self):
        out = io.StringIO()
        started = time.monotonic()
        with mock.patch.object(cli, "gate", lambda *_: time.sleep(5)), mock.patch.object(cli, "GATE_SECONDS", 0.2), \
                redirect_stdout(out):
            code = cli.main(["gate", "--project", str(self.root), "--file", "main.py"])
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["warning"])

    @unittest.skipUnless(_js_runtime(), "needs node 24+ or bun to run the OMP hook")
    def test_the_hook_gives_up_after_two_seconds(self):
        slow = self.root / "slow-perfshyft"
        slow.write_text("#!/bin/sh\nexec sleep 10\n")
        slow.chmod(0o755)
        started = time.monotonic()
        proc = subprocess.run(
            [*_js_runtime(), str(ROOT / "tests" / "hook_harness.mjs"), HOOK, str(self.root), "edit",
             json.dumps({"input": "@@:open a.py\n@@:open b.py\n"})],
            capture_output=True, text=True, env={**os.environ, "PERFSHYFT_BIN": str(slow)}, timeout=60,
        )
        self.assertLess(time.monotonic() - started, 4)
        out = json.loads(proc.stdout.splitlines()[-1])
        self.assertIn("no answer within 2 s", out["result"]["additionalContext"])
        self.assertNotIn("block", out["result"])


class Uninstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.agent = self.home / ".omp" / "agent"
        self.backups = self.home / "backups"
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "PI_CODING_AGENT_DIR": str(self.agent)})
        patch.start()
        self.addCleanup(patch.stop)
        (self.agent / "hooks" / "pre").mkdir(parents=True)
        (self.agent / "hooks" / "pre" / "other.js").write_text("// other\n")
        (self.agent / "mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}))

    def test_only_perfshyft_entries_are_removed(self):
        omp.install(self.backups)
        self.assertEqual(omp.installed(), {"launcher": True, "skill": True, "hook": True, "mcp": True})
        result = omp.uninstall(self.backups)
        self.assertEqual(result["kept"], [])
        self.assertEqual(len(result["removed"]), 4)
        self.assertEqual(json.loads((self.agent / "mcp.json").read_text()),
                         {"mcpServers": {"other": {"command": "x"}}, "keep": 1})
        self.assertTrue((self.agent / "hooks" / "pre" / "other.js").exists())
        self.assertFalse((self.agent / "skills" / "perfshyft").exists())
        self.assertFalse((self.home / ".local" / "bin" / "perfshyft").exists())

    def test_entries_that_are_not_ours_are_kept(self):
        launcher = self.home / ".local" / "bin" / "perfshyft"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("someone else\n")
        config = {"mcpServers": {"perfshyft": {"command": "/opt/other/perfshyft", "args": ["serve"]}}}
        (self.agent / "mcp.json").write_text(json.dumps(config))
        result = omp.uninstall(self.backups)
        self.assertEqual(result["removed"], [])
        self.assertEqual(len(result["kept"]), 2)
        self.assertTrue(launcher.exists())
        self.assertEqual(json.loads((self.agent / "mcp.json").read_text()), config)


if __name__ == "__main__":
    unittest.main()
