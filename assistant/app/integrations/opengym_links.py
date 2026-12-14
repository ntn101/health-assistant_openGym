"""Pure URL builders for openGym web deep links (ADR-006: text + links only, no media)."""

from __future__ import annotations

from urllib.parse import quote

# Exact muscle keys accepted by openGym `#/muscles?m=<key>` (docs/opengym-tools.json).
OPENGYM_MUSCLE_KEYS: frozenset[str] = frozenset(
    {
        "trapezius",
        "front-delts",
        "side-delts",
        "rear-delts",
        "chest",
        "lats",
        "upper-back",
        "serratus",
        "biceps",
        "triceps",
        "forearm",
        "abs",
        "obliques",
        "lower-back",
        "gluteal",
        "quadriceps",
        "hamstring",
        "adductors",
        "hip-flexors",
        "calves",
        "tibialis",
    }
)

_TARGET_ALIASES: dict[str, str] = {
    "glutes": "gluteal",
    "quads": "quadriceps",
    "hamstrings": "hamstring",
    "delts": "front-delts",
    "shoulders": "side-delts",
    "pectorals": "chest",
    "upper back": "upper-back",
    "lower back": "lower-back",
    "spine": "lower-back",
    "forearms": "forearm",
    "traps": "trapezius",
    "core": "abs",
    "abdominals": "abs",
    "waist": "abs",
}


def _clean_base(base_url: str | None) -> str | None:
    if not base_url:
        return None
    cleaned = base_url.strip().rstrip("/")
    return cleaned or None


def library_url(base_url: str | None) -> str | None:
    """Return the openGym exercise library URL (#/library)."""
    base = _clean_base(base_url)
    return f"{base}/#/library" if base else None


def routine_url(base_url: str | None, routine_id: str | None) -> str | None:
    """Return direct deep link to an openGym routine (#/plan/r/<routine_id>)."""
    base = _clean_base(base_url)
    if not base or not routine_id or not routine_id.strip():
        return None
    return f"{base}/#/plan/r/{quote(routine_id.strip(), safe='')}"


def normalize_muscle_key(target: str | None) -> str | None:
    """Map an exercise target muscle string to a valid openGym `#/muscles?m=` key."""
    if not target:
        return None
    raw = target.strip().lower()
    if raw in OPENGYM_MUSCLE_KEYS:
        return raw
    if raw in _TARGET_ALIASES:
        return _TARGET_ALIASES[raw]
    hyphenated = raw.replace(" ", "-")
    if hyphenated in OPENGYM_MUSCLE_KEYS:
        return hyphenated
    return None


def exercise_url(base_url: str | None, *, target: str | None = None) -> str | None:
    """Return deep link to `#/muscles?m=<muscle>` when target maps cleanly, else `#/library`."""
    base = _clean_base(base_url)
    if not base:
        return None
    muscle = normalize_muscle_key(target)
    if muscle is not None:
        return f"{base}/#/muscles?m={quote(muscle, safe='')}"
    return f"{base}/#/library"
