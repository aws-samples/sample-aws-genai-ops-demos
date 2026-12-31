"""
Known-vulnerability lookup for a function's pinned dependencies (OSV.dev),
and the security bonus it adds to the priority score.

Why a lookup and not the model: a CVE published after the model's training data
is invisible to it, and a model asked to "list CVEs" guesses ids. So the facts
come from OSV.dev (https://osv.dev, a free public vulnerability database that
aggregates the GitHub, PyPA, npm and NuGet advisories) for the EXACT pinned
versions found in the deployment package, and Nova only receives them as
context. Only package names and versions leave the account, never source code.

Plain functions, no AWS client. The lookup never raises: a network failure or a
non-200 answer returns scan status "failed" and the assessment carries on.
"""

import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

OSV_QUERY_URL = "https://api.osv.dev/v1/query"
OSV_VULN_PAGE = "https://osv.dev/vulnerability/"
OSV_TIMEOUT_S = 5
# Upper bound on lookups per function: one HTTPS call per pinned package.
MAX_LOOKUPS = 40
# VULN_LOOKUP=off disables the lookup (for an environment with no internet egress).
LOOKUP_ENABLED = os.environ.get("VULN_LOOKUP", "on").lower() != "off"

SEVERITY_ORDER = ["UNKNOWN", "LOW", "MODERATE", "HIGH", "CRITICAL"]
# Security bonus added to the priority score, by the highest severity found.
# The bonus per severity lives in the scoring rules (scoring_rules.py,
# priority.secCritical/secHigh/secModerate/secLow); see severity_points.

REQUIREMENTS_RE = re.compile(r"requirements[\w.\-]*\.txt", re.IGNORECASE)
DEV_FILE_RE = re.compile(r"(^|[\-_.])(dev|test|tests|testing|ci|lint|docs)([\-_.]|$)", re.IGNORECASE)
PYPI_PIN_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)(\[[^\]]*\])?\s*===?\s*([A-Za-z0-9_.!+\-]+)")
EXACT_SEMVER_RE = re.compile(r"^=?v?(\d+\.\d+\.\d+(?:[\-+][0-9A-Za-z.\-]+)?)$")
NUGET_REF_RE = re.compile(
    r"<PackageReference\s+[^>]*Include\s*=\s*\"([^\"]+)\"[^>]*Version\s*=\s*\"\[?([0-9][0-9A-Za-z.\-]*)\]?\"",
    re.IGNORECASE)


# ---------------------------------------------------------------------------
# Pinned dependencies from the manifests
# ---------------------------------------------------------------------------

def is_requirements_file(rel_path: str) -> bool:
    """requirements.txt and its variants (requirements-dev.txt, requirements_test.txt...). Pure."""
    return bool(REQUIREMENTS_RE.fullmatch(os.path.basename(rel_path.replace("\\", "/"))))


def _is_dev_file(rel_path: str) -> bool:
    stem = os.path.splitext(os.path.basename(rel_path.replace("\\", "/")))[0]
    return bool(DEV_FILE_RE.search(stem))


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return None


def parse_pins(rel_path: str, content: str) -> List[Dict[str, Any]]:
    """Exact pins of one manifest: [{ecosystem, name, version, file, dev}]. Pure.

    Only exact versions are looked up (name==1.2.3, "1.2.3" in package.json,
    Version="1.2.3" in a .csproj): a range has no single version to check.
    """
    base = os.path.basename(rel_path.replace("\\", "/"))
    pins: List[Dict[str, Any]] = []
    if is_requirements_file(rel_path):
        dev = _is_dev_file(rel_path)
        for line in content.splitlines():
            line = line.split("#", 1)[0]
            m = PYPI_PIN_RE.match(line)
            if m:
                pins.append({"ecosystem": "PyPI", "name": m.group(1), "version": m.group(3),
                             "file": rel_path, "dev": dev})
    elif base == "package.json":
        try:
            data = json.loads(content)
        except ValueError:
            return pins
        for section, dev in (("dependencies", False), ("devDependencies", True)):
            deps = data.get(section) if isinstance(data, dict) else None
            if not isinstance(deps, dict):
                continue
            for name, spec in deps.items():
                m = EXACT_SEMVER_RE.match(str(spec).strip())
                if m:
                    pins.append({"ecosystem": "npm", "name": name, "version": m.group(1),
                                 "file": rel_path, "dev": dev})
    elif base.lower().endswith((".csproj", ".fsproj")):
        for name, version in NUGET_REF_RE.findall(content):
            pins.append({"ecosystem": "NuGet", "name": name, "version": version,
                         "file": rel_path, "dev": False})
    return pins


def pinned_dependencies(extract_path: str, files: List[str]) -> List[Dict[str, Any]]:
    """Every exact pin found in the package's manifests, deduplicated (a package
    pinned in both a runtime and a dev file counts as runtime)."""
    seen: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for rel in sorted(files):
        base = os.path.basename(rel.replace("\\", "/"))
        if not (is_requirements_file(rel) or base == "package.json"
                or base.lower().endswith((".csproj", ".fsproj"))):
            continue
        content = _read(os.path.join(extract_path, rel))
        if content is None:
            continue
        for pin in parse_pins(rel, content):
            key = (pin["ecosystem"], pin["name"].lower(), pin["version"])
            if key not in seen or (seen[key]["dev"] and not pin["dev"]):
                seen[key] = pin
    return list(seen.values())


