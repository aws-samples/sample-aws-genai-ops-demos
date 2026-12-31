"""Unit tests for security.py (pinned dependencies, OSV folding, severity,
priority bonus) and for the security paths in assess.py, discover.py and
migrate.py. No network: the OSV call is monkeypatched."""
import json
from unittest.mock import MagicMock

import pytest

import assess
import security
from tests.legacy_rules import LEGACY
from security import (cvss3_base_score, is_requirements_file, parse_pins, pinned_dependencies,
                      record_severity, security_bonus, vulnerabilities_for)


# The two OSV records returned today for pytest 8.3.5 (trimmed): one GHSA with a
# GitHub severity, one PYSEC alias with none.
GHSA = {
    "id": "GHSA-6w46-j5rx-g56g",
    "aliases": ["CVE-2025-71176", "PYSEC-2026-1845"],
    "summary": "pytest has vulnerable tmpdir handling",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:L/PR:N/UI:N/S:C/C:L/I:L/A:L"}],
    "database_specific": {"severity": "MODERATE", "cwe_ids": ["CWE-379"]},
    "affected": [{"package": {"name": "pytest", "ecosystem": "PyPI"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "9.0.3"}]}]}],
}
PYSEC = {
    "id": "PYSEC-2026-1845",
    "aliases": ["CVE-2025-71176", "GHSA-6w46-j5rx-g56g"],
    "summary": "",
    "affected": [{"package": {"name": "pytest", "ecosystem": "PyPI"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "9.0.3"}]}]}],
}
PIN = {"ecosystem": "PyPI", "name": "pytest", "version": "8.3.5", "file": "requirements-dev.txt", "dev": True}


# --- manifests ----------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("requirements.txt", True), ("requirements-dev.txt", True), ("sub/requirements_test.txt", True),
    ("requirements.in", False), ("my-requirements.txt", False), ("package.json", False),
])
def test_requirements_file_names(name, expected):
    assert is_requirements_file(name) is expected


def test_requirements_dev_file_is_a_manifest_for_nova():
    assert assess._is_manifest("requirements-dev.txt")
    assert not assess._is_manifest("poetry.lock")


def test_parse_requirements_exact_pins_only_and_dev_flag():
    content = "# tests\npytest==8.3.5  # pinned\nrequests>=2.0\nboto3[crt]==1.26.0\n-r base.txt\n"
    pins = parse_pins("requirements-dev.txt", content)
    assert [(p["name"], p["version"], p["dev"]) for p in pins] == [("pytest", "8.3.5", True), ("boto3", "1.26.0", True)]
    assert parse_pins("requirements.txt", "flask==2.0.1")[0]["dev"] is False


def test_parse_package_json_exact_versions_by_section():
    content = json.dumps({"dependencies": {"lodash": "4.17.20", "axios": "^1.0.0"},
                          "devDependencies": {"jest": "29.0.0"}})
    pins = parse_pins("package.json", content)
    assert {(p["name"], p["version"], p["dev"]) for p in pins} == {("lodash", "4.17.20", False), ("jest", "29.0.0", True)}
    assert parse_pins("package.json", "not json") == []


def test_parse_csproj_package_reference():
    content = '<Project><ItemGroup><PackageReference Include="Newtonsoft.Json" Version="12.0.1" /></ItemGroup></Project>'
    assert parse_pins("app/App.csproj", content)[0]["name"] == "Newtonsoft.Json"


