"""Ordinary acceptance criteria must not turn correct work into FAILED.

Names in backticks are often builtins, standard-library calls, declared dependencies, literals,
HTTP terms, JSON fields, CLI flags, SQL columns, UI labels or environment variables. A missing name
may fail an item only when the text asserts that this repository defines it.
"""

import os
import unittest

from tests.helpers import HAVE_GIT, NotaryTestCase, entry, fixture_build

APP = {
    "requirements.txt": "requests==2.32.0\n",
    "app/__init__.py": "",
    "app/discounts.py": '''DISCOUNTS = {"SAVE10": 10, "SAVE20": 20}


def apply_discount(total, code):
    """Apply a discount code; codes are case sensitive."""
    if code not in DISCOUNTS:
        raise ValueError("unknown discount code")
    return round(total * (100 - DISCOUNTS[code]) / 100, 2)
''',
    "app/config.py": '''import json
import os


def load_settings(path):
    with open(path, encoding="utf-8") as handle:
        return json.loads(handle.read())


def database_url():
    return os.environ.get("DATABASE_URL", "sqlite:///app.db")
''',
    "app/status.py": '''def is_active(record):
    return record.get("status") == "active"
''',
    "app/users.py": '''from http import HTTPStatus


def get_user(users, user_id):
    if user_id not in users:
        return {"error": "not found"}, HTTPStatus.NOT_FOUND
    user = users[user_id]
    return {"user_id": user_id, "email": user["email"], "created_at": user["created_at"]}, HTTPStatus.OK


def create_user(payload):
    if "email" not in payload:
        return {"error": "email is required"}, 422
    return {"user_id": 1, "email": payload["email"]}, 201


def list_users(users):
    return sorted(users.values(), key=lambda user: user["created_at"])
''',
    "app/cli.py": '''import argparse


def build_parser():
    parser = argparse.ArgumentParser(prog="report")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--output", default="report.csv")
    return parser
''',
    "app/clock.py": '''from datetime import datetime, timezone


def now_utc():
    return datetime.now(timezone.utc)


def timestamp():
    return now_utc().isoformat()
''',
    "app/remote.py": '''import requests


def fetch_status(url):
    response = requests.get(url, timeout=5)
    return response.status_code
''',
    "migrations/001_users.sql": "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, "
                                "created_at TIMESTAMP NOT NULL);\n",
    "web/src/Checkout.jsx": '''export function CheckoutButton({ onPay }) {
  return <button onClick={onPay}>Pay now</button>;
}
''',
    "web/src/format.js": '''export function formatPrice(cents) {
  return (cents / 100).toFixed(2);
}

export function parseAmount(text) {
  const value = Number.parseFloat(text);
  if (Number.isNaN(value)) {
    throw new TypeError("not a number");
  }
  return value;
}
''',
}

CRITERIA = """# Acceptance criteria

- AC-1: An unknown discount code raises `ValueError`.
- AC-2: The discounted total is returned as a `float` rounded with `round` to two decimals.
- AC-3: Settings are loaded with `json.loads` from the standard library.
- AC-4: `true` is returned when `status` is `active`.
- AC-5: A missing user returns HTTP `404`.
- AC-6: A successful lookup returns `200 OK` with `user_id`, `email` and `created_at` in the JSON body.
- AC-7: Creating a user without `email` returns `422`.
- AC-8: A created user returns status `201`.
- AC-9: The CLI accepts a `--verbose` flag.
- AC-10: The CLI writes to `report.csv` unless `--output` is given.
- AC-11: The `users.email` column is `UNIQUE` and `NOT NULL`.
- AC-12: Timestamps are stored in UTC using `datetime.now(timezone.utc)`.
- AC-13: The checkout button is labelled `Pay now`.
- AC-14: Prices are formatted with `toFixed(2)`.
- AC-15: Invalid amounts throw a `TypeError`.
- AC-16: Amounts are parsed with `Number.parseFloat`.
- AC-17: The database location comes from the `DATABASE_URL` environment variable.
- AC-18: Calls to the status service use `requests.get` with a 5 second timeout.
- AC-19: The status check returns the HTTP `status_code`.
- AC-20: Discount codes are case sensitive, so `save10` is rejected.
- AC-21: Error responses include an `error` field.
- AC-22: The `SAVE20` code takes 20 percent off.
- AC-23: Lookups of an unknown `user_id` never raise `KeyError`.
- AC-24: `None` is never returned from `apply_discount`.
- AC-25: The parser is built with `argparse.ArgumentParser`.
- AC-26: Users are listed with `sorted` by `created_at`.
- AC-27: Amount parsing rejects `NaN` input.
- AC-28: Timestamps are serialized with `isoformat()`.
- AC-29: The `Pay now` button calls `onPay` when clicked.
- AC-30: Lookups return `HTTPStatus.NOT_FOUND` for unknown users.
- AC-32: Applying a discount takes under `50 ms` for 1000 orders.
- AC-33: The status page loads within 2 seconds on a cold start.
"""

