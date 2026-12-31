"""Unit tests for scoring_rules.py (defaults, guardrail, validation, load) and
the get/put_scoring_rules API actions."""
import copy
from unittest.mock import MagicMock

import pytest

import api
import complexity
import discover
import scoring_rules
import security
from scoring_rules import LIMIT, budget_total, complexity_budget, normalize, priority_budget
from tests.legacy_rules import LEGACY


def _with(group, **changes):
    r = scoring_rules.defaults()
    r[group].update(changes)
    return r


# --- defaults and guardrail ------------------------------------------------------

def test_defaults_use_exactly_the_full_budget():
    d = scoring_rules.defaults()
    assert budget_total(priority_budget(d["priority"])) == LIMIT
    assert budget_total(complexity_budget(d["complexity"])) == LIMIT
    assert normalize(d) == (d, [])


def test_the_old_rules_could_pass_100():
    assert budget_total(priority_budget(LEGACY["priority"])) == 125
    assert budget_total(complexity_budget(LEGACY["complexity"])) == 114
    _, errors = normalize(LEGACY)
    assert any("Priority: the highest possible score is 125" in e for e in errors)
    assert any("Complexity: the highest possible score is 114" in e for e in errors)


def test_inactive_path_counts_when_it_is_the_highest():
    r = _with("priority", startInactive=90, secInactive=True)
    parts = priority_budget(r["priority"])
    assert parts[0]["part"] == "Inactive start" and budget_total(parts) == 90 + 10 + 10


@pytest.mark.parametrize("group,change,message", [
    ("priority", {"startRed": 75}, "highest possible score is 115"),
    ("priority", {"novaLimit": 40}, "between 0 and 30"),
    ("priority", {"secDevPercent": 150}, "between 0 and 100"),
    ("priority", {"bandHigh": 70}, "Critical > High > Medium > Low"),
    ("priority", {"startRed": 1.5}, "whole number"),
    ("priority", {"startRed": True}, "whole number"),
    ("priority", {"secInactive": "yes"}, "true or false"),
    ("complexity", {"bandMedium": 60}, "High > Medium"),
    ("complexity", {"breakingCap": 50}, "highest possible score is 110"),
    ("complexity", {"breakingEach": 50}, "cannot be more than its cap (40)"),
    ("complexity", {"depsEach": 150}, "between -100 and 100"),
])
def test_invalid_rules_are_refused(group, change, message):
    _, errors = normalize(_with(group, **change))
    assert any(message in e for e in errors), errors


def test_unknown_keys_dropped_and_missing_keys_default():
    rules, errors = normalize({"priority": {"startRed": 55, "token": "x"}, "complexity": {}})
    assert errors == []
    assert rules["priority"]["startRed"] == 55 and "token" not in rules["priority"]
    assert rules["complexity"] == scoring_rules.DEFAULTS["complexity"]
    assert normalize("nope")[1]


# --- scorers follow the rules ----------------------------------------------------

def test_scorers_follow_custom_rules():
    r = _with("priority", startRed=40, bandCritical=90, bandHigh=50, novaLimit=5, secHigh=20)
    fn = {"alert_status": "Red", "days_to_deprecation": -200, "avg_daily_invokes": 50, "invocation_count_14d": 9}
    assert discover.base_priority_score(fn, r) == 40 + 10 + 5
    assert discover._priority_label(55, r) == "HIGH"
    assert security.security_bonus([{"id": "CVE-1", "package": "p", "severity": "HIGH", "dev": False}], False, r)[0] == 20
    c = _with("complexity", breakingEach=30, bandHigh=50)
    out = complexity.complexity_score({"breaking_changes": ["a", "b"], "complexity_adjustment": 99}, {"lines_of_code": 10}, c)
    assert (out["base"], out["adjustment"], out["label"]) == (40, 15, "HIGH")


def test_nova_off_skips_bedrock(monkeypatch):
    called = MagicMock()
    monkeypatch.setattr(discover.boto3, "client", called)
    r = _with("priority", novaLimit=0)
    fn = {"function_arn": "arn:a", "alert_status": "Red", "days_to_deprecation": -10, "avg_daily_invokes": 5,
          "invocation_count_14d": 9}
    out = discover.prioritize_with_bedrock(MagicMock(), "eu-west-3", [fn], r)
    assert out["arn:a"]["adjustment"] == 0 and not called.called


# --- load --------------------------------------------------------------------------

def _load_with_item(monkeypatch, item=None, error=None):
    import inventory
    tbl = MagicMock()
    if error:
        tbl.get_item.side_effect = error
    else:
        tbl.get_item.return_value = {"Item": item} if item is not None else {}
    monkeypatch.setattr(inventory, "table", lambda: tbl)
    src = open(scoring_rules.__file__).read()
    ns = {}
    exec(compile(src, scoring_rules.__file__, "exec"), ns)  # a fresh copy, not the stubbed module
    return ns["load"]()


def test_load_saved_rules(monkeypatch):
    saved = _with("priority", startRed=55)
    assert _load_with_item(monkeypatch, {"rules": saved})["priority"]["startRed"] == 55


def test_load_falls_back_to_defaults(monkeypatch):
    assert _load_with_item(monkeypatch, None) == scoring_rules.DEFAULTS
    assert _load_with_item(monkeypatch, {"rules": copy.deepcopy(LEGACY)}) == scoring_rules.DEFAULTS  # invalid
    assert _load_with_item(monkeypatch, error=RuntimeError("boom")) == scoring_rules.DEFAULTS


# --- API ---------------------------------------------------------------------------

def test_get_scoring_rules_action():
    out = api.dispatch({"action": "get_scoring_rules"})
    assert out["rules"] == scoring_rules.DEFAULTS and out["defaults"] == scoring_rules.DEFAULTS and out["limit"] == 100


def test_put_scoring_rules_saves_valid_rules(monkeypatch):
    tbl = MagicMock()
    monkeypatch.setattr(api, "_table", lambda: tbl)
    out = api.dispatch({"action": "put_scoring_rules", "rules": _with("priority", startRed=55)})
    assert out["saved"] is True
    item = tbl.put_item.call_args.kwargs["Item"]
    assert item["item_key"] == "settings#scoring" and item["rules"]["priority"]["startRed"] == 55


def test_put_scoring_rules_refuses_over_100(monkeypatch):
    tbl = MagicMock()
    monkeypatch.setattr(api, "_table", lambda: tbl)
    out = api.dispatch({"action": "put_scoring_rules", "rules": _with("priority", startRed=80)})
    assert out["saved"] is False and any("120" in e for e in out["errors"])
    assert not tbl.put_item.called
