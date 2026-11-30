#!/usr/bin/env python3
"""Check the package names this repository tells people to install.

An unregistered package name can be claimed by anyone on the public registry, and
the next person who runs the documented command then installs the claimant's code.
This script finds package names referenced in the repository and checks them.

Scanned files (tracked files; any location):
  - mcp.json                      (uvx / pipx / npx server commands)
  - README.md, POWER.md           (commands in fenced blocks and inline code)
  - requirements*.txt, pyproject.toml, package.json (declared dependencies)

Recognised invocations: `uvx <pkg>`, `pipx run <pkg>`, `npx <pkg>`,
`pip install <pkg>`, `npm install <pkg>`.

Checks:
  1. Existence: PyPI (https://pypi.org/pypi/<name>/json) and npm
     (https://registry.npmjs.org/<name>). A 404 is a finding. Network errors,
     timeouts and 5xx/429 responses are reported as warnings and never fail the run.
  2. Local, URL, git and workspace references are skipped (`--from .`, `-e .`,
     `git+https://...`, `file:`, `workspace:`, relative paths).
  3. A name that equals the `name` of a pyproject.toml / package.json in this
     repository, invoked by registry name, is a finding: install it from the local path.
  4. OSV (https://api.osv.dev/v1/query) is queried for `MAL-*` (malicious package)
     advisories on every referenced name. Any match is a finding.

Usage:
  check_package_references.py [--root DIR] [--changed-from GIT_REF] [--output FILE]

Exit code: 0 when there are no findings (warnings allowed), 1 otherwise.
Python 3.12+, standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

PYPI = "PyPI"
NPM = "npm"

TIMEOUT = 15
RETRIES = 2
WORKERS = 8
OSV_MAX_PAGES = 5
USER_AGENT = "package-reference-check (+https://github.com/aws-samples/sample-aws-genai-ops-demos)"

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "cdk.out", ".worktrees", "__pycache__"}

PYPI_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
NPM_NAME_RE = re.compile(
    r"^(?:@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*", re.IGNORECASE
)
ARCHIVE_SUFFIXES = (".whl", ".tar.gz", ".tgz", ".zip", ".txt", ".toml", ".json", ".cfg")


@dataclass(frozen=True)
class Ref:
    eco: str
    name: str
    path: str
    line: int
    source: str  # human-readable invocation, e.g. "uvx", "requirements"


@dataclass
class Report:
    findings: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checked: int = 0


# --------------------------------------------------------------------------- names

def normalize(eco: str, name: str) -> str:
    if eco == PYPI:
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower()


def _is_local_or_url(token: str) -> bool:
    t = token.strip()
    if not t:
        return True
    low = t.lower()
    if t[0] in ".~/\\":
        return True
    if "\\" in t or "://" in t or re.match(r"^[A-Za-z]:[\\/]", t):
        return True
    if low.startswith(("git+", "git:", "file:", "link:", "workspace:", "github:", "gitlab:",
                       "bitbucket:", "http:", "https:", "ssh:")):
        return True
    return low.endswith(ARCHIVE_SUFFIXES)


def parse_pypi_spec(token: str) -> str | None:
    """Return the PyPI project name from a requirement-like token, or None to skip."""
    token = token.strip().strip("'\"")
    if _is_local_or_url(token) or token.startswith("-"):
        return None
    m = PYPI_NAME_RE.match(token)
    if not m:
        return None
    rest = token[m.end():]
    if rest and rest[0] not in "[<>=!~;@ ":
        return None
    if rest.startswith("@") and rest[1:].lower().startswith(("git+", "http", "file", "/", ".")):
        return None  # direct reference: `name @ url`
    if rest.strip().startswith("@") and "://" in rest:
        return None
    return m.group(0)


def parse_npm_spec(token: str) -> str | None:
    """Return the npm package name from `name`, `name@range` or `@scope/name@range`."""
    token = token.strip().strip("'\"")
    if _is_local_or_url(token) or token.startswith("-"):
        return None
    m = NPM_NAME_RE.match(token)
    if not m:
        return None
    rest = token[m.end():]
    if rest and not rest.startswith("@"):
        return None
    if rest.startswith("@") and _is_local_or_url(rest[1:]):
        return None
    return m.group(0)


# --------------------------------------------------------------------- command parse

SEGMENT_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||>>?|2>)\s*")
PROMPT_RE = re.compile(r"^\s*(?:\$|>|PS>|PS [^>]*>)\s+")

UVX_VALUE_OPTS = {
    "--python", "-p", "--index", "--index-url", "--extra-index-url", "--default-index",
    "-i", "--find-links", "-f", "--constraints", "-c", "--overrides", "--env-file",
    "--directory", "--project", "--config-file", "--with-requirements", "--with-editable",
    "--refresh-package", "--reinstall-package", "--upgrade-package", "-P", "--cache-dir",
    "--no-binary-package", "--no-build-package", "--exclude-newer", "--index-strategy",
    "--keyring-provider", "--resolution", "--prerelease", "--link-mode", "--color",
    "--allow-insecure-host", "--build-constraints", "--python-preference",
    "--python-platform", "--spec", "--pip-args", "--suffix",
}
UVX_PKG_OPTS = {"--from", "--with", "--spec"}
NPX_PKG_OPTS = {"-p", "--package"}
NPX_VALUE_OPTS = {"--registry", "--prefix", "--cache", "--userconfig", "--node-options",
                  "--loglevel", "-w", "--workspace"}
PIP_VALUE_OPTS = {
    "-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-t", "--target",
    "--platform", "--python-version", "--implementation", "--abi", "-i", "--index-url",
    "--extra-index-url", "-f", "--find-links", "--prefix", "--root", "--only-binary",
    "--no-binary", "--python", "--upgrade-strategy", "--report", "--progress-bar",
    "--proxy", "--cert", "--client-cert", "--retries", "--timeout", "--src", "--log",
    "--cache-dir", "--config-settings", "-C", "--global-option", "--install-option",
    "--use-feature", "--exists-action", "--trusted-host", "--isolated-key",
}
NPM_VALUE_OPTS = {"--prefix", "--registry", "--workspace", "-w", "--tag", "--save-prefix",
                  "--loglevel", "--cache", "--userconfig", "--omit", "--include",
                  "--install-strategy", "--otp", "--scope"}


def _clean(tokens: list[str]) -> list[str]:
    out: list[str] = []
    for t in tokens:
        if t.startswith("#"):
            break
        t = t.strip("`").strip().strip("'\"")
        if t:
            out.append(t)
    return out


def _split_opt(tok: str) -> tuple[str, str | None]:
    if tok.startswith("--") and "=" in tok:
        k, v = tok.split("=", 1)
        return k, v
    return tok, None


def parse_uvx_like(args: list[str]) -> list[str]:
    """Return PyPI package specs for `uvx ...` / `pipx run ...` arguments."""
    specs: list[str] = []
    from_given = False
    i = 0
    while i < len(args):
        tok = args[i]
        key, inline = _split_opt(tok)
        if key.startswith("-"):
            if key in UVX_PKG_OPTS:
                val = inline if inline is not None else (args[i + 1] if i + 1 < len(args) else None)
                if inline is None:
                    i += 1
                if val is not None:
                    specs.append(val)
                    if key in ("--from", "--spec"):
                        from_given = True
            elif key in UVX_VALUE_OPTS and inline is None:
                i += 1
            i += 1
            continue
        if not from_given:
            specs.append(tok)  # first positional is the package when --from is absent
        break
    return specs


def parse_npx(args: list[str]) -> list[str]:
    specs: list[str] = []
    pkg_given = False
    i = 0
    while i < len(args):
        tok = args[i]
        key, inline = _split_opt(tok)
        if key.startswith("-"):
            if key in NPX_PKG_OPTS:
                val = inline if inline is not None else (args[i + 1] if i + 1 < len(args) else None)
                if inline is None:
                    i += 1
                if val is not None:
                    specs.append(val)
                    pkg_given = True
            elif key in ("-c", "--call"):
                break
            elif key in NPX_VALUE_OPTS and inline is None:
                i += 1
            i += 1
            continue
        if not pkg_given:
            specs.append(tok)
        break
    return specs


def parse_install(args: list[str], value_opts: set[str]) -> list[str]:
    """Return positional specs for `pip install` / `npm install` arguments."""
    specs: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        key, inline = _split_opt(tok)
        if key.startswith("-"):
            if key in value_opts and inline is None:
                i += 1
            i += 1
            continue
        specs.append(tok)
        i += 1
    return specs


PREFIX_WORDS = {"sudo", "python", "python3", "py", "-m", "env", "time", "command", "exec"}


def _is_command_prefix(tokens: list[str]) -> bool:
    return all(os.path.basename(t) in PREFIX_WORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t)
               for t in tokens)


def extract_from_tokens(tokens: list[str]) -> list[tuple[str, str, str]]:
    """Find invocations in one command's tokens. Returns (eco, spec, source)."""
    found: list[tuple[str, str, str]] = []
    for i, tok in enumerate(tokens):
        if i and not _is_command_prefix(tokens[:i]):
            break  # an invocation is only recognised at the start of a command
        base = os.path.basename(tok)
        rest = tokens[i + 1:]
        if base == "uvx":
            for s in parse_uvx_like(rest):
                found.append((PYPI, s, "uvx"))
        elif base == "pipx" and rest[:1] == ["run"]:
            for s in parse_uvx_like(rest[1:]):
                found.append((PYPI, s, "pipx run"))
        elif base == "npx":
            for s in parse_npx(rest):
                found.append((NPM, s, "npx"))
        elif base in ("pip", "pip3") and rest[:1] == ["install"]:
            for s in parse_install(rest[1:], PIP_VALUE_OPTS):
                found.append((PYPI, s, "pip install"))
        elif base == "npm" and rest[:1] and rest[0] in ("install", "i", "add"):
            for s in parse_install(rest[1:], NPM_VALUE_OPTS):
                found.append((NPM, s, "npm install"))
    return found