# ---------------------------------------------------------------------------
# Severity
# ---------------------------------------------------------------------------

_CVSS3_WEIGHTS = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
}


def _roundup(value: float) -> float:
    """CVSS v3.1 Roundup: smallest one-decimal number >= value."""
    i = int(round(value * 100000))
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def cvss3_base_score(vector: str) -> Optional[float]:
    """CVSS v3.0/v3.1 base score from a vector string, or None. Pure."""
    if not vector or not vector.startswith("CVSS:3"):
        return None
    try:
        m = dict(part.split(":", 1) for part in vector.split("/")[1:])
        scope_changed = m["S"] == "C"
        pr = {"N": 0.85, "L": 0.68 if scope_changed else 0.62, "H": 0.5 if scope_changed else 0.27}[m["PR"]]
        c, i, a = (_CVSS3_WEIGHTS["CIA"][m[k]] for k in ("C", "I", "A"))
        iss = 1 - (1 - c) * (1 - i) * (1 - a)
        impact = (7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15) if scope_changed else 6.42 * iss
        exploit = 8.22 * _CVSS3_WEIGHTS["AV"][m["AV"]] * _CVSS3_WEIGHTS["AC"][m["AC"]] * pr \
            * _CVSS3_WEIGHTS["UI"][m["UI"]]
        if impact <= 0:
            return 0.0
        total = 1.08 * (impact + exploit) if scope_changed else impact + exploit
        return _roundup(min(total, 10))
    except (KeyError, ValueError):
        return None


def severity_from_score(score: Optional[float]) -> str:
    if score is None:
        return "UNKNOWN"
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MODERATE"
    if score > 0:
        return "LOW"
    return "UNKNOWN"


def record_severity(record: dict) -> Tuple[str, Optional[float]]:
    """(severity, cvss_score) of one OSV record. The advisory's own rating
    (database_specific.severity, set by GitHub) wins; else the CVSS v3 vector."""
    score = None
    for sev in record.get("severity") or []:
        if str(sev.get("type", "")).startswith("CVSS_V3"):
            score = cvss3_base_score(str(sev.get("score", "")))
            if score is not None:
                break
    label = str((record.get("database_specific") or {}).get("severity", "")).upper()
    if label == "MEDIUM":
        label = "MODERATE"
    if label not in SEVERITY_ORDER or label == "UNKNOWN":
        label = severity_from_score(score)
    return label, score


# ---------------------------------------------------------------------------
# OSV lookup
# ---------------------------------------------------------------------------

def _query_osv(pin: dict) -> List[dict]:
    body = json.dumps({"package": {"name": pin["name"], "ecosystem": pin["ecosystem"]},
                       "version": pin["version"]}).encode("utf-8")
    req = Request(OSV_QUERY_URL, data=body, method="POST",
                  headers={"content-type": "application/json"})
    with urlopen(req, timeout=OSV_TIMEOUT_S) as resp:  # nosec B310 — fixed https URL  # nosemgrep: dynamic-urllib-use-detected
        return json.loads(resp.read().decode("utf-8")).get("vulns", []) or []


def _fixed_versions(record: dict, pin: dict) -> List[str]:
    fixed = set()
    for aff in record.get("affected") or []:
        pkg = aff.get("package") or {}
        if str(pkg.get("name", "")).lower() != pin["name"].lower():
            continue
        for rng in aff.get("ranges") or []:
            for event in rng.get("events") or []:
                if "fixed" in event:
                    fixed.add(str(event["fixed"]))
    return sorted(fixed)


def vulnerabilities_for(pin: dict, records: List[dict]) -> List[Dict[str, Any]]:
    """Fold the OSV records of one pin into one entry per vulnerability. Pure.

    OSV often returns the same flaw twice (a GHSA and a PYSEC record that alias
    each other): records sharing an id or alias are merged, the CVE id is
    preferred as the display id, and the highest known severity is kept.
    """
    groups: List[Dict[str, Any]] = []
    for rec in records:
        ids = {rec.get("id", "")} | set(rec.get("aliases") or [])
        ids.discard("")
        severity, score = record_severity(rec)
        group = next((g for g in groups if g["ids"] & ids), None)
        if group is None:
            group = {"ids": set(), "severity": "UNKNOWN", "cvss_score": None,
                     "summary": "", "fixed_in": set(), "osv_id": rec.get("id", "")}
            groups.append(group)
        group["ids"] |= ids
        if SEVERITY_ORDER.index(severity) > SEVERITY_ORDER.index(group["severity"]):
            group["severity"] = severity
        if score is not None and (group["cvss_score"] is None or score > group["cvss_score"]):
            group["cvss_score"] = score
        if not group["summary"] and rec.get("summary"):
            group["summary"] = str(rec["summary"])
        if str(rec.get("id", "")).startswith("GHSA-"):
            group["osv_id"] = rec["id"]
        group["fixed_in"] |= set(_fixed_versions(rec, pin))

    out = []
    for g in groups:
        cves = sorted(i for i in g["ids"] if i.startswith("CVE-"))
        out.append({
            "id": cves[0] if cves else g["osv_id"],
            "aliases": sorted(g["ids"]),
            "ecosystem": pin["ecosystem"],
            "package": pin["name"],
            "version": pin["version"],
            "file": pin["file"],
            "dev": bool(pin["dev"]),
            "severity": g["severity"],
            "cvss_score": g["cvss_score"],
            "summary": g["summary"][:300],
            "fixed_in": sorted(g["fixed_in"]),
            "url": OSV_VULN_PAGE + g["osv_id"],
        })
    return out


