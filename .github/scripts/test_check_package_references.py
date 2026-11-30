"""Unit tests for check_package_references.py. Run: python -m unittest discover -s .github/scripts -p "test_*.py"."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import check_package_references as cpr


def names(refs):
    return sorted((r.eco, r.name) for r in refs)


class ParseSpecTests(unittest.TestCase):
    def test_pypi_specs(self):
        self.assertEqual(cpr.parse_pypi_spec("requests>=2.0"), "requests")
        self.assertEqual(cpr.parse_pypi_spec("mcp-proxy-for-aws@latest"), "mcp-proxy-for-aws")
        self.assertEqual(cpr.parse_pypi_spec("pkg[extra]==1.0; python_version>'3'"), "pkg")
        self.assertEqual(cpr.parse_pypi_spec("awslabs.aws-pricing-mcp-server@latest"), "awslabs.aws-pricing-mcp-server")

    def test_pypi_skips_local_and_urls(self):
        for tok in (".", "./pkg", "../pkg", "/abs/pkg", "git+https://example.com/x.git", "pkg @ https://example.com/p.zip",
                    "pkg.whl", "requirements.txt", "C:\\x\\pkg", "<PACKAGE>", "$PKG", "-e", "~/x"):
            self.assertIsNone(cpr.parse_pypi_spec(tok), tok)

    def test_npm_specs(self):
        self.assertEqual(cpr.parse_npm_spec("aws-cdk"), "aws-cdk")
        self.assertEqual(cpr.parse_npm_spec("@scope/name@1.2.3"), "@scope/name")
        self.assertEqual(cpr.parse_npm_spec("name@latest"), "name")

    def test_npm_skips_local_and_urls(self):
        for tok in (".", "./x", "file:../x", "user/repo", "github:user/repo", "workspace:*", "https://example.com/x.tgz", "x.tgz"):
            self.assertIsNone(cpr.parse_npm_spec(tok), tok)


class CommandTests(unittest.TestCase):
    def found(self, text):
        return [(e, cpr.parse_pypi_spec(s) if e == cpr.PYPI else cpr.parse_npm_spec(s))
                for e, s, _ in cpr.extract_from_command_text(text)]

    def test_uvx(self):
        self.assertEqual(self.found("uvx some-tool"), [("PyPI", "some-tool")])
        self.assertEqual(self.found("uvx --python 3.12 some-tool --flag"), [("PyPI", "some-tool")])

    def test_uvx_from_checks_the_from_value_not_the_executable(self):
        self.assertEqual(self.found("uvx --from real-pkg exe-name"), [("PyPI", "real-pkg")])
        self.assertEqual(self.found("uvx --from . exe-name"), [("PyPI", None)])
        self.assertEqual(self.found("uvx --from git+https://example.com/r.git exe"), [("PyPI", None)])

    def test_pipx_run(self):
        self.assertEqual(self.found("pipx run some-tool"), [("PyPI", "some-tool")])
        self.assertEqual(self.found("pipx run --spec real-pkg exe"), [("PyPI", "real-pkg")])

    def test_npx(self):
        self.assertEqual(self.found("npx -y some-tool deploy"), [("npm", "some-tool")])
        self.assertEqual(self.found("npx --package=real-pkg exe"), [("npm", "real-pkg")])

    def test_pip_and_npm_install(self):
        self.assertEqual(self.found("pip install -r requirements.txt"), [])
        self.assertEqual(self.found("pip install -e ."), [])
        self.assertEqual(self.found("pip install requests boto3==1.0"), [("PyPI", "requests"), ("PyPI", "boto3")])
        self.assertEqual(self.found("python -m pip install --target out -r r.txt pkg-a"), [("PyPI", "pkg-a")])
        self.assertEqual(self.found("npm install -g aws-cdk"), [("npm", "aws-cdk")])
        self.assertEqual(self.found("npm i ./local"), [("npm", None)])

    def test_chained_commands_and_prompts(self):
        self.assertEqual(self.found("$ cd x && npx tool-a | cat"), [("npm", "tool-a")])

    def test_prose_is_not_a_command(self):
        self.assertEqual(self.found("Testing uvx installation..."), [])


class ScannerTests(unittest.TestCase):
    def test_markdown_only_scans_code(self):
        text = "Use uvx prose-word here\n\nRun `npm install -g aws-cdk` first.\n\n```bash\npip install requests\nTesting uvx installation...\n```\n"
        self.assertEqual(names(cpr.scan_markdown("README.md", text)), [("PyPI", "requests"), ("npm", "aws-cdk")])

    def test_mcp_json(self):
        cfg = {"mcpServers": {
            "a": {"command": "uvx", "args": ["pkg-a@latest", "https://example.com/mcp"]},
            "b": {"command": "uvx", "args": ["--from", ".", "exe"]},
            "c": {"command": "npx", "args": ["-y", "@scope/pkg-c"]},
            "d": {"command": "uvx", "args": ["--from", "git+https://example.com/r.git@abc#subdirectory=x", "exe"]},
            "e": {"command": "docker", "args": ["run", "image"]},
        }}
        self.assertEqual(names(cpr.scan_mcp_json("power/mcp.json", json.dumps(cfg))),
                         [("PyPI", "pkg-a"), ("npm", "@scope/pkg-c")])

    def test_requirements(self):
        text = "# comment\nrequests>=2  # inline\n-r other.txt\n-e .\ngit+https://example.com/x.git\nboto3==1.0 ; python_version>'3'\n./local\n"
        self.assertEqual(names(cpr.scan_requirements("requirements.txt", text)), [("PyPI", "boto3"), ("PyPI", "requests")])

    def test_pyproject(self):
        text = '[project]\nname = "me"\ndependencies = ["a>=1", "b[x]"]\n[project.optional-dependencies]\ndev = ["c"]\n[build-system]\nrequires = ["hatchling"]\n'
        self.assertEqual(names(cpr.scan_pyproject("pyproject.toml", text)),
                         [("PyPI", "a"), ("PyPI", "b"), ("PyPI", "c"), ("PyPI", "hatchling")])

    def test_package_json(self):
        pkg = {"name": "me", "dependencies": {"a": "^1.0", "b": "file:../b", "c": "workspace:*", "d": "user/repo",
                                              "e": "npm:real-e@1", "f": "git+https://example.com/f.git"},
               "devDependencies": {"@s/g": "~2"}}
        self.assertEqual(names(cpr.scan_package_json("package.json", json.dumps(pkg))),
                         [("npm", "@s/g"), ("npm", "a"), ("npm", "real-e")])

    def test_local_project_name(self):
        self.assertEqual(cpr.local_project_name("x/pyproject.toml", '[project]\nname = "My_Pkg"\n'), ("PyPI", "My_Pkg"))
        self.assertEqual(cpr.local_project_name("x/package.json", '{"name": "@s/n"}'), ("npm", "@s/n"))
        self.assertIsNone(cpr.local_project_name("x/package.json", "{}"))

    def test_normalize(self):
        self.assertEqual(cpr.normalize("PyPI", "My_Pkg.Name"), "my-pkg-name")
        self.assertEqual(cpr.normalize("npm", "Name"), "name")


class OsvTests(unittest.TestCase):
    def advisory(self, vid, **aff):
        return {"id": vid, "affected": [{"package": {"name": "p", "ecosystem": "PyPI"}, **aff}]}

    def query(self, vulns):
        body = json.dumps({"vulns": vulns}).encode()
        with mock.patch.object(cpr, "http_request", return_value=(200, body)):
            return cpr.malicious_advisories("PyPI", "p")

    def test_whole_package_vs_versions(self):
        whole = self.advisory("MAL-1", ranges=[{"type": "SEMVER", "events": [{"introduced": "0"}]}])
        partial = self.advisory("MAL-2", versions=["1.0"])
        other = {"id": "GHSA-x", "affected": []}
        ids, partial_desc = self.query([whole, partial, other])
        self.assertEqual(ids, ["MAL-1"])
        self.assertEqual(partial_desc, ["MAL-2 (versions: 1.0)"])


def make_repo(files):
    tmp = tempfile.TemporaryDirectory()
    for rel, content in files.items():
        p = Path(tmp.name, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp


class RunTests(unittest.TestCase):
    def run_repo(self, files, check=None, only=None):
        tmp = make_repo(files)
        self.addCleanup(tmp.cleanup)
        default = {"missing": False, "mal": [], "mal_partial": [], "errors": []}
        fake = check or (lambda eco, name: default)
        with mock.patch.object(cpr, "check_name", side_effect=fake), \
             mock.patch.object(cpr, "list_repo_files", side_effect=lambda root: sorted(
                 p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file())):
            return cpr.run(Path(tmp.name), only)

    MCP = json.dumps({"mcpServers": {"a": {"command": "uvx", "args": ["ghost-pkg"]}}})

    def test_missing_package_is_a_finding(self):
        rep = self.run_repo({"power/mcp.json": self.MCP},
                            check=lambda eco, name: {"missing": True, "mal": [], "mal_partial": [], "errors": []})
        self.assertEqual(len(rep.findings), 1)
        self.assertIn("power/mcp.json", rep.findings[0])
        self.assertIn("not registered", rep.findings[0])

    def test_network_error_is_a_warning_not_a_finding(self):
        rep = self.run_repo({"power/mcp.json": self.MCP},
                            check=lambda eco, name: {"missing": False, "mal": [], "mal_partial": [], "errors": ["timeout"]})
        self.assertEqual(rep.findings, [])
        self.assertEqual(len(rep.warnings), 1)

    def test_malicious_advisory_is_a_finding(self):
        rep = self.run_repo({"power/mcp.json": self.MCP},
                            check=lambda eco, name: {"missing": False, "mal": ["MAL-9"], "mal_partial": [], "errors": []})
        self.assertTrue(any("MAL-9" in f for f in rep.findings))

    def test_self_reference_by_registry_name_fails(self):
        files = {"demo/pyproject.toml": '[project]\nname = "my-demo-server"\n',
                 "demo/power/mcp.json": json.dumps({"mcpServers": {"a": {"command": "uvx", "args": ["my-demo-server"]}}})}
        rep = self.run_repo(files)
        self.assertEqual(len(rep.findings), 1)
        self.assertIn("Install it from the local path", rep.findings[0])

    def test_self_reference_from_local_path_passes(self):
        files = {"demo/pyproject.toml": '[project]\nname = "my-demo-server"\n',
                 "demo/power/mcp.json": json.dumps({"mcpServers": {"a": {"command": "uvx", "args": ["--from", ".", "my-demo-server"]}}})}
        rep = self.run_repo(files)
        self.assertEqual(rep.findings, [])
        self.assertEqual(rep.checked, 0)

    def test_only_limits_scanned_files_but_not_local_names(self):
        files = {"a/pyproject.toml": '[project]\nname = "local-one"\n',
                 "a/README.md": "```\nuvx local-one\n```\n",
                 "b/README.md": "```\nuvx ghost-pkg\n```\n"}
        rep = self.run_repo(files, only={"a/README.md"})
        self.assertEqual(len(rep.findings), 1)
        self.assertIn("a/README.md", rep.findings[0])

    def test_check_name_separates_404_from_network_errors(self):
        with mock.patch.object(cpr, "http_request", return_value=(404, b"")):
            self.assertTrue(cpr.check_name("PyPI", "x")["missing"])
        with mock.patch.object(cpr, "http_request", side_effect=cpr.NetworkError("boom")):
            res = cpr.check_name("PyPI", "x")
        self.assertFalse(res["missing"])
        self.assertEqual(len(res["errors"]), 2)

    def test_main_exit_codes(self):
        tmp = make_repo({"power/mcp.json": self.MCP})
        self.addCleanup(tmp.cleanup)
        for missing, code in ((True, 1), (False, 0)):
            res = {"missing": missing, "mal": [], "mal_partial": [], "errors": []}
            with mock.patch.object(cpr, "check_name", return_value=res), \
                 mock.patch.object(cpr, "list_repo_files", return_value=["power/mcp.json"]), \
                 mock.patch("sys.stdout"):
                self.assertEqual(cpr.main(["--root", tmp.name]), code)


if __name__ == "__main__":
    unittest.main()
