import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from perfshyft.engine import decide
from perfshyft.gate import DECISION_FILE, GateError, gate, save, show

from .cases import CASES, LINUX, component, evaluation

ROOT = Path(__file__).resolve().parent.parent
CLI = str(ROOT / "bin" / "perfshyft")
HOOK = str(ROOT / "integrations" / "omp" / "perfshyft-gate.ts")
BY_ID = {cid: ev for cid, ev, _expected, _why in CASES}
WATCHER = BY_ID["helper-mac-watcher"]


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "proj"
        self.root.mkdir()

    def write(self, rel: str, text: str = "x\n") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def check(self, rel: str) -> dict:
        return gate(str(self.root), rel)

    def save(self, ev, **kwargs) -> dict:
        return save(decide(ev), str(self.root), **kwargs)


class WithoutDecision(Project):
    def test_new_project_blocks_only_source_files(self):
        blocked = self.check("src/main.rs")
        self.assertFalse(blocked["allowed"])
        self.assertIn("perfshyft_decide", blocked["reason"])
        for rel in ("README.md", "config.toml", "data.json", "setup.sh", "schema.sql", "index.html", "style.css",
                    "vite.config.ts", DECISION_FILE):
            with self.subTest(rel):
                self.assertTrue(self.check(rel)["allowed"])

    def test_new_git_project_inside_nothing_else_is_blocked(self):
        (self.root / ".git").mkdir()
        self.assertFalse(self.check("app.py")["allowed"])

    def test_existing_project_is_left_alone(self):
        self.write("old/app.py")
        self.assertTrue(self.check("new_service/main.go")["allowed"])

    def test_dependencies_do_not_make_a_project_existing(self):
        self.write("node_modules/lib/index.js")
        self.assertFalse(self.check("main.go")["allowed"])

    def test_shared_folders_are_not_projects(self):
        with tempfile.NamedTemporaryFile(suffix=".py", dir=tempfile.gettempdir()) as scratch:
            self.assertTrue(gate(str(self.root), scratch.name)["allowed"])

    def test_scratch_and_tool_config_outside_the_project_are_allowed(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertTrue(gate(str(self.root), f"{other}/scratch/probe.py")["allowed"])
        for rel in (".config/nvim/lua/plugins/x.lua", ".omp/agent/skills/demo/run.py"):
            with self.subTest(rel):
                self.assertTrue(gate(str(self.root), str(Path.home() / rel))["allowed"])
        fresh = Path.home() / "perfshyft-test-absent-project" / "main.py"
        self.assertFalse(gate(str(self.root), str(fresh))["allowed"])


class WithDecision(Project):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.save(WATCHER)["saved"])

    def test_wrong_language_is_blocked_with_a_reason(self):
        verdict = self.check("src/watch.py")
        self.assertFalse(verdict["allowed"])
        self.assertIn("Python (.py) is not allowed", verdict["reason"])
        self.assertIn("Rust", verdict["reason"])
        self.assertFalse(self.check("tests/test_watch.py")["allowed"])
        self.assertFalse(self.check(str(self.root / "other.ts"))["allowed"])

    def test_allowed_and_supporting_files(self):
        for rel in ("src/main.rs", "tests/watch.rs", "build.rs", "README.md", "Cargo.toml", "events.json",
                    "scripts/install.sh", "migrations/1.sql", "report.html", "report.css", "node_modules/x/a.js"):
            with self.subTest(rel):
                self.assertTrue(self.check(rel)["allowed"])

    def test_nested_directory_uses_the_project_decision(self):
        self.write("src/main.rs")
        self.assertFalse(gate(str(self.root / "src"), "helper.go")["allowed"])

    def test_direct_edit_of_the_decision_file_is_blocked(self):
        self.assertFalse(self.check(DECISION_FILE)["allowed"])

    def test_show_returns_the_full_saved_result(self):
        saved = show(str(self.root))
        self.assertEqual(saved["choices"][0]["language"], "Rust")
        self.assertGreater(len(saved["choices"][0]["scores"]), 1)
        self.assertIn("\n  ", (self.root / DECISION_FILE).read_text())


class ComponentsAndExistingCode(Project):
    def test_each_component_path_has_its_own_language(self):
        ev = evaluation(
            component("web", "browser_ui", "browser"),
            component("engine", "compute_engine", "linux_x64", path="core"),
            builders=[LINUX],
        )
        self.save(ev)
        self.assertTrue(self.check("web/app.ts")["allowed"])
        self.assertFalse(self.check("web/app.rs")["allowed"])
        self.assertTrue(self.check("core/lib.rs")["allowed"])
        self.assertFalse(self.check("core/glue.ts")["allowed"])
        self.assertTrue(self.check("tools/gen.ts")["allowed"])
        self.assertFalse(self.check("tools/gen.py")["allowed"])

    def test_existing_languages_stay_editable(self):
        self.write("legacy/app.py")
        ev = evaluation(component("ui", "browser_ui", "browser", path="ui"), existing=["python"])
        self.save(ev)
        self.assertTrue(self.check("legacy/app.py")["allowed"])
        self.assertFalse(self.check("ui/app.py")["allowed"])

    def test_existing_code_missing_from_the_evaluation_is_kept(self):
        self.write("job.py")
        result = self.save(WATCHER)
        self.assertEqual(result["kept_existing"], [".py"])
        self.assertTrue(self.check("job.py")["allowed"])


