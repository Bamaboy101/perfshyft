"""Expected evaluation cases.

Written before the scoring data, from the specified expected direction and
engineering judgement. Change an expectation only if the judgement itself is
wrong, never just to make a test pass.
"""

MAC = {"os": "macos", "os_version": "12.7.6", "arch": "x86_64", "xcode_version": "14.2"}
LINUX = {"os": "linux", "os_version": "24.04", "arch": "x86_64"}
RATTLE_LINUX = {**LINUX, "toolchains": ["rattle"]}
MACOS_CI = {"os": "macos", "os_version": "26.0", "arch": "arm64", "xcode_version": "26.4"}
WINDOWS = {"os": "windows", "os_version": "11", "arch": "x86_64"}


def priorities(speed=3, memory=3, startup=3, package_size=3, correctness=3, development_speed=3):
    return {
        "speed": speed,
        "memory": memory,
        "startup": startup,
        "package_size": package_size,
        "correctness": correctness,
        "development_speed": development_speed,
    }


def component(name, kind, target, **fields):
    base = {
        "name": name,
        "kind": kind,
        "target": target,
        "main_operation": f"{name} work",
        "data_scale": "small",
        "concurrency": "low",
        "priorities": priorities(),
        "offline": False,
        "required_libraries": [],
        "required_platform_features": [],
        "assumptions": [],
    }
    base.update(fields)
    return base


def evaluation(*components, existing=(), builders=(), machine=None, summary="test project", stage="planning"):
    build = dict(machine or MAC)
    if builders:
        build["remote_builders"] = [dict(b) for b in builders]
    return {
        "project": {
            "summary": summary,
            "stage": stage,
            "build_machine": build,
            "existing_languages": list(existing),
        },
        "components": [dict(c) for c in components],
    }