def extract_from_command_text(text: str) -> list[tuple[str, str, str]]:
    text = PROMPT_RE.sub("", text)
    found: list[tuple[str, str, str]] = []
    for segment in SEGMENT_SPLIT.split(text):
        tokens = _clean(segment.split())
        if tokens:
            found.extend(extract_from_tokens(tokens))
    return found


# --------------------------------------------------------------------- file scanners

def _to_refs(found: list[tuple[str, str, str]], path: str, line: int) -> list[Ref]:
    refs: list[Ref] = []
    for eco, spec, source in found:
        name = parse_pypi_spec(spec) if eco == PYPI else parse_npm_spec(spec)
        if name:
            refs.append(Ref(eco, name, path, line, source))
    return refs


def scan_markdown(path: str, text: str) -> list[Ref]:
    refs: list[Ref] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            refs.extend(_to_refs(extract_from_command_text(line), path, lineno))
        else:
            for span in re.findall(r"`([^`]+)`", line):
                refs.extend(_to_refs(extract_from_command_text(span), path, lineno))
    return refs


def scan_mcp_json(path: str, text: str) -> list[Ref]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    refs: list[Ref] = []
    for cfg in servers.values():
        if not isinstance(cfg, dict) or not isinstance(cfg.get("command"), str):
            continue
        args = [a for a in cfg.get("args", []) if isinstance(a, str)]
        tokens = [cfg["command"], *args]
        refs.extend(_to_refs(extract_from_tokens(tokens), path, _line_of(text, cfg["command"])))
    return refs


