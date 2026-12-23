"""The typed evaluation an LLM sends, and its validation."""

from __future__ import annotations

import posixpath

KINDS = (
    "browser_ui", "mobile_app", "desktop_app", "api_service", "database_app", "realtime_service",
    "compute_engine", "model_training", "model_inference", "cli_or_helper", "automation", "embedded",
)
TARGETS = (
    "macos_x64", "macos_arm64", "linux_x64", "linux_arm64", "windows_x64", "browser", "ios", "android", "cloud_gpu",
)
STAGES = ("idea", "planning", "coding")
LEVELS = ("low", "medium", "high")
SCALES = ("small", "medium", "large")
PRIORITIES = ("speed", "memory", "startup", "package_size", "correctness", "development_speed")


def _string(description: str | None = None, **extra) -> dict:
    out = {"type": "string", "minLength": 1, **extra}
    if description:
        out["description"] = description
    return out


def _strings(description: str) -> dict:
    return {"type": "array", "items": {"type": "string", "minLength": 1}, "description": description}


def _object(properties: dict, required: tuple, description: str | None = None) -> dict:
    out = {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}
    if description:
        out["description"] = description
    return out


_BUILDER_FIELDS = {
    "os": {"type": "string", "enum": ["macos", "linux", "windows"]},
    "os_version": _string("e.g. 12.7.6"),
    "arch": {"type": "string", "enum": ["x86_64", "arm64"]},
    "xcode_version": _string("installed Xcode version, macOS only"),
    "toolchains": _strings("installed language toolchains, e.g. rust, go; perfshyft doctor lists them"),
}
_BUILDER = _object(_BUILDER_FIELDS, ("os", "os_version", "arch"))

_PRIORITY = {"type": "integer", "minimum": 0, "maximum": 5}

_TARGET = {"type": "string", "enum": list(TARGETS)}

_COMPONENT = _object(
    {
        "name": _string("short unique name"),
        "kind": {"type": "string", "enum": list(KINDS)},
        "target": {
            "anyOf": [_TARGET, {"type": "array", "items": _TARGET, "minItems": 1}],
            "description": "where it runs; a list for one code base on several platforms",
        },
        "target_os_version": _string("only when it matters"),
        "main_operation": _string("the main thing it does"),
        "data_scale": {"type": "string", "enum": list(SCALES)},
        "concurrency": {"type": "string", "enum": list(LEVELS)},
        "priorities": _object({name: _PRIORITY for name in PRIORITIES}, PRIORITIES, "0 = irrelevant, 5 = critical"),
        "offline": {"type": "boolean"},
        "required_libraries": _strings("libraries it must use; include a native library that does the heavy work"),
        "required_platform_features": _strings("e.g. file_watching, menu_bar, gui, gpu, camera, no_gc"),
        "assumptions": _strings("everything you inferred rather than were told"),
        "path": _string("component directory relative to the project root, e.g. web"),
        "required_language": _string("only a language the user explicitly requires"),
        "experimental": {"type": "boolean", "description": "true only if the user explicitly wants an experimental build"},
    },
    (
        "name", "kind", "target", "main_operation", "data_scale", "concurrency", "priorities", "offline",
        "required_libraries", "required_platform_features", "assumptions",
    ),
)

EVALUATION_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "PerfShyft evaluation",
    **_object(
        {
            "project": _object(
                {
                    "summary": _string("what is being built"),
                    "stage": {"type": "string", "enum": list(STAGES)},
                    "build_machine": _object(
                        {**_BUILDER_FIELDS, "remote_builders": {"type": "array", "items": _BUILDER}},
                        ("os", "os_version", "arch"),
                    ),
                    "existing_languages": _strings("languages already in the project; [] for a new project"),
                },
                ("summary", "stage", "build_machine", "existing_languages"),
            ),
            "components": {"type": "array", "items": _COMPONENT, "description": "code components; [] only if no code is needed"},
        },
        ("project", "components"),
    ),
}


class EvaluationError(ValueError):
    """The evaluation does not match the schema."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int}


def _check(value, schema: dict, where: str, errors: list[str]) -> None:
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            found: list[str] = []
            _check(value, option, where, found)
            if not found:
                return
        allowed = ", ".join(schema["anyOf"][0].get("enum", []))
        errors.append(f"{where}: expected one of [{allowed}] or a non-empty list of them, got {value!r}")
        return
    kind = schema["type"]
    if not isinstance(value, _TYPES[kind]) or (kind == "integer" and isinstance(value, bool)):
        errors.append(f"{where}: expected {kind}, got {type(value).__name__}")
        return
    if kind == "object":
        props = schema["properties"]
        for name in schema["required"]:
            if name not in value:
                errors.append(f"{where}: missing field '{name}'")
        for name, item in value.items():
            if name not in props:
                errors.append(f"{where}: unknown field '{name}' (allowed: {', '.join(props)})")
            else:
                _check(item, props[name], f"{where}.{name}", errors)
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{where}: needs at least {schema['minItems']} item(s)")
        for index, item in enumerate(value):
            _check(item, schema["items"], f"{where}[{index}]", errors)
    elif kind == "string":
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{where}: '{value}' is not one of {', '.join(schema['enum'])}")
        elif len(value.strip()) < schema.get("minLength", 0):
            errors.append(f"{where}: must not be empty")
    elif kind == "integer":
        if not schema.get("minimum", value) <= value <= schema.get("maximum", value):
            errors.append(f"{where}: {value} is outside {schema['minimum']}..{schema['maximum']}")


def clean_path(path: str) -> str | None:
    """Normalised project-relative directory, or None if it escapes the project."""
    norm = posixpath.normpath(path.replace("\\", "/").strip())
    if norm.startswith("/") or norm == ".." or norm.startswith("../") or (len(norm) > 1 and norm[1] == ":"):
        return None
    return norm


def validate(evaluation) -> None:
    """Raise EvaluationError with every problem found."""
    errors: list[str] = []
    _check(evaluation, EVALUATION_SCHEMA, "evaluation", errors)
    if not errors:
        names = [c["name"].strip().lower() for c in evaluation["components"]]
        for name in sorted({n for n in names if names.count(n) > 1}):
            errors.append(f"evaluation.components: duplicate component name '{name}'")
        for index, component in enumerate(evaluation["components"]):
            if "path" in component and clean_path(component["path"]) is None:
                errors.append(f"evaluation.components[{index}].path: must be relative and inside the project")
    if errors:
        raise EvaluationError(errors)
