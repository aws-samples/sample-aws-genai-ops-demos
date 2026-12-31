"""Unit tests for complexity.py (rule score + bounded Nova adjustment), the
explained priority parts in discover.py, and the new fields assess_one writes."""
from unittest.mock import MagicMock

import pytest

import assess
import complexity
from tests.legacy_rules import LEGACY
from complexity import complexity_label, complexity_score
from discover import base_priority_parts, base_priority_score


def _a(breaking=0, deprecated=0, deps=0, adj=0, why=""):
    return {"breaking_changes": ["b"] * breaking, "deprecated_apis": ["d"] * deprecated,
            "dependency_issues": ["p"] * deps, "complexity_adjustment": adj, "complexity_reasoning": why}


def _code(lines=50, files=1, truncated=False):
    return {"lines_of_code": lines, "num_source_files": files, "source_truncated": truncated}


@pytest.mark.parametrize("score,label", [(0, "LOW"), (29, "LOW"), (30, "MEDIUM"), (59, "MEDIUM"), (60, "HIGH"), (100, "HIGH")])
def test_levels(score, label):
    assert complexity_label(score, LEGACY) == label


def test_real_rows_keep_novas_old_level():
    # The four demo rows read on 2026-12-31: the rule gives the level Nova gave.
    assert complexity_score(_a(1, 1, 1), _code(84, 2), LEGACY)["score"] == 28          # CUR initializer: LOW
    assert complexity_score(_a(), _code(424), LEGACY)["score"] == 5                     # baseline-overrides: LOW
    assert complexity_score(_a(), _code(95), LEGACY)["label"] == "LOW"                  # WebSocket handler
    r = complexity_score(_a(4, 4, 1), _code(134, 3), LEGACY)                            # mock python
    assert (r["score"], r["label"]) == (74, "HIGH")


def test_caps_size_and_partial_read():
    r = complexity_score(_a(9, 9, 9), _code(5000, 4, truncated=True), LEGACY)
    steps = {p["step"]: p["points"] for p in r["parts"]}
    assert steps == {"Breaking changes": 45, "Deprecated APIs": 24, "Dependency issues": 15,
                     "Code size": 10, "Partial read": 5}
    assert r["base"] == 99 and r["score"] == 99


def test_adjustment_is_clamped_and_score_bounded():
    assert complexity_score(_a(adj=40), _code(), LEGACY)["adjustment"] == 15
    assert complexity_score(_a(adj=-40), _code(), LEGACY)["score"] == 0
    assert complexity_score(_a(adj="x"), _code(), LEGACY)["adjustment"] == 0
    r = complexity_score(_a(2, adj=10, why="Many call sites"), _code(), LEGACY)
    assert (r["base"], r["adjustment"], r["score"], r["label"], r["reasoning"]) == (30, 10, 40, "MEDIUM", "Many call sites")


def test_parts_explain_counts():
    parts = complexity_score(_a(1), _code(84, 2), LEGACY)["parts"]
    assert parts[0] == {"step": "Breaking changes", "points": 15, "detail": "1 breaking change found · 15 each, at most 45"}
    assert parts[1]["detail"].startswith("None found")
    assert "84 lines in 2 source files" in parts[3]["detail"]


# --- priority parts ---------------------------------------------------------------

def _fn(alert, days, daily, inv=None):
    return {"alert_status": alert, "days_to_deprecation": days, "avg_daily_invokes": daily,
            "invocation_count_14d": inv if inv is not None else (0 if daily == 0 else 100)}


@pytest.mark.parametrize("fn", [
    _fn("Red", -1978, 37.1), _fn("Red", -79, 5), _fn("Yellow", 152, 2.5), _fn("Yellow", 0, 1),
    _fn("Yellow", 60, 20), _fn("Red", -10, 0.5), _fn("Red", -200, 500), _fn("Red", -380, 0),
])
def test_priority_parts_add_up_to_the_base(fn):
    parts = base_priority_parts(fn, LEGACY)
    assert max(0, min(100, sum(p["points"] for p in parts))) == base_priority_score(fn, LEGACY)


def test_priority_parts_wording():
    parts = base_priority_parts(_fn("Yellow", 152, 2.526), LEGACY)
    assert parts == [
        {"step": "Deprecation status", "points": 50, "detail": "Yellow: runtime deprecated in 152 days (Trusted Advisor)"},
        {"step": "Deadline", "points": 0, "detail": "More than 90 days left"},
        {"step": "Usage", "points": 0, "detail": "2.5 calls a day (between 1 and 10)"},
    ]
    assert base_priority_parts(_fn("Red", -380, 0), LEGACY)[0]["points"] == 15


# --- assess_one writes the complexity fields ----------------------------------

def test_assess_one_writes_rule_complexity(monkeypatch):
    monkeypatch.setattr(assess.scoring_rules, "load", lambda: LEGACY)
    table = MagicMock()
    table.get_item.return_value = {"Item": {}}
    monkeypatch.setattr(assess, "_table", lambda: table)
    monkeypatch.setattr(assess, "download_function_code",
                        lambda s, a, r: {"skipped": False, "function_name": "fn", "extract_path": "/x", "source_files": []})
    monkeypatch.setattr(assess, "read_source_code",
                        lambda p, f: {"lines_of_code": 134, "num_source_files": 3, "code_content": "x", "num_manifests": 1})
    monkeypatch.setattr(assess.security, "pinned_dependencies", lambda p, f: [])
    monkeypatch.setattr(assess.security, "lookup", lambda pins: ([], "no_pins"))
    monkeypatch.setattr(assess, "assess_with_ai", lambda s, a, r, c, v=None, rules=None: {
        **_a(4, 4, 1, adj=-5, why="Simple one-for-one replacements"),
        "summary": "s", "migration_risks": "none", "security_findings": []})
    out = assess.assess_one(MagicMock(), {"item_key": "k", "function_arn": "arn:aws:lambda:eu-west-3:1:function:fn",
                                          "account_id": "1", "region": "eu-west-3", "runtime": "python3.9"}, "t")
    kw = table.update_item.call_args.kwargs
    w = {f: kw["ExpressionAttributeValues"][pn.replace("#a", ":v")] for pn, f in kw["ExpressionAttributeNames"].items()}
    assert (w["complexity_base"], w["complexity_adjustment"], w["complexity_score"]) == (74, -5, 69)
    assert w["migration_complexity"] == "HIGH" and out["complexity"] == "HIGH"
    assert w["complexity_reasoning"] == "Simple one-for-one replacements"
    assert [p["step"] for p in w["complexity_parts"]] == ["Breaking changes", "Deprecated APIs", "Dependency issues", "Code size"]
