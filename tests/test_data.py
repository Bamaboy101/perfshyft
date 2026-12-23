"""Data checks, generated chat files and proof that nothing is written outside the repository."""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from perfshyft import chat
from perfshyft.engine import load_data
from perfshyft.validate import problems

from .cases import CASES

ROOT = Path(__file__).resolve().parent.parent
WATCHER = next(ev for cid, ev, _e, _w in CASES if cid == "helper-mac-watcher")


class Validation(unittest.TestCase):
    def test_the_shipped_data_is_complete(self):
        self.assertEqual(problems(), [])

    def test_missing_pieces_are_reported(self):
        languages, limits = copy.deepcopy(load_data())
        del languages["languages"]["ruby"]["maturity"]
        del languages["kinds"]["game"]["fit"]["mojo"]
        languages["languages"]["php"]["sources"] = [{"url": "http://example.com", "checked": "soon"}]
        languages["languages"]["r"]["scores"]["speed"] = [9, "too high"]
        limits["limits"][0].pop("source")
        found = "\n".join(problems(languages, limits))
        for expected in ("language ruby: 'maturity' is missing", "kind game: no fit for mojo",
                         "language php: every source needs an https url", "language r: score 'speed'",
                         f"limit {limits['limits'][0]['id']}: needs an https source"):
            with self.subTest(expected):
                self.assertIn(expected, found)


class ChatFiles(unittest.TestCase):
    def test_committed_files_match_the_engine_data(self):
        text = (ROOT / "dist" / "perfshyft-chat.txt").read_text("utf-8")
        self.assertEqual(text, chat.paste_text())
        with zipfile.ZipFile(ROOT / "dist" / "perfshyft-chat.skill") as archive:
            self.assertEqual(archive.namelist(), ["perfshyft/SKILL.md"])
            skill = archive.read("perfshyft/SKILL.md").decode()
        self.assertEqual(skill, chat.skill_text())
        self.assertTrue(skill.startswith("---\nname: perfshyft\n"))
        data, limits = load_data()
        for needed in ("Judgement, not checked by the PerfShyft engine.", "READY_LATER", data["data_version"],
                       *(spec["name"] for spec in data["languages"].values()),
                       *(entry["statement"] for entry in limits["limits"]),
                       *data["kinds"]):
            with self.subTest(needed):
                self.assertIn(needed, skill)


# Runs the main flows while recording every file the process creates or changes.
_AUDITED = r"""
import io, json, os, sys
root, data_dir, project, fake_bin = sys.argv[1:5]
evaluation = sys.stdin.read()
outside = []

def check(path):
    real = os.path.realpath(os.fsdecode(path))
    if real != os.devnull and not real.startswith(root + os.sep):
        outside.append(real)

def hook(event, args):
    if event == "open":
        path, mode, flags = args
        writing = (mode and set(mode) & set("wax+")) or ((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if writing and not isinstance(path, int):
            check(path)
    elif event in ("os.mkdir", "os.remove", "os.rmdir") and args[-1] == -1:
        check(args[0])
    elif event == "os.rename" and args[-1] == -1:
        check(args[1])
    elif event == "os.symlink":
        check(args[1])
    elif event in ("tempfile.mkstemp", "tempfile.mkdtemp", "shutil.rmtree"):
        check(args[0])

sys.path.insert(0, root)
sys.addaudithook(hook)
from perfshyft import chat
from perfshyft.__main__ import main
from perfshyft.machine import doctor

os.chdir(project)
for argv in (["schema"], ["decide", "-"], ["save", "-", "--project", "."], ["gate", "--project", ".", "--file",
             "x.py"], ["audit", "--project", "."], ["outcome", "--project", ".", "--memory-mb", "3"],
             ["outcomes", "show"], ["off"], ["on"], ["status"], ["validate-data"], ["outcomes", "reset"]):
    sys.stdin = io.StringIO(evaluation)
    main(argv)
doctor(path=fake_bin, roots=())
chat.build(__import__("pathlib").Path(data_dir) / "dist")
print(json.dumps(outside), file=sys.__stderr__)
"""


class NothingOutside(unittest.TestCase):
    def test_nothing_is_written_to_tmp_or_anywhere_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            data, project, fake = tmp / "data", tmp / "project", tmp / "bin"
            for folder in (data, project, fake):
                folder.mkdir()
            tool = fake / "go"
            tool.write_text("#!/bin/sh\necho \"$TMPDIR $HOME\" >> \"$SEEN\"\ncase \"$1\" in\n"
                            "  version) echo 'go version go1.26.0 darwin/amd64' ;;\n"
                            "  build) printf '#!/bin/sh\\necho 42\\n' > t; chmod +x t ;;\nesac\n")
            tool.chmod(0o755)
            env = {**os.environ, "PERFSHYFT_DATA_DIR": str(data), "SEEN": str(tmp / "seen"),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            proc = subprocess.run([sys.executable, "-c", _AUDITED, str(ROOT), str(data), str(project), str(fake)],
                                  input=json.dumps(WATCHER), capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stderr.strip().splitlines()[-1]), [])
            self.assertTrue((project / "perfshyft.decision.json").exists())
            for line in (tmp / "seen").read_text().split():
                self.assertTrue(Path(line).resolve().is_relative_to(ROOT), line)


if __name__ == "__main__":
    unittest.main()