def _line_of(text: str, needle: str) -> int:
    idx = text.find(needle)
    return text.count("\n", 0, idx) + 1 if idx >= 0 else 1


def scan_requirements(path: str, text: str) -> list[Ref]:
    refs: list[Ref] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"\s+#.*$", "", raw).strip()
        if not line or line.startswith(("#", "-")):
            continue
        name = parse_pypi_spec(line.split(";")[0].strip())
        if name:
            refs.append(Ref(PYPI, name, path, lineno, "requirements"))
    return refs


def _pyproject_requirements(data: dict) -> list[str]:
    reqs: list[str] = []
    project = data.get("project", {})
    reqs += [r for r in project.get("dependencies", []) if isinstance(r, str)]
    for group in project.get("optional-dependencies", {}).values():
        reqs += [r for r in group if isinstance(r, str)]
    reqs += [r for r in data.get("build-system", {}).get("requires", []) if isinstance(r, str)]
    for group in data.get("dependency-groups", {}).values():
        reqs += [r for r in group if isinstance(r, str)]  # skips {include-group = ...} tables
    return reqs


def scan_pyproject(path: str, text: str) -> list[Ref]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    refs: list[Ref] = []
    for req in _pyproject_requirements(data):
        name = parse_pypi_spec(req)
        if name:
            refs.append(Ref(PYPI, name, path, _line_of(text, req), "pyproject.toml"))
    return refs


def scan_package_json(path: str, text: str) -> list[Ref]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    refs: list[Ref] = []
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for dep, value in deps.items():
            line = _line_of(text, f'"{dep}"')
            target = dep
            if isinstance(value, str):
                if value.startswith("npm:"):  # alias: the registry package is the target
                    target = value[4:]
                elif ":" in value or "/" in value or value.startswith("."):
                    continue  # file:, link:, workspace:, git, URL and path references
            name = parse_npm_spec(target)
            if name:
                refs.append(Ref(NPM, name, path, line, "package.json"))
    return refs