# (case id, evaluation, allowed choices for the first component, why)
CASES = [
    (
        "browser-dashboard",
        evaluation(component("web", "browser_ui", "browser", priorities=priorities(3, 2, 4, 4, 3, 4))),
        {"typescript"},
        "browser interfaces are TypeScript",
    ),
    (
        "browser-react",
        evaluation(component("web", "browser_ui", "browser", required_libraries=["react"])),
        {"typescript"},
        "React runs only in JavaScript/TypeScript; TypeScript is the typed choice",
    ),
    (
        "training-cloud-gpu",
        evaluation(
            component("trainer", "model_training", "cloud_gpu", data_scale="large",
                      priorities=priorities(4, 3, 1, 1, 2, 4), required_libraries=["pytorch"])
        ),
        {"python"},
        "model training is Python on a cloud GPU",
    ),
    (
        "training-intel-mac",
        evaluation(component("trainer", "model_training", "macos_x64", priorities=priorities(4, 3, 1, 1, 2, 4))),
        {"python"},
        "training stays Python; the Intel Mac limit is stated, not avoided",
    ),
    (
        "training-jax",
        evaluation(component("trainer", "model_training", "cloud_gpu", required_libraries=["jax"])),
        {"python"},
        "JAX is a Python library",
    ),
    (
        "compute-linux",
        evaluation(
            component("engine", "compute_engine", "linux_x64", data_scale="large",
                      priorities=priorities(5, 4, 2, 2, 4, 2)),
            builders=[LINUX],
        ),
        {"rust"},
        "compute engines are Rust",
    ),
    (
        "compute-numpy",
        evaluation(
            component("engine", "compute_engine", "linux_x64", required_libraries=["numpy", "scipy"],
                      priorities=priorities(4, 3, 2, 1, 3, 4)),
            builders=[LINUX],
        ),
        {"python"},
        "a mature native library already does the work",
    ),
    (
        "compute-mac-correct",
        evaluation(component("kernel", "compute_engine", "macos_x64", priorities=priorities(4, 3, 2, 2, 5, 1))),
        {"rust"},
        "correctness critical compute is Rust on macOS",
    ),
    (
        "realtime-dev-speed",
        evaluation(
            component("chat", "realtime_service", "linux_x64", concurrency="high",
                      priorities=priorities(2, 2, 1, 1, 3, 5)),
            builders=[LINUX],
        ),
        {"go"},
        "high concurrency with development speed favours Go",
    ),
    (
        "realtime-performance",
        evaluation(
            component("gateway", "realtime_service", "linux_x64", concurrency="high",
                      priorities=priorities(5, 5, 3, 2, 4, 2)),
            builders=[LINUX],
        ),
        {"rust", "go"},
        "high concurrency service: Go or Rust by priorities",
    ),
    (
        "api-high-concurrency",
        evaluation(
            component("api", "api_service", "linux_x64", concurrency="high",
                      priorities=priorities(4, 3, 3, 3, 4, 3)),
            builders=[LINUX],
        ),
        {"go", "rust"},
        "high concurrency service: Go or Rust by priorities",
    ),
    (
        "api-existing-typescript",
        evaluation(
            component("api", "api_service", "linux_x64", concurrency="medium",
                      priorities=priorities(2, 2, 1, 1, 3, 5)),
            existing=["typescript"],
            builders=[LINUX],
        ),
        {"typescript", "go"},
        "a new service next to TypeScript stays TypeScript unless Go is clearly better",
    ),
    (
        "api-fastapi",
        evaluation(
            component("api", "api_service", "linux_x64", required_libraries=["fastapi"]),
            builders=[LINUX],
        ),
        {"python"},
        "FastAPI is a Python library",
    ),
    (
        "database-dev-speed",
        evaluation(
            component("crm", "database_app", "linux_x64", concurrency="medium",
                      required_libraries=["postgresql"], priorities=priorities(2, 2, 1, 1, 4, 5)),
            builders=[LINUX],
        ),
        {"typescript"},
        "database app with development speed favours TypeScript",
    ),
    (
        "database-performance",
        evaluation(
            component("ledger", "database_app", "linux_x64", concurrency="medium",
                      priorities=priorities(4, 5, 4, 4, 3, 2)),
            builders=[LINUX],
        ),
        {"go"},
        "database app with memory and speed priorities favours Go",
    ),
    (
        "helper-mac-watcher",
        evaluation(
            component("watcher", "cli_or_helper", "macos_x64",
                      main_operation="watch a folder and report file changes",
                      required_platform_features=["file_watching", "background_service"],
                      priorities=priorities(3, 5, 4, 4, 3, 3)),
        ),
        {"rust", "go"},
        "a small always running helper is Rust or Go",
    ),
    (
        "helper-linux-agent",
        evaluation(
            component("agent", "cli_or_helper", "linux_x64", priorities=priorities(3, 4, 4, 4, 3, 4)),
            builders=[LINUX],
        ),
        {"rust", "go"},
        "a small always running helper is Rust or Go",
    ),
    (
        "helper-user-python",
        evaluation(component("tool", "cli_or_helper", "macos_x64", required_language="python")),
        {"python"},
        "a language the user requires is kept",
    ),
    (
        "desktop-mac-menubar",
        evaluation(
            component("app", "desktop_app", "macos_x64", required_platform_features=["menu_bar"],
                      priorities=priorities(4, 4, 4, 4, 4, 3)),
        ),
        {"swift"},
        "a native Mac app is Swift",
    ),
    (
        "desktop-windows",
        evaluation(
            component("app", "desktop_app", "windows_x64", priorities=priorities(3, 3, 3, 3, 3, 4)),
            builders=[WINDOWS],
        ),
        {"csharp", "cpp", "rust"},
        "Windows desktop apps use C#, C++ or Rust",
    ),
    (
        "desktop-linux",
        evaluation(
            component("app", "desktop_app", "linux_x64", priorities=priorities(3, 3, 3, 3, 3, 3)),
            builders=[LINUX],
        ),
        {"rust", "cpp", "dart", "python", "typescript"},
        "Linux desktop has several reasonable toolkits",
    ),
    (
        "desktop-electron",
        evaluation(component("app", "desktop_app", "macos_x64", required_libraries=["electron"])),
        {"typescript"},
        "Electron is JavaScript/TypeScript",
    ),
    (
        "mobile-cross-platform",
        evaluation(
            component("app", "mobile_app", ["ios", "android"], priorities=priorities(3, 3, 3, 2, 3, 5)),
            builders=[MACOS_CI, LINUX],
        ),
        {"typescript", "dart"},
        "cross platform mobile is React Native or Flutter",
    ),
    (
        "mobile-ios-native",
        evaluation(component("app", "mobile_app", "ios", priorities=priorities(4, 4, 4, 4, 3, 3))),
        {"swift"},
        "an iOS only app is Swift",
    ),
    (
        "mobile-android-native",
        evaluation(
            component("app", "mobile_app", "android", priorities=priorities(3, 3, 3, 3, 3, 4)),
            builders=[LINUX],
        ),
        {"kotlin"},
        "an Android only app is Kotlin",
    ),
    (
        "inference-llama-mac",
        evaluation(
            component("llm", "model_inference", "macos_x64", required_libraries=["llama.cpp"],
                      priorities=priorities(5, 4, 2, 2, 3, 3)),
        ),
        {"cpp", "python"},
        "llama.cpp is used natively or through Python bindings",
    ),
    (
        "inference-onnx-server",
        evaluation(
            component("scorer", "model_inference", "linux_x64", required_libraries=["onnxruntime"],
                      priorities=priorities(5, 4, 2, 2, 3, 3)),
            builders=[LINUX],
        ),
        {"cpp", "python"},
        "ONNX Runtime serving is C++ or Python",
    ),
    (
        "automation-mac",
        evaluation(component("sync", "automation", "macos_x64", priorities=priorities(1, 1, 2, 1, 2, 5))),
        {"python"},
        "automation is Python",
    ),
    (
        "automation-linux",
        evaluation(
            component("report", "automation", "linux_x64", priorities=priorities(2, 2, 2, 2, 3, 5)),
            builders=[LINUX],
        ),
        {"python"},
        "automation is Python",
    ),
    (
        "embedded-arm",
        evaluation(
            component("sensor", "embedded", "linux_arm64", priorities=priorities(4, 5, 2, 3, 4, 2)),
            builders=[{**LINUX, "arch": "arm64"}],
        ),
        {"rust", "c"},
        "embedded Linux firmware is Rust or C",
    ),
    (
        "rattle-experimental",
        evaluation(
            component("kernel", "compute_engine", "linux_x64", experimental=True,
                      priorities=priorities(4, 3, 2, 2, 5, 1)),
            builders=[RATTLE_LINUX],
        ),
        {"rattle"},
        "an experimental linux_x64 build with a Rattle toolchain",
    ),
    (
        "api-correctness-critical",
        evaluation(
            component("payments", "api_service", "linux_x64", concurrency="high",
                      priorities=priorities(3, 3, 2, 2, 5, 3)),
            builders=[LINUX],
        ),
        {"rust"},
        "correctness critical service: Rattle is READY_LATER, so Rust",
    ),
]

DESIGN_ONLY = evaluation(summary="a logo and a colour palette, no code", stage="idea")
