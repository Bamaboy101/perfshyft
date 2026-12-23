"""Installed tools are judged by a real test, not by the command existing."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from perfshyft import store
from perfshyft.machine import decide_here, doctor, local_status, support
from perfshyft.mcp_server import compact
from perfshyft.schema import compact_schema

from .cases import CASES

WATCHER = next(ev for cid, ev, _e, _w in CASES if cid == "helper-mac-watcher")
MAC12 = {"os": "macos", "os_version": "12.7.6", "arch": "x86_64"}


class FakeTools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"PERFSHYFT_DATA_DIR": str(self.root / "data")})
        patch.start()
        self.addCleanup(patch.stop)

    def tool(self, folder: str, name: str, version: str, works: bool = True) -> str:
        path = self.root / folder / name
        path.parent.mkdir(exist_ok=True)
        build = "printf '#!/bin/sh\\necho 42\\n' > t; chmod +x t" if works else "echo 'link error' >&2; exit 1"
        run = "echo 42" if works else "echo 'crash' >&2; exit 1"
        path.write_text(f"#!/bin/sh\ncase \"$1\" in\n  version|--version) echo '{version}' ;;\n"
                        f"  build) {build} ;;\n  *) {run} ;;\nesac\n")
        path.chmod(0o755)
        return str(path.parent)

    def doctor(self, *folders, **kwargs):
        return doctor(path=os.pathsep.join(folders), roots=(), **kwargs)

    def test_a_command_that_fails_its_test_is_unavailable(self):
        folder = self.tool("bin", "go", "go version go1.26.1 darwin/amd64", works=False)
        report = self.doctor(folder)
        self.assertEqual(report["tools"]["go"]["status"], "FAILED")
        self.assertNotIn("go", report["build_machine"]["toolchains"])
        self.assertIn("go 1.26.1 failed its test", " ".join(report["warnings"]))
        self.assertIn("go", local_status()["broken"])

    def test_a_newer_unsupported_tool_that_works_is_allowed_with_a_warning(self):
        folder = self.tool("bin", "node", "v24.21.0")
        with mock.patch("perfshyft.machine.host", return_value=MAC12):
            report = self.doctor(folder)
        self.assertEqual(report["tools"]["node"]["status"], "WORKS_UNSUPPORTED")
        self.assertIn("typescript", report["build_machine"]["toolchains"])
        self.assertIn("node 24.21.0: not officially supported on macOS 12", " ".join(report["warnings"]))

    def test_a_supported_copy_is_preferred(self):
        newer = self.tool("new", "node", "v24.21.0")
        supported = self.tool("old", "node", "v22.20.0")
        with mock.patch("perfshyft.machine.host", return_value=MAC12):
            report = self.doctor(newer, supported)
        self.assertEqual(report["tools"]["node"], {"version": "22.20.0", "official": "yes", "test": "pass",
                                                   "status": "SUPPORTED"})

    def test_missing_required_tools_are_reported_and_answers_are_compact(self):
        folder = self.tool("bin", "go", "go version go1.27.5 darwin/amd64")
        report = self.doctor(folder)
        self.assertEqual(report["tools"]["rust"], {"status": "NOT_INSTALLED"})
        self.assertLess(len(compact(report).encode()), 3000)
        self.assertLess(len(compact(compact_schema()).encode()), 3000)
        full = self.doctor(folder, full=True)
        self.assertIn("candidates", full["tools"]["go"])

    def test_build_tools_are_known_by_presence_or_a_test_run(self):
        folder = self.tool("bin", "go", "go version go1.27.5 darwin/amd64")
        self.tool("bin", "flutter", "Flutter 3.50.0")
        (self.root / "sdk").mkdir()
        path = os.pathsep.join([folder, "/bin", "/usr/bin"])
        with mock.patch.dict(os.environ, {"PATH": path, "ANDROID_HOME": str(self.root / "sdk")}):
            before = local_status()["installed"]
            self.doctor(folder)
            after = local_status()["installed"]
        self.assertEqual(before, {"flutter": True, "dotnet": False, "android-sdk": True})
        self.assertEqual((after["go"], after["rust"], after["jvm"]), (True, False, False))

    def test_read_only_report_runs_and_writes_nothing(self):
        self.doctor(self.tool("bin", "go", "go version go1.26.0 darwin/amd64"))
        data = store.data_dir()
        before = sorted((str(p), p.stat().st_mtime_ns) for p in data.rglob("*"))
        report = doctor(run_tests=False)
        self.assertEqual(report["tools"]["go"]["status"], "SUPPORTED" if report["build_machine"]["os"] == "macos"
                         else "WORKS_UNSUPPORTED")
        self.assertEqual(before, sorted((str(p), p.stat().st_mtime_ns) for p in data.rglob("*")))
        self.assertEqual(decide_here(WATCHER)["status"], "OK")

    def test_a_changed_tool_must_be_tested_again(self):
        folder = self.tool("bin", "go", "go version go1.26.0 darwin/amd64", works=False)
        self.doctor(folder)
        os.utime(Path(folder) / "go", ns=(1, 1))
        self.assertEqual(local_status()["broken"], [])
        self.assertEqual(doctor(run_tests=False)["tools"]["go"], {"status": "UNTESTED"})


class OfficialSupport(unittest.TestCase):
    def test_support_on_macos_12(self):
        cases = {("node", "22.20.0"): "yes", ("node", "24.21.0"): "no", ("go", "1.26.3"): "yes",
                 ("go", "1.27.5"): "no", ("bun", "1.4.2"): "no", ("swift", "5.7.2"): "yes",
                 ("ruby", "2.6.10"): "no", ("rust", "1.93.0"): "yes", ("mojo", "1.3.0"): "no",
                 ("python", "3.14.2"): "yes", ("dart", "3.9.0"): "unknown"}
        for (tool, version), expected in cases.items():
            with self.subTest(tool=tool, version=version):
                self.assertEqual(support(tool, version, MAC12), expected)
        self.assertEqual(support("go", "1.27.5", {**MAC12, "os": "linux"}), "unknown")


if __name__ == "__main__":
    unittest.main()