def local_project_name(path: str, text: str) -> tuple[str, str] | None:
    """Return (eco, name) declared by a pyproject.toml / package.json."""
    base = os.path.basename(path)
    try:
        if base == "pyproject.toml":
            name = tomllib.loads(text).get("project", {}).get("name")
            return (PYPI, name) if isinstance(name, str) else None
        if base == "package.json":
            name = json.loads(text).get("name")
            return (NPM, name) if isinstance(name, str) else None
    except (tomllib.TOMLDecodeError, json.JSONDecodeError, AttributeError):
        return None
    return None


def scanner_for(path: str):
    base = os.path.basename(path)
    low = base.lower()
    if base == "mcp.json":
        return scan_mcp_json
    if low in ("readme.md", "power.md"):
        return scan_markdown
    if low.startswith("requirements") and low.endswith(".txt"):
        return scan_requirements
    if base == "pyproject.toml":
        return scan_pyproject
    if base == "package.json":
        return scan_package_json
    return None


# ------------------------------------------------------------------------- repo files

def list_repo_files(root: Path) -> list[str]:
    """Tracked files relative to root (posix separators); walks the tree without git."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8", "replace")
        return [p for p in out.split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for f in filenames:
                files.append(Path(dirpath, f).relative_to(root).as_posix())
        return files


def changed_files(root: Path, ref: str) -> set[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", "--diff-filter=d", f"{ref}...HEAD"],
        check=True, capture_output=True,
    ).stdout.decode("utf-8", "replace")
    return {p.strip() for p in out.splitlines() if p.strip()}


def read_text(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ---------------------------------------------------------------------------- network

class NetworkError(Exception):
    """Transient problem: timeout, connection failure, 429 or 5xx."""


def http_request(url: str, body: dict | None = None) -> tuple[int, bytes]:
    """Return (status, body). Raises NetworkError for transient failures."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # nosec B310 - fixed https URLs
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, b""
            last = NetworkError(f"HTTP {e.code} from {url}")
            if e.code < 500 and e.code != 429:
                raise last
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = NetworkError(f"{type(e).__name__}: {getattr(e, 'reason', e)} ({url})")
        if attempt < RETRIES:
            time.sleep(1.5 * (attempt + 1))
    raise NetworkError(str(last))


def registry_url(eco: str, name: str) -> str:
    if eco == PYPI:
        return f"https://pypi.org/pypi/{urllib.parse.quote(name, safe='')}/json"
    return "https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@").replace("/", "%2F")


def exists_on_registry(eco: str, name: str) -> bool:
    status, _ = http_request(registry_url(eco, name))
    return status != 404


def _covers_whole_package(vuln: dict, eco: str, name: str) -> bool:
    """True when a MAL advisory marks every version of the package as malicious.

    Advisories that list only specific versions (a compromised release of an
    otherwise legitimate package) return False.
    """
    for aff in vuln.get("affected", []):
        pkg = aff.get("package", {})
        if pkg.get("ecosystem") != eco or normalize(eco, pkg.get("name", "")) != normalize(eco, name):
            continue
        ranges = aff.get("ranges", [])
        if not ranges and not aff.get("versions"):
            return True
        for rng in ranges:
            events = rng.get("events", [])
            opens_at_zero = any(e.get("introduced") == "0" for e in events)
            closed = any("fixed" in e or "last_affected" in e for e in events)
            if opens_at_zero and not closed:
                return True
    return False


def malicious_advisories(eco: str, name: str) -> tuple[list[str], list[str]]:
    """Return (whole-package MAL ids, version-specific MAL descriptions)."""
    whole: set[str] = set()
    partial: dict[str, list[str]] = {}
    token = None
    for _ in range(OSV_MAX_PAGES):
        body: dict = {"package": {"name": name, "ecosystem": eco}}
        if token:
            body["page_token"] = token
        _, raw = http_request("https://api.osv.dev/v1/query", body)
        payload = json.loads(raw or b"{}")
        for v in payload.get("vulns", []):
            vid = str(v.get("id", ""))
            if not vid.startswith("MAL-"):
                continue
            if _covers_whole_package(v, eco, name):
                whole.add(vid)
            else:
                versions = [x for a in v.get("affected", []) for x in a.get("versions", [])]
                partial[vid] = versions
        token = payload.get("next_page_token")
        if not token:
            break
    partial_desc = [f"{vid} (versions: {', '.join(vs) or 'see advisory'})" for vid, vs in sorted(partial.items())]
    return sorted(whole), partial_desc


