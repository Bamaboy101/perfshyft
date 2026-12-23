#!/usr/bin/env python3
"""Install PerfShyft into OMP, then test the installed tools once so MCP doctor has results.

Changed OMP files are first copied to private/omp-backups/<timestamp>/.
Remove again with `perfshyft uninstall`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from perfshyft.machine import doctor  # noqa: E402
from perfshyft.omp import OmpError, install  # noqa: E402


def main() -> int:
    try:
        changed = install()
    except OmpError as error:
        print(error, file=sys.stderr)
        return 1
    report = doctor()
    print(json.dumps({"changed": changed, "toolchains": report["build_machine"]["toolchains"],
                      "warnings": report["warnings"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