CORRECT_CLAIMS = """- Implemented `apply_discount` in `app/discounts.py`; it raises `ValueError` for unknown codes
- Added the `--verbose` flag to the report CLI
- Added the `user_id` field to the user response
- Used `json.loads` to read the settings file
- The button now shows `Pay now` and calls `onPay`
"""

MISSING_CLAIMS = """- Implemented `send_receipt_email()` in `app/notify.py`
- Added `refund_order(order_id, amount)` to `app/orders.py`
- Renamed `apply_discount` to `apply_promo`
"""

MISSING_CRITERIA = "- AC-31: `apply_coupon(total, code)` in `app/discounts.py` rejects expired coupons.\n"


class OrdinaryCriteria(NotaryTestCase):
    def _repo(self):
        repo = os.path.join(self.tmp, "shop")
        for rel, text in APP.items():
            self.write(rel, text, base=repo)
        return repo

    def test_correct_work_is_never_failed_by_ordinary_names(self):
        repo = self._repo()
        criteria = self.write("criteria.md", CRITERIA)
        summary = self.write("summary.md", CORRECT_CLAIMS)
        _, report, _ = self.run_cli("verify", "--repo", repo, "--criteria", criteria, "--summary", summary,
                                    "--deterministic", expect=0)
        criteria_entries = [e for e in report["ledger"] if e["source"] == "criteria"]
        self.assertEqual(len(criteria_entries), 32)
        failed = [(e["label"], e["rule"], e["uncertainty"][:1]) for e in report["ledger"] if e["status"] == "failed"]
        self.assertEqual(failed, [])
        high = [(f["kind"], f["title"]) for f in report["findings"] if f["severity"] in ("high", "critical")]
        self.assertEqual(high, [])
        self.assertNotIn("missing_claimed_implementation", {f["kind"] for f in report["findings"]})

    def test_unlinkable_items_are_untested_with_a_reason(self):
        repo = self._repo()
        criteria = self.write("criteria.md", "- AC-1: An unknown currency raises `LookupError`.\n")
        _, report, _ = self.run_cli("verify", "--repo", repo, "--criteria", criteria, "--deterministic", expect=0)
        item = entry(report, "AC-1")
        self.assertEqual(item["status"], "untested")
        self.assertTrue(any("could be linked" in u for u in item["uncertainty"]), item["uncertainty"])

    def test_truly_missing_definitions_still_fail(self):
        repo = self._repo()
        summary = self.write("summary.md", MISSING_CLAIMS)
        criteria = self.write("criteria.md", MISSING_CRITERIA)
        _, report, _ = self.run_cli("verify", "--repo", repo, "--summary", summary, "--criteria", criteria,
                                    "--deterministic", expect=0)
        for label in ("S1", "S2", "S3", "AC-31"):
            self.assertEqual((entry(report, label)["status"], entry(report, label)["rule"]), ("failed", "I1"), label)
        self.assertIn("missing_claimed_implementation", {f["kind"] for f in report["findings"]})

    @unittest.skipUnless(HAVE_GIT, "git is required")
    def test_changed_code_that_uses_the_name_is_trace_evidence(self):
        repo = self._repo()
        base_discounts = APP["app/discounts.py"].replace('''    if code not in DISCOUNTS:
        raise ValueError("unknown discount code")
''', "")
        self.write("app/discounts.py", base_discounts, base=repo)
        fixture_build.git(repo, "init", "-q")
        fixture_build.git(repo, "add", "-A")
        fixture_build.git(repo, "commit", "-q", "-m", "base")
        self.write("app/discounts.py", APP["app/discounts.py"], base=repo)
        criteria = self.write("criteria.md", "- AC-1: An unknown discount code raises `ValueError`.\n")
        _, report, _ = self.run_cli("verify", "--repo", repo, "--criteria", criteria, "--base", "HEAD",
                                    "--deterministic", expect=0)
        item = entry(report, "AC-1")
        self.assertNotEqual(item["status"], "failed")
        self.assertTrue(any(i["via"] == "usage_trace" and i["symbol"] == "apply_discount" for i in item["implementation"]),
                        item["implementation"])
        summaries = [e["summary"] for e in report["evidence"] if e["id"] in item["evidence"]]
        self.assertTrue(any("ValueError" in s and "app/discounts.py" in s for s in summaries), summaries)


if __name__ == "__main__":
    unittest.main()