class Saving(Project):
    def test_an_existing_decision_is_not_overwritten_without_approval(self):
        self.save(WATCHER)
        before = (self.root / DECISION_FILE).read_text()
        other = evaluation(component("watcher", "cli_or_helper", "macos_x64", required_language="go"))
        refused = self.save(other)
        self.assertTrue(refused["blocked"])
        self.assertTrue(any(line.startswith("-") and "Rust" in line for line in refused["difference"]))
        self.assertTrue(any(line.startswith("+") and '"Go"' in line for line in refused["difference"]))
        self.assertEqual((self.root / DECISION_FILE).read_text(), before)
        self.assertTrue(self.save(other, approve=True)["saved"])
        self.assertEqual(show(str(self.root))["choices"][0]["language"], "Go")
        self.assertTrue(self.save(other)["unchanged"])

    def test_edited_or_short_decisions_are_rejected(self):
        decision = decide(WATCHER)
        decision["choices"][0]["extensions"] = [".py"]
        with self.assertRaises(GateError):
            save(decision, str(self.root))
        with self.assertRaises(GateError):
            save({"status": "OK", "components": []}, str(self.root))
        self.assertFalse((self.root / DECISION_FILE).exists())

    def test_nothing_is_written_outside_a_project(self):
        with self.assertRaises(GateError):
            save(decide(WATCHER), str(Path.home()))


class CommandLine(Project):
    def run_cli(self, *args, stdin=None):
        return subprocess.run([CLI, *args], input=stdin, capture_output=True, text=True, cwd=self.root)

    def test_gate_exit_codes(self):
        self.assertEqual(self.run_cli("gate", "--project", ".", "--file", "README.md").returncode, 0)
        self.assertEqual(self.run_cli("gate", "--project", ".", "--file", "main.rs").returncode, 2)
        self.write(DECISION_FILE, "{not json")
        broken = self.run_cli("gate", "--project", ".", "--file", "main.rs")
        self.assertEqual(broken.returncode, 1)
        self.assertIn("error", json.loads(broken.stdout))
        self.assertEqual(self.run_cli("gate", "--file", "main.rs").returncode, 1)

    def test_decide_save_show_through_the_cli(self):
        evaluation_json = json.dumps(WATCHER)
        short = self.run_cli("decide", "-", stdin=evaluation_json)
        full = self.run_cli("decide", "--full", stdin=evaluation_json)
        self.assertEqual(short.returncode, 0, short.stdout)
        for proc in (short, full):
            out = proc.stdout.rstrip("\n")
            self.assertEqual(out, json.dumps(json.loads(out), separators=(",", ":"), ensure_ascii=False))
        self.assertNotIn('"scores"', short.stdout)
        self.assertIn('"scores"', full.stdout)
        self.assertEqual(json.loads(short.stdout)["components"][0]["language"],
                         json.loads(full.stdout)["choices"][0]["language"])
        self.assertFalse((self.root / DECISION_FILE).exists())
        saved = self.run_cli("save", "-", "--project", ".", stdin=full.stdout)
        self.assertEqual(saved.returncode, 0, saved.stdout)
        shown = self.run_cli("show", "--project", ".", "--text")
        self.assertIn("Rust", shown.stdout)

    def test_invalid_evaluation_is_an_error(self):
        proc = self.run_cli("decide", stdin='{"project": {}}')
        self.assertEqual(proc.returncode, 1)
        self.assertIn("missing field 'components'", proc.stdout)


def _js_runtime() -> list[str] | None:
    node = shutil.which("node")
    if node:
        version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.lstrip("v")
        if int(version.split(".")[0] or 0) >= 24:
            return [node]
    bun = shutil.which("bun")
    return [bun] if bun else None


@unittest.skipUnless(_js_runtime(), "needs node 24+ or bun to run the OMP hook")
class Hook(Project):
    def hook(self, tool: str, tool_input: dict, binary: str = CLI) -> dict:
        proc = subprocess.run(
            [*_js_runtime(), str(ROOT / "tests" / "hook_harness.mjs"), HOOK, str(self.root), tool,
             json.dumps(tool_input)],
            capture_output=True, text=True, env={**os.environ, "PERFSHYFT_BIN": binary}, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.splitlines()[-1])

    def test_blocks_wrong_language_and_allows_the_rest(self):
        self.save(WATCHER)
        blocked = self.hook("write", {"path": "watch.py", "content": "print(1)"})
        self.assertTrue(blocked["result"]["block"])
        self.assertIn("Python (.py) is not allowed", blocked["result"]["reason"])
        self.assertIsNone(self.hook("write", {"path": "src/main.rs", "content": ""})["result"])
        edit = self.hook("edit", {"input": "@@:open legacy.go\n@@:find\na\n@@:rep\nb\n"})
        self.assertTrue(edit["result"]["block"])
        self.assertIsNone(self.hook("write", {"path": "local://notes.py", "content": ""})["result"])
        self.assertIsNone(self.hook("read", {"path": "watch.py"})["result"])

    def test_failure_allows_the_write_with_a_warning(self):
        self.write(DECISION_FILE, "{broken")
        for binary in (CLI, str(self.root / "missing-perfshyft")):
            with self.subTest(binary):
                out = self.hook("write", {"path": "main.py", "content": ""}, binary=binary)
                self.assertNotIn("block", out["result"])
                self.assertIn("allowed unchecked", out["result"]["additionalContext"])
                self.assertTrue(out["warnings"])


if __name__ == "__main__":
    unittest.main()
