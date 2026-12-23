"""Tests keep every file inside the repository: temporary folders, PerfShyft data and caches."""

import os
import tempfile
from pathlib import Path

SCRATCH = Path(__file__).resolve().parent.parent / "private" / "tmp"
SCRATCH.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(SCRATCH)
os.environ["TMPDIR"] = f"{SCRATCH}{os.sep}"
# The real past results, tool results and off switch stay untouched.
_DATA = tempfile.TemporaryDirectory(prefix="data-")
os.environ["PERFSHYFT_DATA_DIR"] = _DATA.name
# Test projects live inside this repository, which must not count as their project.
os.environ["GIT_CEILING_DIRECTORIES"] = str(SCRATCH)
os.environ["BUN_RUNTIME_TRANSPILER_CACHE_PATH"] = "0"
os.environ.pop("NODE_COMPILE_CACHE", None)
