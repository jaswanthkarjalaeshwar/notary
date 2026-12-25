"""CLI behaviour: commands, exit codes, determinism, outputs, JS/TS scans."""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest

from tests.helpers import HAVE_GIT, ROOT, SCRIPTS, NotaryTestCase, cli, finding_kinds
from notary_lib.schema import load as load_schema, validate


class CliCommands(NotaryTestCase):
    def test_version_help_and_usage_errors(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--version"]), 0)
        self.assertIn("notary 0.1.0", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main([]), 2)
        sc = self.scenario("delivered")
        code, _, err = self.run_cli("verify", "--repo", sc["repo"])
        self.assertEqual(code, 2)
        self.assertIn("at least one of --criteria", err)
        code, _, _ = self.run_cli("verify", "--repo", sc["repo"], "--criteria", sc["criteria"], "--repeat", "11")
        self.assertEqual(code, 2)

    def test_capabilities(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["capabilities"]), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["network"], "never used")
        self.assertEqual(data["execution"]["default"], "off")
        self.assertIn(data["mode"], ("standard", "restricted"))

    def test_extract_reports_claims(self):
        sc = self.scenario("requirements_edge_cases")
        _, report, _ = self.run_cli("extract", "--criteria", sc["criteria"], "--summary", sc["summary"], expect=0)
        self.assertEqual(report["execution"]["mode"], "restricted")
        self.assertEqual(report["summary"]["contradictions"], 2)
        types = {c["label"]: c["claim_type"] for c in report["claims"]}
        self.assertEqual(types["S1"], "integrated")
        self.assertEqual(types["S2"], "deployed")

    def test_deterministic_output_is_stable(self):
        sc = self.scenario("fabricated_summary")
        first = self.verify(sc)[1]
        second = self.verify(sc)[1]
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(first["run"]["started_at"], "1970-01-01T00:00:00Z")
        self.assertIsNone(first["resources"]["elapsed_ms"])

    @unittest.skipUnless(HAVE_GIT, "git required")
    def test_the_report_does_not_depend_on_the_order_of_sets(self):
        """Python orders sets by hashes that differ from one start to the next."""
        repo = os.path.join(self.tmp, "repo")
        tables = "".join("T%d = {'day': %d}\nL%d = T%d\n" % (n, n, n, n) for n in range(12))
        tests = "".join("def test_t%d():\n    assert late(L%d['day'] + 1, T%d)\n\n\n" % (n, n, (n + 1) % 12) for n in range(12))
        rules = "from shop.util import put, tune, last\n\n%s\n\ndef late(age, table):\n    return age > table['day']\n" % tables
        self.put(repo, {"shop/__init__.py": "", "tests/__init__.py": "", "shop/rules.py": rules, "tests/test_a.py": "from shop.rules import *\n\n\n" + tests,
                        "shop/util.py": "def last(table, day):\n    return table\n\n\ndef put(table, day):\n    last(table, day)\n\n\ndef tune(table, day):\n    put(table, day)\n"})
        self.git(repo, "init", "-q")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "base")
        calls = "".join("%s(%s%d, 48)\n" % (("put", "tune", "last")[n % 3], "TL"[n % 2], n) for n in range(12))
        self.put(repo, {"shop/rules.py": rules + "\n\n" + calls, "shop/util.py": "def last(table, day):\n    table['day'] = day\n\n\ndef put(table, day):\n    last(table, day)\n\n\n"
                                                                           "def tune(table, day):\n    put(table, day)\n"})
        criteria = self.write("criteria.md", "- [ ] AC-1: `late(age, table)` in `shop/rules.py` is true when the age is above the limit.\n")
        script = os.path.join(SCRIPTS, "notary.py")
        runs = [subprocess.Popen([sys.executable, "-B", script, "verify", "--repo", repo, "--criteria", criteria, "--deterministic", "--format", "json"], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env={**os.environ, "PYTHONHASHSEED": seed}) for seed in ("1", "2", "3")]
        reports = [run.communicate(timeout=120) for run in runs]
        self.assertEqual([run.returncode for run in runs], [0, 0, 0], reports[0][1])
        self.assertTrue(reports[0][0].strip().startswith(b"{"))
        self.assertEqual(reports[0][0], reports[1][0])
        self.assertEqual(reports[0][0], reports[2][0])

    @unittest.skipUnless(HAVE_GIT, "git required")
    def test_the_example_in_the_readme(self):
        """It is what the tool really prints for that fixture. A line that ends in three dots was cut there."""
        sc, out = self.scenario("fabricated_summary"), io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["verify", "--repo", sc["repo"], "--criteria", sc["criteria"], "--summary", sc["summary"], "--detail", "full",
                                       "--deterministic"]), 0)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            example = handle.read().partition("\n## Example\n")[2].split("```")[1].splitlines()[1:]
        self.assertTrue(any(line.startswith("#### S2") for line in example))
        printed = out.getvalue().splitlines()
        for line in filter(None, example):
            cut = line.endswith(" ...")
            self.assertTrue(any(shown.startswith(line[:-4]) if cut else shown == line for shown in printed), line)

    def test_markdown_outputs(self):
        sc = self.scenario("fabricated_summary")
        md = os.path.join(self.tmp, "report.md")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["verify", "--repo", sc["repo"], "--criteria", sc["criteria"], "--summary", sc["summary"],
                             "--detail", "full", "--md-out", md, "--deterministic"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("# notary verification report", text)
        self.assertIn("NOT READY", text)
        self.assertIn("### Entries", text)
        row = [line for line in text.splitlines() if line.startswith("| S2 |")][0]
        self.assertIn("`Added 'send_receipt_email()' in shop/notify.py", row)
        self.assertIn("| implemented | FAILED | I1 |", row)
        with open(md, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), text)

    def test_gate_compare_and_manifest(self):
        sc = self.scenario("fabricated_summary")
        ledger = os.path.join(self.tmp, "ledger.json")
        self.verify(sc, "--json-out", ledger)
        checked_manifest = os.path.join(self.tmp, "checked-manifest.json")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["manifest", "--ledger", ledger, "--json-out", checked_manifest]), 0)
        # A ledger that is not checked against its manifest and repository is untrusted input.
        code, report, _ = self.run_cli("gate", "--ledger", ledger)
        self.assertEqual((code, report["gate"]["decision"]), (1, "insufficient_evidence"))
        self.assertEqual(report["gate"]["unverified_decision"], "not_ready")
        verified = ["--manifest", checked_manifest, "--repo", sc["repo"]]
        code, report, _ = self.run_cli("gate", "--ledger", ledger, *verified)
        self.assertEqual((code, report["gate"]["decision"]), (1, "not_ready"))
        self.assertEqual(report["gate"]["policy"]["source"], "default")
        # A user policy that accepts failures still states its id and version.
        with open(os.path.join(os.path.dirname(cli.__file__), "..", "..", "assets", "policies", "default.json"),
                  encoding="utf-8") as handle:
            policy = json.load(handle)
        policy.update({"policy_id": "lenient", "version": "2.0.0"})
        policy["not_ready"]["statuses"] = []
        policy["not_ready"]["min_finding_severity"] = "critical"
        policy_path = self.write("lenient.json", json.dumps(policy))
        code, report, _ = self.run_cli("gate", "--ledger", ledger, "--policy", policy_path, *verified)
        self.assertEqual(report["gate"]["policy"]["id"], "lenient")
        self.assertNotEqual(report["gate"]["decision"], "not_ready")
        bad_policy = self.write("bad.json", json.dumps({"schema": "notary.policy"}))
        code, _, _ = self.run_cli("gate", "--ledger", ledger, "--policy", bad_policy)
        self.assertEqual(code, 2)

        manifest = os.path.join(self.tmp, "manifest.json")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["manifest", "--ledger", ledger, "--json-out", manifest, "--deterministic"]), 0)
            self.assertEqual(cli.main(["manifest", "--ledger", ledger, "--json-out", manifest]), 2)
        with open(manifest, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(validate(data, load_schema("manifest.schema.json")), [])
        self.assertEqual(data["repo_fingerprint"]["kind"], "git" if HAVE_GIT else "directory")
        self.assertTrue(all(a["sha256"] for a in data["artifacts"]))
        self.assertIn("verify", data["rerun"]["argv"])
        self.assertNotIn(self.tmp, json.dumps(data))  # no absolute local paths

        code, report, _ = self.run_cli("compare", "--baseline", ledger, "--current", ledger, expect=0)
        self.assertFalse(report["comparison"]["regression_detected"])
        self.assertFalse(report["comparison"]["baseline_stale"])

    @unittest.skipUnless(HAVE_GIT, "git is required")
    def test_compare_detects_regression_after_mutation(self):
        sc = self.scenario("delivered")
        before = os.path.join(self.tmp, "before.json")
        after = os.path.join(self.tmp, "after.json")
        self.verify(sc, "--base", "HEAD", "--json-out", before)
        path = os.path.join(sc["repo"], "shop", "pricing.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text[: text.index("def apply_discount")])
        _, current, _ = self.verify(sc, "--base", "HEAD", "--baseline", before, "--json-out", after)
        self.assertTrue(current["comparison"]["regression_detected"])
        self.assertIn("S1", [i["label"] for i in current["comparison"]["new_failures"]])
        code, report, _ = self.run_cli("compare", "--baseline", before, "--current", after)
        self.assertEqual(code, 1)
        self.assertTrue(report["comparison"]["baseline_stale"])

    def test_non_git_directory_works(self):
        sc = self.scenario("fabricated_summary", use_git=False)
        _, report, _ = self.verify(sc)
        self.assertEqual(report["scope"]["repository_kind"], "directory")
        self.assertEqual(report["repo_fingerprint"]["kind"], "directory")
        self.assertTrue(report["repo_fingerprint"]["content_sha256"])


class JsScans(NotaryTestCase):
    def _js_repo(self):
        repo = os.path.join(self.tmp, "web")
        files = {
            "package.json": json.dumps({"name": "web", "scripts": {"test": "jest --passWithNoTests || true"}}),
            "src/api/server.js": "const app = require('express')();\napp.get('/api/cart', (req, res) => res.json([]));\n",
            "src/cart.js": ("export function cartTotal(items) {\n  return items.reduce((s, i) => s + i.price, 0);\n}\n"
                            "export function refundOrder(order) {\n  throw new Error('not implemented');\n}\n"),
            "src/components/Banner.jsx": "export function Banner() {\n  return <div>Lorem ipsum dolor sit amet</div>;\n}\n",
            "src/App.jsx": ("import { cartTotal } from './cart';\nexport default function App() {\n"
                            "  fetch('/api/orders/' + 1);\n  fetch(`/api/cart`).catch(() => {});\n"
                            "  return <main>{cartTotal([])}</main>;\n}\n"),
            "src/index.js": "import App from './App';\nrender(App);\n",
            "test/cart.test.js": ("import { cartTotal } from '../src/cart';\n"
                                  "it.only('totals', () => { expect(cartTotal([{price: 2}])).toBe(2); });\n"
                                  "it('nothing', () => { expect(true).toBe(true); });\n"
                                  "xit('later', () => { expect(cartTotal([])).toBe(0); });\n"),
        }
        for rel, text in files.items():
            self.write(rel, text, base=repo)
        return repo

    def test_scan_tests_js(self):
        repo = self._js_repo()
        _, report, _ = self.run_cli("scan-tests", "--repo", repo, expect=0)
        kinds = finding_kinds(report)
        self.assertTrue({"focused_test", "trivial_assertion", "skipped_test", "ci_hides_failures"} <= kinds, kinds)

    def test_scan_completion_js(self):
        repo = self._js_repo()
        _, report, _ = self.run_cli("scan-completion", "--repo", repo, expect=0)
        kinds = finding_kinds(report)
        self.assertTrue({"placeholder", "unconnected_component", "missing_route", "lorem_ipsum", "empty_error_handler"} <= kinds,
                        kinds)
        routes = [f for f in report["findings"] if f["kind"] == "missing_route"]
        self.assertEqual([f["details"]["route"] for f in routes], ["/api/orders/"])


if __name__ == "__main__":
    unittest.main()
