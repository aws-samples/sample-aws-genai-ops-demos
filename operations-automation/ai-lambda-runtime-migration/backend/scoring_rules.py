"""
Scoring rules: the points behind the priority and complexity scores, editable
from the dashboard (Settings > Scoring rules) and stored in the inventory table.

Guardrail: the highest score each rule set can give, if every rule hits at
once, must be 100 or less. The API refuses rules that break it (validate), so a
score can never pass 100 through the rules; the scorers still clamp to 0..100.

DEFAULTS is a 100-point budget for each set. On the demo inventory it gives the
same levels as the rules it replaced (75/50 start, ±15 Nova, 15/10/5 security).

Saved rules apply at the next Discover. Plain functions, no AWS client except
in load/save (the inventory table).
"""

import copy
import logging
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)

SCORING_KEY = "settings#scoring"
LIMIT = 100
NOVA_MAX = 30

DEFAULTS: Dict[str, Dict[str, Any]] = {
    "priority": {
        "startRed": 60, "startYellow": 35, "startInactive": 15,
        "redFarDays": 180, "redFarPts": 10, "redPastPts": 5,
        "yellowNearDays": 30, "yellowNearPts": 10, "yellowSoonDays": 90, "yellowSoonPts": 5,
        "usageHighCalls": 100, "usageHighPts": 10, "usageMidCalls": 10, "usageMidPts": 5,
        "usageLowCalls": 1, "usageLowPts": -5,
        "novaLimit": 10,
        "secCritical": 10, "secHigh": 7, "secModerate": 3, "secLow": 0,
        "secDevPercent": 50, "secInactive": False,
        "bandCritical": 65, "bandHigh": 45, "bandMedium": 30, "bandLow": 20,
    },
    "complexity": {
        "breakingEach": 15, "breakingCap": 40, "deprecatedEach": 8, "deprecatedCap": 20,
        "depsEach": 5, "depsCap": 10,
        "sizeMidLines": 200, "sizeMidPts": 5, "sizeBigLines": 1000, "sizeBigPts": 10,
        "partialPts": 5,
        "novaLimit": 15,
        "bandHigh": 60, "bandMedium": 30,
    },
}

# Points may be negative (a usage malus) but stay within one score.
_POINTS = (-LIMIT, LIMIT)
_COUNT = (0, 100_000)           # day, call and line thresholds
_PERCENT = (0, 100)
_LEVEL = (0, LIMIT)
_NOVA = (0, NOVA_MAX)

_RANGES = {
    "priority": {
        **{k: _POINTS for k in ("startRed", "startYellow", "startInactive", "redFarPts", "redPastPts",
                                "yellowNearPts", "yellowSoonPts", "usageHighPts", "usageMidPts", "usageLowPts",
                                "secCritical", "secHigh", "secModerate", "secLow")},
        **{k: _COUNT for k in ("redFarDays", "yellowNearDays", "yellowSoonDays",
                               "usageHighCalls", "usageMidCalls", "usageLowCalls")},
        "novaLimit": _NOVA, "secDevPercent": _PERCENT,
        **{k: _LEVEL for k in ("bandCritical", "bandHigh", "bandMedium", "bandLow")},
    },
    "complexity": {
        **{k: _POINTS for k in ("breakingEach", "breakingCap", "deprecatedEach", "deprecatedCap",
                                "depsEach", "depsCap", "sizeMidPts", "sizeBigPts", "partialPts")},
        **{k: _COUNT for k in ("sizeMidLines", "sizeBigLines")},
        "novaLimit": _NOVA,
        **{k: _LEVEL for k in ("bandHigh", "bandMedium")},
    },
}
_BOOLS = {"priority": ("secInactive",), "complexity": ()}


def defaults() -> Dict[str, Dict[str, Any]]:
    return copy.deepcopy(DEFAULTS)


# ---------------------------------------------------------------------------
# Guardrail
# ---------------------------------------------------------------------------

def _pos(*values: float) -> float:
    return max(0, *values)


