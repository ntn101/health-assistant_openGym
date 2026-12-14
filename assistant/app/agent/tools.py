"""Allowlisted Gemini tool registry (openGym MCP schema + internal health tools)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.genai import types

_SCHEMA_PATH = Path(__file__).resolve().parent / "opengym_tools_schema.json"

# Explicit allowlists per skill `gemini-agent` & rule `50-gemini-usage`
OPENGYM_READ_TOOLS: frozenset[str] = frozenset(
    {
        "search_exercises",
        "list_routines",
        "get_routine",
        "get_week_plan",
        "preview_session",
        "list_workouts",
        "get_workout",
        "estimate_1rm",
        "muscle_balance",
        "list_favourites",
        "get_bodyweight",
        "get_measurements",
    }
)

# `delete_routine` is intentionally excluded from the model's allowlist.
OPENGYM_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "create_routine",
        "update_routine",
        "log_workout",
        "log_bodyweight",
    }
)

INTERNAL_READ_TOOLS: frozenset[str] = frozenset(
    {
        "get_today_plan",
        "get_garmin_metrics",
        "get_recent_runs",
        "get_profile",
        "get_checklist",
        "get_weather",
        "get_local_measurements",
    }
)

INTERNAL_WRITE_TOOLS: frozenset[str] = frozenset({"log_body_measurements"})

INTERNAL_SAFE_MEMORY_TOOLS: frozenset[str] = frozenset({"save_memory_note"})

ALL_ALLOWED_TOOLS: frozenset[str] = (
    OPENGYM_READ_TOOLS
    | OPENGYM_WRITE_TOOLS
    | INTERNAL_READ_TOOLS
    | INTERNAL_WRITE_TOOLS
    | INTERNAL_SAFE_MEMORY_TOOLS
)


@dataclass(frozen=True)
class ToolSpec:
    """Metadata for a single allowlisted tool."""

    name: str
    is_write: bool
    is_opengym: bool
    declaration: types.FunctionDeclaration


def _sanitize_json_schema(schema: Any) -> dict[str, Any]:
    """Convert openGym JSON Schema into a Gemini-compatible Schema dictionary."""
    if not isinstance(schema, dict):
        return {"type": "STRING"}

    raw_type = schema.get("type", "object")
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if t != "null"]
        raw_type = non_null[0] if non_null else "string"

    type_map = {
        "object": "OBJECT",
        "string": "STRING",
        "number": "NUMBER",
        "integer": "INTEGER",
        "boolean": "BOOLEAN",
        "array": "ARRAY",
    }
    gemini_type = type_map.get(str(raw_type).lower(), "STRING")
    out: dict[str, Any] = {"type": gemini_type}

    if isinstance(schema.get("description"), str):
        out["description"] = schema["description"][:400]

    if isinstance(schema.get("enum"), list) and gemini_type == "STRING":
        out["enum"] = [str(v) for v in schema["enum"] if v is not None]

    if gemini_type == "OBJECT":
        raw_props = schema.get("properties")
        if isinstance(raw_props, dict):
            props: dict[str, Any] = {}
            for key, val in raw_props.items():
                # Never expose dry_run to the model; the orchestrator enforces ADR-004
                if key == "dry_run":
                    continue
                props[str(key)] = _sanitize_json_schema(val)
            out["properties"] = props
        raw_req = schema.get("required")
        if isinstance(raw_req, list):
            req = [str(r) for r in raw_req if r != "dry_run"]
            if req:
                out["required"] = req

    elif gemini_type == "ARRAY":
        items = schema.get("items")
        out["items"] = (
            _sanitize_json_schema(items) if isinstance(items, dict) else {"type": "STRING"}
        )

    return out


def _build_internal_declarations() -> list[ToolSpec]:
    """Build FunctionDeclarations for internal assistant tools."""
    specs: list[tuple[str, str, dict[str, Any]]] = [
        (
            "get_today_plan",
            "Get today's deterministic DailyPlan (readiness, run, strength, schedule, checklist).",
            {"type": "OBJECT", "properties": {}},
        ),
        (
            "get_checklist",
            "Get today's checklist items and their due times.",
            {"type": "OBJECT", "properties": {}},
        ),
        (
            "get_garmin_metrics",
            "Get normalized Garmin daily health metrics (sleep, HRV, Body Battery, RHR, steps) "
            "for the past N days (1 to 28).",
            {
                "type": "OBJECT",
                "properties": {
                    "days": {
                        "type": "INTEGER",
                        "description": "Number of recent days to return (default 7, max 28).",
                    }
                },
            },
        ),
        (
            "get_recent_runs",
            "Get recent Garmin running activities (distance, duration, pace, HR) for past N days.",
            {
                "type": "OBJECT",
                "properties": {
                    "days": {
                        "type": "INTEGER",
                        "description": "Number of recent days to query (default 14, max 28).",
                    }
                },
            },
        ),
        (
            "get_profile",
            "Get the user's saved profile (goals, equipment, schedule, injury notes).",
            {"type": "OBJECT", "properties": {}},
        ),
        (
            "get_weather",
            "Get short-term local weather forecast (temperature, rain probability, heat alert) "
            "from Open-Meteo for the next N hours to advise on outdoor running.",
            {
                "type": "OBJECT",
                "properties": {
                    "hours": {
                        "type": "INTEGER",
                        "description": "Hours ahead to forecast (default 12, max 48).",
                    }
                },
            },
        ),
        (
            "get_local_measurements",
            "Get body circumference measurements logged via Telegram "
            "(waist, chest, wristLeft/Right, ankleLeft/Right, thighs, calves, bodyFat, etc.).",
            {"type": "OBJECT", "properties": {}},
        ),
        (
            "log_body_measurements",
            "Propose saving body circumference measurements (in cm, or bodyFat in %) to local "
            "assistant storage (requires user confirmation). Use openGym keys: neck, shoulders, "
            "chest, waist, hips, abdomen, upperArmLeft, upperArmRight, forearmLeft, forearmRight, "
            "wristLeft, wristRight, thighLeft, thighRight, calfLeft, calfRight, ankleLeft, "
            "ankleRight, bodyFat.",
            {
                "type": "OBJECT",
                "properties": {
                    "date": {
                        "type": "STRING",
                        "description": "Measurement date YYYY-MM-DD (defaults to today).",
                    },
                    "values": {
                        "type": "OBJECT",
                        "description": "Map of measurement key to numeric value (cm or %).",
                        "properties": {
                            "neck": {"type": "NUMBER"},
                            "shoulders": {"type": "NUMBER"},
                            "chest": {"type": "NUMBER"},
                            "waist": {"type": "NUMBER"},
                            "hips": {"type": "NUMBER"},
                            "abdomen": {"type": "NUMBER"},
                            "upperArmLeft": {"type": "NUMBER"},
                            "upperArmRight": {"type": "NUMBER"},
                            "forearmLeft": {"type": "NUMBER"},
                            "forearmRight": {"type": "NUMBER"},
                            "wristLeft": {"type": "NUMBER"},
                            "wristRight": {"type": "NUMBER"},
                            "thighLeft": {"type": "NUMBER"},
                            "thighRight": {"type": "NUMBER"},
                            "calfLeft": {"type": "NUMBER"},
                            "calfRight": {"type": "NUMBER"},
                            "ankleLeft": {"type": "NUMBER"},
                            "ankleRight": {"type": "NUMBER"},
                            "bodyFat": {"type": "NUMBER"},
                        },
                    },
                    "notes": {"type": "STRING", "description": "Optional note."},
                },
                "required": ["values"],
            },
        ),
        (
            "save_memory_note",
            "Save a short user preference or habit note (e.g. morning runs, dislikes burpees). "
            "Never save medical diagnoses or raw biometric numbers.",
            {
                "type": "OBJECT",
                "properties": {
                    "category": {
                        "type": "STRING",
                        "description": "Short category such as preference, schedule, equipment.",
                    },
                    "content": {
                        "type": "STRING",
                        "description": "Short note in Vietnamese (max 200 chars).",
                    },
                },
                "required": ["category", "content"],
            },
        ),
    ]

    result: list[ToolSpec] = []
    for name, desc, schema in specs:
        decl = types.FunctionDeclaration(
            name=name,
            description=desc,
            parameters=types.Schema.model_validate(schema),
        )
        result.append(
            ToolSpec(
                name=name,
                is_write=(name in INTERNAL_WRITE_TOOLS),
                is_opengym=False,
                declaration=decl,
            )
        )
    return result


def build_tool_registry(schema_path: Path | None = None) -> dict[str, ToolSpec]:
    """Load openGym MCP tool schemas through the allowlist and combine with internal tools."""
    path = schema_path or _SCHEMA_PATH
    raw_tools = json.loads(path.read_text(encoding="utf-8"))

    registry: dict[str, ToolSpec] = {}
    for entry in raw_tools:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str):
            continue
        if name not in OPENGYM_READ_TOOLS and name not in OPENGYM_WRITE_TOOLS:
            continue

        desc = str(entry.get("description") or "")[:450]
        sanitized = _sanitize_json_schema(entry.get("inputSchema", {"type": "object"}))
        decl = types.FunctionDeclaration(
            name=name,
            description=desc,
            parameters=types.Schema.model_validate(sanitized),
        )
        registry[name] = ToolSpec(
            name=name,
            is_write=(name in OPENGYM_WRITE_TOOLS),
            is_opengym=True,
            declaration=decl,
        )

    for internal_spec in _build_internal_declarations():
        registry[internal_spec.name] = internal_spec

    return registry
