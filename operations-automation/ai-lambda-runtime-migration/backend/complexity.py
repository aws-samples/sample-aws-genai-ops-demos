"""
Migration complexity score: rules over what Nova found in the code, plus a
bounded Nova adjustment. Same shape as the priority score (discover.py).

Nova does not pick LOW/MEDIUM/HIGH on its own. It lists the breaking changes,
deprecated APIs and dependency issues it sees, and returns an adjustment of at
most complexity.novaLimit for what the counts miss, with one sentence of
reasoning. The level is then read from the score, so the dashboard can show
every step.

The points come from the scoring rules (scoring_rules.py, editable in
Settings > Scoring rules). Plain functions, no AWS client.
"""

from typing import Any, Dict, List, Optional

import scoring_rules


def _rules(rules: Optional[dict]) -> Dict[str, Any]:
    return (rules or scoring_rules.DEFAULTS)["complexity"]


def adjustment_limit(rules: Optional[dict] = None) -> int:
    return int(_rules(rules)["novaLimit"])


def complexity_label(score: int, rules: Optional[dict] = None) -> str:
    """LOW, MEDIUM or HIGH from the level floors in the rules. Pure."""
    c = _rules(rules)
    if score >= c["bandHigh"]:
        return "HIGH"
    if score >= c["bandMedium"]:
        return "MEDIUM"
    return "LOW"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _counted(step: str, items: List[Any], each: int, cap: int, word: str) -> Dict[str, Any]:
    n = len(items or [])
    found = f"{_plural(n, word)} found" if n else "None found"
    return {"step": step, "points": min(n * each, cap), "detail": f"{found} · {each} each, at most {cap}"}


def base_complexity_parts(assessment: dict, code_info: dict, rules: Optional[dict] = None) -> List[Dict[str, Any]]:
    """The rule steps of the complexity score: [{step, points, detail}]. Pure."""
    c = _rules(rules)
    lines = int(code_info.get("lines_of_code", 0) or 0)
    files = int(code_info.get("num_source_files", 0) or 0)
    size = c["sizeBigPts"] if lines >= c["sizeBigLines"] else c["sizeMidPts"] if lines >= c["sizeMidLines"] else 0
    parts = [
        _counted("Breaking changes", assessment.get("breaking_changes"), c["breakingEach"], c["breakingCap"], "breaking change"),
        _counted("Deprecated APIs", assessment.get("deprecated_apis"), c["deprecatedEach"], c["deprecatedCap"], "deprecated API"),
        _counted("Dependency issues", assessment.get("dependency_issues"), c["depsEach"], c["depsCap"], "dependency issue"),
        {"step": "Code size", "points": size,
         "detail": (f"{lines:,} lines in {_plural(files, 'source file')} "
                    f"(under {c['sizeMidLines']:,}: +0 · {c['sizeMidLines']:,} or more: +{c['sizeMidPts']} · "
                    f"{c['sizeBigLines']:,} or more: +{c['sizeBigPts']})")},
    ]
    if code_info.get("source_truncated"):
        parts.append({"step": "Partial read", "points": c["partialPts"],
                      "detail": "The source was cut to fit, so Nova saw only part of it"})
    return parts


def complexity_score(assessment: dict, code_info: dict, rules: Optional[dict] = None) -> Dict[str, Any]:
    """{score, label, base, adjustment, reasoning, parts} for one assessment. Pure.

    score = clamp(sum(parts) + clamp(adjustment, -limit, limit), 0, 100).
    """
    parts = base_complexity_parts(assessment, code_info, rules)
    base = max(0, min(100, sum(p["points"] for p in parts)))
    limit = adjustment_limit(rules)
    try:
        adjustment = int(assessment.get("complexity_adjustment", 0) or 0)
    except (TypeError, ValueError):
        adjustment = 0
    adjustment = max(-limit, min(limit, adjustment))
    score = max(0, min(100, base + adjustment))
    return {"score": score, "label": complexity_label(score, rules), "base": base, "adjustment": adjustment,
            "reasoning": str(assessment.get("complexity_reasoning", "") or ""), "parts": parts}