def check_name(eco: str, name: str) -> dict:
    """Network checks for one package name. Never raises."""
    result: dict = {"missing": False, "mal": [], "mal_partial": [], "errors": []}
    try:
        result["missing"] = not exists_on_registry(eco, name)
    except NetworkError as e:
        result["errors"].append(f"existence check skipped: {e}")
    try:
        result["mal"], result["mal_partial"] = malicious_advisories(eco, name)
    except (NetworkError, json.JSONDecodeError, KeyError) as e:
        result["errors"].append(f"malicious-package lookup skipped: {e}")
    return result


# ------------------------------------------------------------------------------ main

def collect(root: Path, only: set[str] | None) -> tuple[list[Ref], dict[tuple[str, str], str]]:
    """Return (references in scope, local project names -> declaring file)."""
    refs: list[Ref] = []
    local: dict[tuple[str, str], str] = {}
    for rel in list_repo_files(root):
        scanner = scanner_for(rel)
        if scanner is None:
            continue
        text = read_text(root, rel)
        if text is None:
            continue
        declared = local_project_name(rel, text)
        if declared:
            local[(declared[0], normalize(*declared))] = rel
        if only is None or rel in only:
            refs.extend(scanner(rel, text))
    return refs, local


def self_ref_message(ref: Ref, declared_in: str) -> str:
    folder = os.path.dirname(declared_in) or "."
    if ref.eco == PYPI:
        fix = f"`uvx --from ./{folder} {ref.name}` or `pip install ./{folder}`"
    else:
        fix = f"`npm install ./{folder}` or a `file:` dependency"
    return (
        f"`{ref.name}` is defined in this repository ({declared_in}) but referenced by "
        f"registry name ({ref.source}). Install it from the local path instead, for example "
        f"{fix}. A name that is not registered can be claimed by anyone."
    )


def run(root: Path, only: set[str] | None) -> Report:
    report = Report()
    refs, local = collect(root, only)
    by_name: dict[tuple[str, str], list[Ref]] = {}
    for r in refs:
        by_name.setdefault((r.eco, normalize(r.eco, r.name)), []).append(r)

    to_check: list[tuple[str, str]] = []
    for key, rs in sorted(by_name.items()):
        if key in local:
            for r in rs:
                report.findings.append(f"{r.path}:{r.line}: {self_ref_message(r, local[key])}")
        else:
            to_check.append(key)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda k: check_name(*k), to_check))
    report.checked = len(to_check)

    for key, res in zip(to_check, results):
        eco, _ = key
        for r in by_name[key]:
            if res["missing"]:
                report.findings.append(
                    f"{r.path}:{r.line}: `{r.name}` ({eco}, {r.source}) is not registered on "
                    f"{'PyPI' if eco == PYPI else 'npm'}. Use a registered name or install "
                    f"from a local path. A name that is not registered can be claimed by anyone."
                )
            for adv in res["mal"]:
                report.findings.append(
                    f"{r.path}:{r.line}: `{r.name}` ({eco}) has a malicious-package advisory "
                    f"({adv}). Remove it or replace it with a trusted package."
                )
        for desc in res["mal_partial"]:
            report.warnings.append(
                f"`{by_name[key][0].name}` ({eco}): specific releases are flagged malicious, "
                f"{desc}. Make sure no pin or lock file resolves to them."
            )
        for err in res["errors"]:
            report.warnings.append(f"`{by_name[key][0].name}` ({eco}): {err}")
    return report


def format_report(report: Report) -> str:
    lines = [f"Package reference check: {report.checked} registry name(s) checked."]
    if report.findings:
        lines += ["", "Findings:"] + [f"  - {f}" for f in report.findings]
    if report.warnings:
        lines += ["", "Warnings (not failing the run):"] + [f"  - {w}" for w in report.warnings]
    if not report.findings:
        lines += ["", "No findings."]
    return "\n".join(lines) + "\n"


def _annotation(kind: str, message: str) -> str:
    m = re.match(r"^([^:]+):(\d+): (.*)$", message, re.S)
    esc = lambda s: s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")  # noqa: E731
    if m:
        return f"::{kind} file={m.group(1)},line={m.group(2)}::{esc(m.group(3))}"
    return f"::{kind}::{esc(message)}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=".", help="repository root (default: current directory)")
    ap.add_argument("--changed-from", metavar="GIT_REF",
                    help="only scan files changed since this ref (for example origin/main)")
    ap.add_argument("--output", metavar="FILE", help="also write the report to this file")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    only = changed_files(root, args.changed_from) if args.changed_from else None
    report = run(root, only)
    text = format_report(report)
    sys.stdout.write(text)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for f in report.findings:
            print(_annotation("error", f))
        for w in report.warnings:
            print(_annotation("warning", w))
    return 1 if report.findings else 0


if __name__ == "__main__":
    sys.exit(main())