def test_pinned_dependencies_dedupes_runtime_wins(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest==8.3.5\n")
    (tmp_path / "requirements-dev.txt").write_text("pytest==8.3.5\n")
    (tmp_path / "handler.py").write_text("x=1\n")
    pins = pinned_dependencies(str(tmp_path), ["handler.py", "requirements.txt", "requirements-dev.txt"])
    assert len(pins) == 1 and pins[0]["dev"] is False


# --- severity -------------------------------------------------------------------

@pytest.mark.parametrize("vector,score", [
    ("CVSS:3.1/AV:L/AC:L/PR:N/UI:N/S:C/C:L/I:L/A:L", 6.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0),
    ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N", None),
    ("garbage", None),
])
def test_cvss3_base_score(vector, score):
    assert cvss3_base_score(vector) == score


def test_record_severity_prefers_advisory_label_then_cvss():
    assert record_severity(GHSA) == ("MODERATE", 6.8)
    no_label = {**GHSA, "database_specific": {}}
    assert record_severity(no_label)[0] == "MODERATE"   # from CVSS 6.8
    assert record_severity(PYSEC) == ("UNKNOWN", None)
    assert record_severity({"database_specific": {"severity": "medium"}})[0] == "MODERATE"


# --- OSV folding ------------------------------------------------------------------

def test_aliases_fold_into_one_cve_with_best_severity():
    vulns = vulnerabilities_for(PIN, [PYSEC, GHSA])
    assert len(vulns) == 1
    v = vulns[0]
    assert v["id"] == "CVE-2025-71176"
    assert v["severity"] == "MODERATE"
    assert v["fixed_in"] == ["9.0.3"]
    assert v["dev"] is True
    assert v["url"].endswith("GHSA-6w46-j5rx-g56g")


def test_lookup_statuses(monkeypatch):
    monkeypatch.setattr(security, "_query_osv", lambda pin: [GHSA, PYSEC])
    vulns, status = security.lookup([PIN])
    assert status == "ok" and vulns[0]["id"] == "CVE-2025-71176"
    assert security.lookup([]) == ([], "no_pins")

    def boom(pin):
        raise TimeoutError()
    monkeypatch.setattr(security, "_query_osv", boom)
    assert security.lookup([PIN]) == ([], "failed")
    monkeypatch.setattr(security, "LOOKUP_ENABLED", False)
    assert security.lookup([PIN]) == ([], "disabled")


def test_prompt_block_lists_verified_facts():
    block = security.prompt_block(vulnerabilities_for(PIN, [GHSA]))
    assert "CVE-2025-71176" in block and "fixed in 9.0.3" in block and "dev/test only" in block
    assert security.prompt_block([]) == ""


# --- priority bonus -------------------------------------------------------------

def _v(sev, dev=False, vid="CVE-1"):
    return {"id": vid, "package": "p", "severity": sev, "dev": dev}


@pytest.mark.parametrize("vulns,bonus", [
    ([], 0),
    ([_v("CRITICAL")], 15), ([_v("HIGH")], 10), ([_v("MODERATE")], 5), ([_v("LOW")], 0), ([_v("UNKNOWN")], 0),
    ([_v("MODERATE", dev=True)], 2), ([_v("CRITICAL", dev=True)], 7),
    ([_v("MODERATE"), _v("HIGH"), _v("CRITICAL", dev=True)], 10),   # highest wins, no sum
])
def test_security_bonus_table(vulns, bonus):
    assert security_bonus(vulns, inactive=False, rules=LEGACY)[0] == bonus


def test_inactive_function_gets_no_bonus_but_a_reason():
    bonus, reason = security_bonus([_v("CRITICAL")], inactive=True, rules=LEGACY)
    assert bonus == 0 and "inactive" in reason


def test_bonus_reason_names_the_cve():
    assert security_bonus([_v("HIGH", vid="CVE-2024-1")], False, LEGACY)[1] == "+10 security: CVE-2024-1 in p (high)"


def test_final_score_clamped():
    assert security.final_score(95, 15) == 100 and security.final_score(0, 0) == 0


# --- assess_one writes the bonus and the re-computed score ----------------------

def _run_assess(monkeypatch, row, vulns):
    monkeypatch.setattr(assess.scoring_rules, "load", lambda: LEGACY)
    table = MagicMock()
    table.get_item.return_value = {"Item": row}
    monkeypatch.setattr(assess, "_table", lambda: table)
    monkeypatch.setattr(assess, "download_function_code",
                        lambda s, a, r: {"skipped": False, "function_name": "fn", "extract_path": "/x", "source_files": []})
    monkeypatch.setattr(assess, "read_source_code",
                        lambda p, f: {"lines_of_code": 1, "num_source_files": 1, "code_content": "x", "num_manifests": 1})
    monkeypatch.setattr(assess.security, "pinned_dependencies", lambda p, f: [PIN])
    monkeypatch.setattr(assess.security, "lookup", lambda pins: (vulns, "ok"))
    seen = {}

    def fake_ai(session, arn, runtime, code_info, v=None, rules=None):
        seen["vulns"] = v
        return {"complexity": "LOW", "summary": "s", "migration_risks": "none", "deprecated_apis": [],
                "breaking_changes": [], "dependency_issues": [], "security_findings": ["f"]}
    monkeypatch.setattr(assess, "assess_with_ai", fake_ai)
    target = {"item_key": "k", "function_arn": "arn:aws:lambda:eu-west-3:1:function:fn",
              "account_id": "1", "region": "eu-west-3", "runtime": "python3.9"}
    assess.assess_one(MagicMock(), target, "t")
    kw = table.update_item.call_args.kwargs
    written = {f: kw["ExpressionAttributeValues"][pn.replace("#a", ":v")] for pn, f in kw["ExpressionAttributeNames"].items()}
    return written, seen


def test_assess_adds_bonus_to_an_active_function(monkeypatch):
    vulns = [{**_v("HIGH", vid="CVE-9"), "cvss_score": 7.5}]
    row = {"priority_base": 50, "priority_adjustment": 5, "invocation_count_14d": 30, "avg_daily_invokes": 2}
    written, seen = _run_assess(monkeypatch, row, vulns)
    assert seen["vulns"] == vulns
    assert written["priority_security_bonus"] == 10
    assert written["priority_score"] == 65 and written["priority_label"] == "HIGH"
    assert written["vulnerability_scan"] == "ok" and written["security_findings"] == ["f"]
    assert written["vulnerabilities"][0]["id"] == "CVE-9"


def test_assess_inactive_keeps_score(monkeypatch):
    row = {"priority_base": 15, "priority_adjustment": 0, "invocation_count_14d": 0, "avg_daily_invokes": 0}
    written, _ = _run_assess(monkeypatch, row, vulnerabilities_for(PIN, [GHSA]))
    assert written["priority_security_bonus"] == 0
    assert written["priority_score"] == 15 and written["priority_label"] == "INACTIVE"


def test_assess_before_any_priority_writes_bonus_only(monkeypatch):
    written, _ = _run_assess(monkeypatch, {"invocation_count_14d": 5}, [_v("CRITICAL")])
    assert written["priority_security_bonus"] == 15
    assert "priority_score" not in written


# --- migrate passes the facts to AWS Transform -----------------------------------

def test_migrate_context_lists_vulnerabilities_and_findings():
    import migrate
    item = {"vulnerabilities": vulnerabilities_for(PIN, [GHSA]),
            "security_findings": ["handler.py: unsafe extraction"]}
    text = migrate.render_additional_plan_context(item, "python", "python3.13")
    assert "Known vulnerabilities: pytest==8.3.5 CVE-2025-71176 (moderate, fixed in 9.0.3)" in text
    assert "Security findings: handler.py: unsafe extraction" in text
