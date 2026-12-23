"""This machine: facts, installed language tools and whether each really works here.

A tool counts as available only after a small program compiles or runs with it.
Test work happens in PerfShyft's own scratch folder with HOME, temporary files
and caches redirected there; no test uses the network.
"""

from __future__ import annotations

import datetime as dt
import glob
import os
import platform
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, store
from .engine import daily_table, decide, load_data, version_tuple

SUPPORTED, UNSUPPORTED, FAILED = "SUPPORTED", "WORKS_UNSUPPORTED", "FAILED"
_RANK = {SUPPORTED: 2, UNSUPPORTED: 1, FAILED: 0}
# Reported even when missing.
REQUIRED = ("python", "node", "go", "bun", "rust", "swift")


def _tool(commands, source, run, build=None, languages=(), toolchain=None, limits=None, version=("--version",),
          pattern=r"(\d+\.\d+(?:\.\d+)?)", kegs=()):
    return {"commands": commands, "file": source[0], "source": source[1], "run": run, "build": build,
            "languages": languages, "toolchain": toolchain, "limits": limits, "version": list(version),
            "pattern": pattern, "kegs": kegs}


_C_PRINT = '#include <stdio.h>\nint main(void) { printf("%d\\n", 6 * 7); return 0; }\n'
TOOLS = {
    "python": _tool(("python3.15", "python3.14", "python3.13", "python3.12", "python3"), ("t.py", "print(6 * 7)\n"),
                    ["{exe}", "-I", "-B", "t.py"], languages=("python",), toolchain="python", limits="python"),
    "node": _tool(("node",), ("t.mjs", "import { writeSync } from 'node:fs';\nwriteSync(1, String(6 * 7));\n"),
                  ["{exe}", "t.mjs"], languages=("typescript", "javascript"), toolchain="node", limits="node",
                  kegs=("node@*",)),
    "bun": _tool(("bun",), ("t.ts", "const n: number = 6 * 7;\nconsole.log(n);\n"), ["{exe}", "run", "t.ts"],
                 languages=("typescript", "javascript"), toolchain="node", limits="bun"),
    "go": _tool(("go",), ("main.go", 'package main\n\nimport "fmt"\n\nfunc main() { fmt.Println(6 * 7) }\n'),
                ["./t"], build=["{exe}", "build", "-o", "t", "main.go"], languages=("go",), toolchain="go",
                limits="go", version=("version",), kegs=("go@*",)),
    "rust": _tool(("rustc",), ("main.rs", 'fn main() { println!("{}", 6 * 7); }\n'), ["./t"],
                  build=["{exe}", "main.rs", "-o", "t"], languages=("rust",), toolchain="rust", limits="rust"),
    "swift": _tool(("swiftc",), ("main.swift", "print(6 * 7)\n"), ["./t"],
                   build=["{exe}", "-module-cache-path", "module-cache", "main.swift", "-o", "t"],
                   languages=("swift",), toolchain="swift", limits="swift", pattern=r"Swift version (\d+\.\d+(?:\.\d+)?)"),
    "c": _tool(("clang",), ("t.c", _C_PRINT), ["./t"], build=["{exe}", "t.c", "-o", "t"], languages=("c",),
               toolchain="clang", limits="clang"),
    "cpp": _tool(("clang++",), ("t.cpp", "#include <iostream>\nint main() { std::cout << 6 * 7 << std::endl; }\n"),
                 ["./t"], build=["{exe}", "t.cpp", "-o", "t"], languages=("cpp",), toolchain="clang", limits="clang"),
    "zig": _tool(("zig",), ("t.zig", 'const std = @import("std");\npub fn main() void { std.debug.print("{d}\\n", '
                            ".{6 * 7}); }\n"), ["{exe}", "run", "t.zig"], languages=("zig",), toolchain="zig",
                 limits="zig", version=("version",)),
    "java": _tool(("javac",), ("T.java", "public class T { public static void main(String[] a) "
                               "{ System.out.println(6 * 7); } }\n"), ["{java}", "T"], build=["{exe}", "T.java"],
                  languages=("java",), toolchain="jvm", limits="jdk", version=("-version",)),
    "kotlin": _tool(("kotlinc",), ("t.kt", "fun main() = println(6 * 7)\n"), ["java", "-jar", "t.jar"],
                    build=["{exe}", "t.kt", "-include-runtime", "-d", "t.jar"], languages=("kotlin",),
                    toolchain="jvm", limits="jdk", version=("-version",)),
    "dart": _tool(("dart",), ("t.dart", "void main() { print(6 * 7); }\n"), ["{exe}", "run", "t.dart"],
                  languages=("dart",), toolchain="dart", limits="dart"),
    "elixir": _tool(("elixir",), ("t.exs", "IO.puts(6 * 7)\n"), ["{exe}", "t.exs"], languages=("elixir",),
                    toolchain="beam", limits="elixir"),
    "julia": _tool(("julia",), ("t.jl", "println(6 * 7)\n"), ["{exe}", "--startup-file=no", "t.jl"],
                   languages=("julia",), toolchain="julia", limits="julia"),
    "php": _tool(("php",), ("t.php", "<?php echo 6 * 7, PHP_EOL;\n"), ["{exe}", "t.php"], languages=("php",),
                 toolchain="php", limits="php"),
    "ruby": _tool(("ruby",), ("t.rb", "puts 6 * 7\n"), ["{exe}", "t.rb"], languages=("ruby",), toolchain="ruby",
                  limits="ruby"),
    "r": _tool(("Rscript",), ("t.r", "cat(6 * 7)\n"), ["{exe}", "--vanilla", "t.r"], languages=("r",),
               toolchain="r", limits="r"),
    "mojo": _tool(("mojo",), ("t.mojo", "def main():\n    print(6 * 7)\n"), ["{exe}", "run", "t.mojo"],
                  languages=("mojo",), toolchain="mojo", limits="mojo"),
}
# Apple's /usr/bin stubs open an install dialog when the tools are missing, and
# write a lookup cache outside PerfShyft; the developer folder's tools are run directly.
_APPLE_STUBS = {"git", "python3", "swiftc", "clang", "clang++", "javac"}
_DEVELOPER_BINS = ("usr/bin", "Toolchains/XcodeDefault.xctoolchain/usr/bin")
_DEVELOPER_SDKS = ("SDKs/MacOSX.sdk", "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk")
# Keg-only Homebrew installs and nvm versions are installed tools too.
_EXTRA_ROOTS = ("/usr/local/opt", "/opt/homebrew/opt")


