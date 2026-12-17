"""The skill folder works on its own, copied to a path with spaces and non-ASCII characters."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.helpers import SKILL


class StandaloneInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="notary standalone é中 ")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.skill = os.path.join(self.tmp, "skills dir", "notary")
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__"))

    def run_notary(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run([sys.executable, "-I", os.path.join(self.skill, "scripts", "notary.py")] + list(args),
                                capture_output=True, env=env, cwd=self.tmp, shell=False, timeout=120)
        return result.returncode, result.stdout.decode("utf-8", "replace"), result.stderr.decode("utf-8", "replace")

    def test_copy_contains_no_tests_or_fixtures(self):
        for dirpath, dirnames, filenames in os.walk(self.skill):
            for name in dirnames + filenames:
                self.assertNotIn(name.lower(), ("tests", "fixtures", "evals"))

    def test_runs_from_isolated_copy(self):
        code, out, err = self.run_notary("capabilities")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["tool"]["name"], "notary")
        repo = os.path.join(self.tmp, "my repo ü")
        os.makedirs(os.path.join(repo, "pkg"))
        with open(os.path.join(repo, "pkg", "mödule.py"), "w", encoding="utf-8") as handle:
            handle.write("def greet(name):\n    return 'hi ' + name\n")
        criteria = os.path.join(self.tmp, "criteria é.md")
        with open(criteria, "w", encoding="utf-8") as handle:
            handle.write("- AC-1: `greet()` MUST greet by name.\n")
        out_json = os.path.join(self.tmp, "out dir", "report.json")
        code, out, err = self.run_notary("verify", "--repo", repo, "--criteria", criteria, "--json-out", out_json)
        self.assertEqual(code, 0, err)
        self.assertIn("notary verification report", out)
        with open(out_json, encoding="utf-8") as handle:
            report = json.load(handle)
        self.assertEqual(report["ledger"][0]["implementation"][0]["path"], "pkg/mödule.py")
        self.assertEqual(report["ledger"][0]["status"], "partially_verified")


if __name__ == "__main__":
    unittest.main()
