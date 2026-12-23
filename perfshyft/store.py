"""PerfShyft's own files: data folder, scratch folder and off switch. Nothing else is written."""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Gitignored folder for tool test results, past results, the off switch and scratch work."""
    return Path(os.environ.get("PERFSHYFT_DATA_DIR") or ROOT / "data")


def scratch_dir() -> Path:
    path = data_dir() / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(name: str, default):
    try:
        return json.loads((data_dir() / name).read_text("utf-8"))
    except FileNotFoundError:
        return default


def write_text(path: Path, text: str) -> None:
    """Replace a file atomically; the temporary file sits next to it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(f".{path.name}.tmp")
    scratch.write_text(text, "utf-8")
    os.replace(scratch, path)


def write_json(name: str, value) -> None:
    write_text(data_dir() / name, json.dumps(value, indent=2) + "\n")


def is_off() -> bool:
    return (data_dir() / "off").exists()


def set_off(off: bool) -> None:
    flag = data_dir() / "off"
    if off:
        write_text(flag, "off\n")
    else:
        flag.unlink(missing_ok=True)