def host() -> dict:
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system(), platform.system())
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)
    version = platform.mac_ver()[0] if system == "macos" else platform.release()
    return {"os": system, "os_version": version, "arch": arch}


def _env(work: Path, developer: str | None = None) -> dict:
    """Environment that keeps a tool's files inside `work` or PerfShyft's cache and stays offline."""
    home, tmp = work / "home", work / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("NODE_OPTIONS", None)
    env.pop("NODE_COMPILE_CACHE", None)
    if developer:
        # Compilers call `cc`, `ld` and `clang` themselves; keep them off the Apple stubs.
        bins = [os.path.join(developer, b) for b in _DEVELOPER_BINS]
        env["PATH"] = os.pathsep.join([*(b for b in bins if os.path.isdir(b)), env.get("PATH", "")])
        sdk = next((p for p in (os.path.join(developer, s) for s in _DEVELOPER_SDKS) if os.path.isdir(p)), None)
        if sdk:
            env.setdefault("SDKROOT", sdk)
    env.update(
        HOME=str(home), TMPDIR=f"{tmp}{os.sep}", XDG_CACHE_HOME=str(home / ".cache"),
        RUSTUP_HOME=env.get("RUSTUP_HOME") or str(Path.home() / ".rustup"), RUSTUP_AUTO_INSTALL="0",
        CARGO_HOME=str(home / ".cargo"),
        GOCACHE=str(store.data_dir() / "cache" / "go-build"), GOPATH=str(home / "go"), GOENV="off", GOFLAGS="",
        GOPROXY="off", GOTOOLCHAIN="local", GOWORK="off",
        CLANG_MODULE_CACHE_PATH=str(work / "module-cache"), xcrun_nocache="1",
        BUN_INSTALL_CACHE_DIR=str(home / "bun"), BUN_RUNTIME_TRANSPILER_CACHE_PATH="0",
        PYTHONDONTWRITEBYTECODE="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
        JULIA_DEPOT_PATH=str(home / "julia"), GEM_HOME=str(home / "gems"),
    )
    return env


