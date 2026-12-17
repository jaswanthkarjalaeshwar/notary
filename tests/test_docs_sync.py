"""Shipped documentation stays in sync with the code it describes."""

import os
import re
import subprocess
import sys
import unittest

from tests.helpers import ROOT, SKILL
from notary_lib.ledger import RULES, RULE_STATUS


class DocsSync(unittest.TestCase):
    def test_every_rule_is_documented(self):
        with open(os.path.join(SKILL, "references", "status-rules.md"), encoding="utf-8") as handle:
            text = handle.read()
        documented = set(re.findall(r"^\| ([A-Z][0-9A-Z]{1,3}) \|", text, re.M))
        self.assertEqual(documented, set(RULES))
        self.assertEqual(set(RULE_STATUS), set(RULES))

    def test_skill_validates(self):
        result = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "validate_skill.py")],
                                capture_output=True, text=True, shell=False)
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
