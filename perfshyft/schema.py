"""The typed evaluation an LLM sends, its compact description and its validation."""

from __future__ import annotations

import posixpath

KINDS = (
    "browser_ui", "website", "mobile_app", "desktop_app", "browser_extension", "game", "api_service",
    "database_app", "realtime_service", "llm_agent", "data_pipeline", "compute_engine", "model_training",
    "model_inference", "cli_or_helper", "automation", "embedded",
)
TARGETS = (
    "macos_x64", "macos_arm64", "linux_x64", "linux_arm64", "windows_x64", "browser", "ios", "android", "cloud_gpu",
)
STAGES = ("idea", "planning", "coding")
LEVELS = ("low", "medium", "high")
SCALES = ("small", "medium", "large")
PRIORITIES = ("speed", "memory", "startup", "package_size", "correctness", "development_speed")
# Component hard limits: field, what it bounds, unit.
LIMITS = (("max_package_mb", "package", "MB"), ("max_memory_mb", "memory", "MB"), ("max_startup_ms", "startup", "ms"))


def _string(description: str | None = None, **extra) -> dict:
    out = {"type": "string", "minLength": 1, **extra}
    if description:
        out["description"] = description
    return out


def _strings(description: str | None = None) -> dict:
    out = {"type": "array", "items": {"type": "string", "minLength": 1}}
    if description:
        out["description"] = description
    return out


def _object(properties: dict, required: tuple, description: str | None = None) -> dict:
    out = {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}
    if description:
        out["description"] = description
    return out


_BUILDER_FIELDS = {
    "os": {"type": "string", "enum": ["macos", "linux", "windows"]},
    "os_version": _string("e.g. 12.7.6"),
    "arch": {"type": "string", "enum": ["x86_64", "arm64"]},
    "xcode_version": _string("Xcode version, macOS only"),
    "toolchains": _strings("languages whose tools work there, e.g. rust, go"),
}
_BUILDER = _object(_BUILDER_FIELDS, ("os", "os_version", "arch"))

_PRIORITY = {"type": "integer", "minimum": 0, "maximum": 5}

_TARGET = {"type": "string", "enum": list(TARGETS)}


def _limit(description: str) -> dict:
    return {"type": "number", "exclusiveMinimum": 0, "description": description}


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
        "required_libraries": _strings("libraries it must use, including a native library doing the heavy work"),
        "required_platform_features": _strings("e.g. file_watching, menu_bar, gui, gpu, camera, no_gc"),
        "assumptions": _strings("everything inferred rather than told"),
        "path": _string("component folder relative to the project root, e.g. web"),
        "required_language": _string("only a language the user explicitly requires"),
        "experimental": {"type": "boolean", "description": "true only if the user wants an experimental build"},
        "max_package_mb": _limit("hard limit on shipped size"),
        "max_memory_mb": _limit("hard limit on idle memory"),
        "max_startup_ms": _limit("hard limit on start time"),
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
                    "build_machine": _object(_BUILDER_FIELDS, ("os", "os_version", "arch")),
                    "remote_builders": {
                        "type": "array", "items": _BUILDER,
                        "description": "only builders the user has, e.g. a macOS CI runner for iOS",
                    },
                    "existing_languages": _strings("languages already in the project; [] if new"),
                },
                ("summary", "stage", "build_machine", "existing_languages"),
            ),
            "components": {"type": "array", "items": _COMPONENT, "description": "code components; [] if no code"},
        },
        ("project", "components"),
    ),
}


def compact_schema(schema: dict = EVALUATION_SCHEMA):
    """The schema as a small template: `a|b` choices, `?` marks optional fields."""
    if "anyOf" in schema:
        choices = "|".join(schema["anyOf"][0]["enum"])
        return f"{choices} or a list of these"
    if "enum" in schema:
        return "|".join(schema["enum"])
    kind = schema["type"]
    if kind == "object":
        return {
            name if name in schema["required"] else f"{name}?": compact_schema(spec)
            for name, spec in schema["properties"].items()
        }
    if kind == "array":
        item = compact_schema(schema["items"])
        if isinstance(item, dict):
            return [item]
        note = schema.get("description")
        return [f"{item}: {note}" if note else item]
    if kind == "string":
        return schema.get("description", "text")
    if kind == "integer":
        return f"{schema['minimum']}-{schema['maximum']}"
    if kind == "number":
        return f"number > 0: {schema['description']}"
    return schema.get("description", kind)


class EvaluationError(ValueError):
    """The evaluation does not match the schema."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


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
    if not isinstance(value, _TYPES[kind]) or (kind in ("integer", "number") and isinstance(value, bool)):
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
    elif kind == "number" and not schema.get("exclusiveMinimum", value - 1) < value < float("inf"):
        errors.append(f"{where}: {value} must be greater than {schema['exclusiveMinimum']}")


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