def lookup(pins: List[dict]) -> Tuple[List[Dict[str, Any]], str]:
    """Look every pin up on OSV.dev. Returns (vulnerabilities, scan_status).

    scan_status: "ok" (every lookup answered), "partial" (some failed),
    "failed" (none answered), "no_pins" (nothing to check), "disabled".
    Never raises.
    """
    if not LOOKUP_ENABLED:
        return [], "disabled"
    if not pins:
        return [], "no_pins"
    vulns: List[Dict[str, Any]] = []
    failures = 0
    checked = pins[:MAX_LOOKUPS]
    for pin in checked:
        try:
            vulns.extend(vulnerabilities_for(pin, _query_osv(pin)))
        except Exception as exc:  # network, timeout, bad JSON: never fatal
            failures += 1
            logger.warning("OSV lookup failed for one %s package: %s", pin["ecosystem"], type(exc).__name__)
    vulns.sort(key=lambda v: (-SEVERITY_ORDER.index(v["severity"]), v["package"].lower(), v["id"]))
    if failures == len(checked):
        status = "failed"
    elif failures or len(pins) > MAX_LOOKUPS:
        status = "partial"
    else:
        status = "ok"
    return vulns, status


def prompt_block(vulns: List[Dict[str, Any]]) -> str:
    """The Known vulnerabilities section of the Nova prompt ('' when none). Pure."""
    if not vulns:
        return ""
    lines = []
    for v in vulns:
        fixed = f", fixed in {', '.join(v['fixed_in'])}" if v["fixed_in"] else ""
        where = f"{v['file']}, dev/test only" if v["dev"] else v["file"]
        lines.append(f"- {v['package']}=={v['version']} ({where}): {v['id']} "
                     f"[{v['severity']}] {v['summary']}{fixed}")
    return ("## Known vulnerabilities (OSV.dev lookup of the exact pinned versions, verified):\n"
            + "\n".join(lines) + "\n\n")


# ---------------------------------------------------------------------------
# Priority bonus
# ---------------------------------------------------------------------------

def is_inactive(row: dict) -> bool:
    """Same rule as discover.base_priority_score's INACTIVE band. Pure."""
    return (int(row.get("invocation_count_14d", 0) or 0) == 0
            and float(row.get("avg_daily_invokes", 0) or 0) == 0)


def severity_points(rules: Optional[dict] = None) -> Dict[str, int]:
    """Bonus by severity from the scoring rules (scoring_rules.py). Pure."""
    import scoring_rules  # lazy: scoring_rules is plain data, no cycle
    p = (rules or scoring_rules.DEFAULTS)["priority"]
    return {"CRITICAL": p["secCritical"], "HIGH": p["secHigh"], "MODERATE": p["secModerate"],
            "LOW": p["secLow"], "UNKNOWN": 0}


def security_bonus(vulns: List[Dict[str, Any]], inactive: bool, rules: Optional[dict] = None) -> Tuple[int, str]:
    """(bonus, reason) added to the priority score. Pure, deterministic.

    The highest-severity finding sets the bonus (points per severity from the
    scoring rules); a finding only in a dev/test manifest keeps secDevPercent of
    it. An inactive function gets no bonus unless secInactive is on: it is a
    cleanup candidate, not a migration to move up. Bonuses do not add up.
    """
    if not vulns:
        return 0, ""
    import scoring_rules
    p = (rules or scoring_rules.DEFAULTS)["priority"]
    points = severity_points(rules)
    best, best_v = 0, None
    for v in vulns:
        bonus = points.get(v["severity"], 0)
        if v.get("dev"):
            bonus = (bonus * p["secDevPercent"]) // 100
        if bonus > best:
            best, best_v = bonus, v
    if inactive and not p["secInactive"]:
        return 0, f"no security bonus: inactive function ({len(vulns)} known vulnerabilit{'y' if len(vulns) == 1 else 'ies'})"
    if best_v is None:
        return 0, ""
    scope = ", dev/test only" if best_v.get("dev") else ""
    return best, f"+{best} security: {best_v['id']} in {best_v['package']} ({best_v['severity'].lower()}{scope})"


def final_score(score_without_bonus: int, bonus: int) -> int:
    """Priority score with the security bonus, clamped to 0..100. Pure."""
    return max(0, min(100, int(score_without_bonus) + int(bonus)))