def _run(argv: list[str], env: dict, cwd: Path, timeout: int = 60) -> tuple[bool, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"{type(error).__name__}: {error}"
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def _candidates(spec: dict, path: str, roots: tuple) -> list[str]:
    """Every installed copy of a tool: PATH, keg-only installs and nvm."""
    found = [os.path.join(folder, name) for name in spec["commands"] for folder in path.split(os.pathsep) if folder]
    for root in roots:
        for keg in spec["kegs"]:
            found += sorted(glob.glob(os.path.join(root, keg, "bin", spec["commands"][0])))
    if "node" in spec["commands"] and roots:
        found += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")))
    seen, out = set(), []
    for item in found:
        if os.path.isfile(item) and os.access(item, os.X_OK) and os.path.realpath(item) not in seen:
            seen.add(os.path.realpath(item))
            out.append(item)
    return out


def _stamp(path: str) -> list:
    info = os.stat(path)
    return [os.path.realpath(path), info.st_mtime_ns, info.st_size]


def _unchanged(candidate: dict) -> bool:
    try:
        return _stamp(candidate["path"]) == candidate["stamp"]
    except OSError:
        return False


def support(tool: str, version: str, machine: dict) -> str:
    """'yes', 'no' or 'unknown': does upstream officially support this version on this macOS?"""
    if machine["os"] != "macos":
        return "unknown"
    _, limits = load_data()
    rules = [e for e in limits["limits"]
             if e["tool"] == tool and {"macos_max", "min_macos", "min_version"}.intersection(e)]
    if not rules:
        return "unknown"
    found, mac = version_tuple(version), version_tuple(machine["os_version"])[:2]
    for rule in rules:
        if "macos_max" in rule and mac[0] <= rule["macos_max"]:
            cap = version_tuple(rule["version"])
            if found[:len(cap)] > cap:
                return "no"
        if "min_version" in rule and found < version_tuple(rule["min_version"]):
            return "no"
        if "min_macos" in rule and (mac < version_tuple(str(rule["min_macos"]))
                                    or rule.get("macos_arch", machine["arch"]) != machine["arch"]):
            return rule.get("below", "no")
    return "yes"


def _test(spec: dict, exe: str, work: Path, developer: str | None) -> dict:
    """Version and compile/run result of one installed tool."""
    work.mkdir(parents=True, exist_ok=True)
    env = _env(work, developer)
    ok, output = _run([exe, *spec["version"]], env, work)
    found = re.search(spec["pattern"], output) if ok else None
    out = {"path": exe, "stamp": _stamp(exe), "version": found.group(1) if found else "unknown"}
    (work / spec["file"]).write_text(spec["source"], "utf-8")
    java = os.path.join(os.path.dirname(exe), "java")
    for step in ("build", "run"):
        if not spec[step]:
            continue
        argv = [part.replace("{exe}", exe).replace("{java}", java) for part in spec[step]]
        ok, output = _run(argv, env, work, 180 if step == "build" else 60)
        if not ok:
            return {**out, "test": "fail", "error": f"{step}: {output[-300:]}"}
    if "42" not in output:
        return {**out, "test": "fail", "error": f"run: expected 42, got {output[-100:]!r}"}
    return {**out, "test": "pass"}


def _developer_dir(work: Path) -> str | None:
    ok, output = _run(["/usr/bin/xcode-select", "-p"], _env(work), work)
    return output if ok else None


def _real_tool(exe: str, developer: str | None, work: Path) -> str | None:
    """The developer folder's binary behind an Apple stub; None if the stub has nothing behind it."""
    name = os.path.basename(exe)
    if not exe.startswith("/usr/bin/") or name not in _APPLE_STUBS:
        return exe
    if not developer:
        return None
    if name == "javac":  # the JDK, not the developer folder, is behind this stub
        ok, _ = _run(["/usr/libexec/java_home"], _env(work), work)
        return exe if ok else None
    return next((p for p in (os.path.join(developer, b, name) for b in _DEVELOPER_BINS) if os.path.isfile(p)), None)


def _probe_tools(cache: dict, retest: bool, machine: dict, path: str, roots: tuple, work: Path) -> dict:
    developer = _developer_dir(work / "developer") if machine["os"] == "macos" else None
    jobs = []
    for name, spec in TOOLS.items():
        found = _candidates(spec, path, roots)
        if machine["os"] == "macos":
            found = [_real_tool(exe, developer, work / "developer") for exe in found]
        installed = list(dict.fromkeys(exe for exe in found if exe))
        old = {c["path"]: c for c in cache.get(name, [])}
        for index, exe in enumerate(installed):
            known = old.get(exe)
            if known and not retest and _unchanged(known):
                jobs.append((name, known, None))
            else:
                jobs.append((name, None, (spec, exe, work / f"{name}-{index}", developer)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda job: job[1] or _test(*job[2]), jobs))
    tools: dict[str, list] = {}
    for (name, _, _), result in zip(jobs, results):
        spec = TOOLS[name]
        result["official"] = support(spec["limits"], result["version"], machine)
        result["status"] = (FAILED if result["test"] != "pass"
                            else SUPPORTED if result["official"] == "yes" else UNSUPPORTED)
        tools.setdefault(name, []).append(result)
    return tools


def _best(candidates: list[dict]) -> dict:
    """Officially supported first, then the newest version; PATH order breaks ties."""
    return max(candidates, key=lambda c: (_RANK[c["status"]], version_tuple(c["version"])))


def _toolchain_status(tools: dict) -> tuple[set, dict]:
    """(broken toolchain ids, unsupported toolchain id -> 'tool version') from fresh test results."""
    broken, unsupported = set(), {}
    by_toolchain: dict[str, list] = {}
    for name, candidates in tools.items():
        if candidates and name in TOOLS:
            by_toolchain.setdefault(TOOLS[name]["toolchain"], []).append((name, _best(candidates)))
    for toolchain, found in by_toolchain.items():
        passing = [(name, best) for name, best in found if best["status"] != FAILED]
        if not passing:
            broken.add(toolchain)
        elif all(best["status"] == UNSUPPORTED for _, best in passing):
            name, best = passing[0]
            unsupported[toolchain] = f"{name} {best['version']}"
    return broken, unsupported


def _installed(cache: dict) -> dict[str, bool]:
    """Which build tools are here: SDKs by PATH and folder, language tools from the last doctor run."""
    # Flutter and .NET are not test-run (they update themselves or need a project): presence only.
    present = {name: shutil.which(name) is not None for name in ("flutter", "dotnet")}
    default = Path.home() / ("Library/Android/sdk" if sys.platform == "darwin" else "Android/Sdk")
    present["android-sdk"] = os.path.isdir(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
                                           or default)
    if cache.get("tested"):
        for name, spec in TOOLS.items():
            found = any(os.path.exists(c["path"]) for c in cache["tools"].get(name, []))
            present[spec["toolchain"]] = present.get(spec["toolchain"], False) or found
    return present


def local_status() -> dict:
    """What a decision needs to know about this machine, from the last doctor run. Read only."""
    cache = store.read_json("toolchains.json", {"tools": {}})
    fresh = {name: [c for c in candidates if _unchanged(c)] for name, candidates in cache["tools"].items()}
    broken, unsupported = _toolchain_status(fresh)
    return {**host(), "broken": sorted(broken), "unsupported": unsupported, "installed": _installed(cache)}


def decide_here(evaluation: dict, today: dt.date | None = None) -> dict:
    """The decision on this machine: past results and failed tools included."""
    return decide(evaluation, today=today, results=store.read_json("outcomes.json", []), local=local_status())


def _machine_details(machine: dict, work: Path) -> dict:
    env = _env(work)
    out = {"cpus_logical": os.cpu_count()}
    if machine["os"] != "macos":
        return {"hardware": out}
    for key, name in (("cpu", "machdep.cpu.brand_string"), ("cores_physical", "hw.physicalcpu"),
                      ("ram_gb", "hw.memsize")):
        ok, value = _run(["/usr/sbin/sysctl", "-n", name], env, work)
        if ok:
            out[key] = value if key == "cpu" else int(value) // (1024 ** 3 if key == "ram_gb" else 1)
    details = {"hardware": out}
    developer_tools, developer = _run(["/usr/bin/xcode-select", "-p"], env, work)
    if developer_tools and "Xcode" in developer:
        ok, text = _run(["/usr/bin/xcodebuild", "-version"], env, work)
        found = re.search(r"Xcode (\d+\.\d+(?:\.\d+)?)", text) if ok else None
        if found:
            details["xcode_version"] = found.group(1)
    else:
        ok, info = _run(["/usr/sbin/pkgutil", "--pkg-info=com.apple.pkg.CLTools_Executables"], env, work)
        found = re.search(r"version: (\d+\.\d+)", info) if ok else None
        details["command_line_tools"] = found.group(1) if found else "missing"
    for tool in ("git", "gh"):
        exe = shutil.which(tool)
        exe = _real_tool(exe, developer if developer_tools else None, work) if exe else None
        if exe:
            done, text = _run([exe, "--version"], {**env, "GH_NO_UPDATE_NOTIFIER": "1"}, work)
            found = re.search(r"\d+\.\d+(?:\.\d+)?", text) if done else None
            if found:
                details.setdefault("other_tools", {})[tool] = found.group(0)
    return details


def doctor(full: bool = False, retest: bool = False, run_tests: bool = True, today: dt.date | None = None,
           path: str | None = None, roots: tuple = _EXTRA_ROOTS) -> dict:
    """Installed version, official support and a real test result for every language tool.

    With run_tests=False nothing is run or written: the last results are reported.
    """
    today = today or dt.date.today()
    data, limits = load_data()
    machine = host()
    cache = store.read_json("toolchains.json", {"tools": {}})
    if run_tests:
        work = store.scratch_dir() / f"doctor-{os.getpid()}"
        try:
            tools = _probe_tools(cache["tools"], retest, machine, path or os.environ.get("PATH", ""), roots, work)
            cache = {"tested": today.isoformat(), "tools": tools, "machine": _machine_details(machine, work / "host")}
            store.write_json("toolchains.json", cache)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    details = cache.get("machine", {})
    report_tools, warnings, languages = {}, [], []
    major = version_tuple(machine["os_version"])[0]
    for name, spec in TOOLS.items():
        candidates = [c for c in cache["tools"].get(name, []) if run_tests or _unchanged(c)]
        if not candidates:
            if name in REQUIRED and (run_tests or name not in cache["tools"]):
                report_tools[name] = {"status": "NOT_INSTALLED" if run_tests else "UNTESTED"}
            elif name in cache["tools"]:
                report_tools[name] = {"status": "UNTESTED"}
            continue
        best = _best(candidates)
        report_tools[name] = {k: best[k] for k in ("version", "official", "test", "status")}
        if full:
            report_tools[name]["path"] = best["path"]
            report_tools[name]["candidates"] = [{k: v for k, v in c.items() if k != "stamp"} for c in candidates]
        if best["status"] == FAILED:
            warnings.append(f"{name} {best['version']} failed its test here: unavailable.")
            continue
        languages += spec["languages"]
        if best["status"] == UNSUPPORTED:
            why = "not officially supported" if best["official"] == "no" else "official support not confirmed"
            warnings.append(f"{name} {best['version']}: {why} on macOS {major}; its test passed (WORKS_UNSUPPORTED).")
    if not run_tests and not cache["tools"]:
        warnings.append("No tool has been tested yet: run `perfshyft doctor` in a terminal.")
    build_machine = dict(machine)
    if "xcode_version" in details:
        build_machine["xcode_version"] = details["xcode_version"]
    build_machine["toolchains"] = list(dict.fromkeys(languages))
    notes = []
    if machine["os"] == "macos" and "command_line_tools" in details:
        notes.append(f"Full Xcode is not installed (Command Line Tools {details['command_line_tools']}); "
                     "iOS builds need Xcode or a remote macOS builder.")
    if machine["os"] != "linux" or machine["arch"] != "x86_64":
        notes.append("Rattle cannot run on this machine; it needs x86-64 Linux with AVX2.")
    stale = [e["id"] for e in limits["limits"]
             if (today - dt.date.fromisoformat(e["checked"])).days > limits["stale_after_days"]]
    report = {
        "perfshyft": __version__,
        "data_version": data["data_version"],
        "python": platform.python_version(),
        "tested": cache.get("tested"),
        "build_machine": build_machine,
        "tools": report_tools,
        "warnings": warnings,
        "notes": notes,
    }
    if stale:
        report["stale_limits"] = stale
    if full:
        report.update({k: v for k, v in details.items() if k != "xcode_version"})
        report["limits"] = [{**e, "stale": e["id"] in stale} for e in limits["limits"]]
        report["daily_development"] = daily_table(build_machine, set(local_status()["broken"]))
    return report