def priority_budget(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Highest points each part can add. Two paths can give the top score: an
    active function, or an inactive one (start + Nova, + security when allowed).
    The higher path is returned. Pure."""
    active = _pos(p["startRed"] + _pos(p["redFarPts"], p["redPastPts"]),
                  p["startYellow"] + _pos(p["yellowNearPts"], p["yellowSoonPts"]))
    usage = _pos(p["usageHighPts"], p["usageMidPts"], p["usageLowPts"])
    security = _pos(p["secCritical"], p["secHigh"], p["secModerate"], p["secLow"])
    active_total = active + usage + p["novaLimit"] + security
    inactive_total = p["startInactive"] + p["novaLimit"] + (security if p["secInactive"] else 0)
    if inactive_total > active_total:
        return [{"part": "Inactive start", "most": p["startInactive"]},
                {"part": "Nova", "most": p["novaLimit"]},
                {"part": "Security", "most": security if p["secInactive"] else 0}]
    return [{"part": "Start + deadline", "most": active}, {"part": "Usage", "most": usage},
            {"part": "Nova", "most": p["novaLimit"]}, {"part": "Security", "most": security}]


def complexity_budget(c: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Highest points each part can add. Pure."""
    return [{"part": "Breaking changes", "most": _pos(c["breakingCap"])},
            {"part": "Deprecated APIs", "most": _pos(c["deprecatedCap"])},
            {"part": "Dependency issues", "most": _pos(c["depsCap"])},
            {"part": "Code size", "most": _pos(c["sizeMidPts"], c["sizeBigPts"])},
            {"part": "Partial read", "most": _pos(c["partialPts"])},
            {"part": "Nova", "most": c["novaLimit"]}]


def budget_total(parts: List[Dict[str, Any]]) -> int:
    return int(sum(x["most"] for x in parts))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def normalize(raw: Any) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """(rules, errors) for a submitted or stored rule set. Pure.

    Missing keys take the default; unknown keys are dropped; numbers must be
    integers in range; levels must go down in order; and each set's highest
    possible score must be 100 or less. rules is only usable when errors == [].
    """
    errors: List[str] = []
    rules = defaults()
    if not isinstance(raw, dict):
        return rules, ["Rules must be an object with 'priority' and 'complexity'."]
    for group, ranges in _RANGES.items():
        given = raw.get(group) or {}
        if not isinstance(given, dict):
            errors.append(f"{group} must be an object.")
            continue
        for key, (lo, hi) in ranges.items():
            if key not in given:
                continue
            value = given[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
                errors.append(f"{group}.{key} must be a whole number.")
                continue
            if not lo <= value <= hi:
                errors.append(f"{group}.{key} must be between {lo} and {hi}.")
                continue
            rules[group][key] = int(value)
        for key in _BOOLS[group]:
            if key in given:
                if not isinstance(given[key], bool):
                    errors.append(f"{group}.{key} must be true or false.")
                else:
                    rules[group][key] = given[key]
    if errors:
        return rules, errors

    p, c = rules["priority"], rules["complexity"]
    if not p["bandCritical"] > p["bandHigh"] > p["bandMedium"] > p["bandLow"]:
        errors.append("Priority levels must go down: Critical > High > Medium > Low.")
    if not c["bandHigh"] > c["bandMedium"]:
        errors.append("Complexity levels must go down: High > Medium.")
    for each, cap, name in (("breakingEach", "breakingCap", "Breaking change"),
                            ("deprecatedEach", "deprecatedCap", "Deprecated API"),
                            ("depsEach", "depsCap", "Dependency issue")):
        if c[each] > c[cap]:
            errors.append(f"Complexity: {name}, each ({c[each]}) cannot be more than its cap ({c[cap]}).")
    for name, parts in (("Priority", priority_budget(p)), ("Complexity", complexity_budget(c))):
        top = budget_total(parts)
        if top > LIMIT:
            errors.append(f"{name}: the highest possible score is {top}. It must be {LIMIT} or less.")
    return rules, errors


# ---------------------------------------------------------------------------
# Storage (inventory table)
# ---------------------------------------------------------------------------

def load() -> Dict[str, Dict[str, Any]]:
    """The saved rules, or DEFAULTS when none are saved or the saved ones no
    longer pass validation (logged). Never raises on a read error: scoring
    falls back to DEFAULTS rather than failing a scan."""
    try:
        import inventory  # lazy: keeps this module importable without boto3 setup
        item = inventory.table().get_item(Key={"item_key": SCORING_KEY}).get("Item") or {}
        from common import decimals_to_native
        item = decimals_to_native(item) or {}
    except Exception as exc:  # noqa: BLE001 - scoring must not fail on a read
        logger.warning("scoring rules read failed, using defaults: %s", type(exc).__name__)
        return defaults()
    if not item.get("rules"):
        return defaults()
    rules, errors = normalize(item["rules"])
    if errors:
        logger.warning("saved scoring rules are invalid (%d errors), using defaults", len(errors))
        return defaults()
    return rules
