"""
Migration complexity score: rules over what Nova found in the code, plus a
bounded Nova adjustment. Same shape as the priority score (discover.py).

Nova no longer picks LOW/MEDIUM/HIGH on its own. It lists the breaking changes,
deprecated APIs and dependency issues it sees, and returns an adjustment of at
most ADJUSTMENT_LIMIT for what the counts miss, with one sentence of reasoning.
The level is then read from the score, so the dashboard can show every step.

Plain functions, no AWS client.
"""

from typing import Any, Dict, List

ADJUSTMENT_LIMIT = 15

# (points per item, cap) for each counted list.
BREAKING_POINTS, BREAKING_CAP = 15, 45
DEPRECATED_POINTS, DEPRECATED_CAP = 8, 24
DEPENDENCY_POINTS, DEPENDENCY_CAP = 5, 15
PARTIAL_READ_POINTS = 5

# Lower bound of each level, highest first.
LEVELS = [(60, "HIGH"), (30, "MEDIUM"), (0, "LOW")]


def complexity_label(score: int) -> str:
    """LOW (0-29), MEDIUM (30-59), HIGH (60-100). Pure."""
    return next(label for floor, label in LEVELS if score >= floor)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _counted(step: str, items: List[Any], each: int, cap: int, word: str) -> Dict[str, Any]:
    n = len(items or [])
    found = f"{_plural(n, word)} found" if n else "None found"
    return {"step": step, "points": min(n * each, cap), "detail": f"{found} · {each} each, at most {cap}"}


def base_complexity_parts(assessment: dict, code_info: dict) -> List[Dict[str, Any]]:
    """The rule steps of the complexity score: [{step, points, detail}]. Pure."""
    lines = int(code_info.get("lines_of_code", 0) or 0)
    files = int(code_info.get("num_source_files", 0) or 0)
    size = 10 if lines >= 1000 else 5 if lines >= 200 else 0
    parts = [
        _counted("Breaking changes", assessment.get("breaking_changes"), BREAKING_POINTS, BREAKING_CAP, "breaking change"),
        _counted("Deprecated APIs", assessment.get("deprecated_apis"), DEPRECATED_POINTS, DEPRECATED_CAP, "deprecated API"),
        _counted("Dependency issues", assessment.get("dependency_issues"), DEPENDENCY_POINTS, DEPENDENCY_CAP, "dependency issue"),
        {"step": "Code size", "points": size,
         "detail": f"{lines:,} lines in {_plural(files, 'source file')} (under 200: +0 · 200 to 999: +5 · 1,000 or more: +10)"},
    ]
    if code_info.get("source_truncated"):
        parts.append({"step": "Partial read", "points": PARTIAL_READ_POINTS,
                      "detail": "The source was cut to fit, so Nova saw only part of it"})
    return parts


def complexity_score(assessment: dict, code_info: dict) -> Dict[str, Any]:
    """{score, label, base, adjustment, reasoning, parts} for one assessment. Pure.

    score = clamp(sum(parts) + clamp(adjustment, -15, 15), 0, 100).
    """
    parts = base_complexity_parts(assessment, code_info)
    base = max(0, min(100, sum(p["points"] for p in parts)))
    try:
        adjustment = int(assessment.get("complexity_adjustment", 0) or 0)
    except (TypeError, ValueError):
        adjustment = 0
    adjustment = max(-ADJUSTMENT_LIMIT, min(ADJUSTMENT_LIMIT, adjustment))
    score = max(0, min(100, base + adjustment))
    return {"score": score, "label": complexity_label(score), "base": base, "adjustment": adjustment,
            "reasoning": str(assessment.get("complexity_reasoning", "") or ""), "parts": parts}
