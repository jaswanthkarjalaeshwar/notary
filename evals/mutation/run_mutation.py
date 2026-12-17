"""Mutation evaluation: controlled defects must change notary's verdicts.

Each mutation edits a materialized copy of the "delivered" scenario and
checks that notary detects it:

1. trivial_assertion: replace the meaningful discount assertion with
   assertTrue(True). Expect a test_integrity finding, the implementation
   claim to drop from verified (I6) to partially_verified (dynamic run),
   and the "tests added" claim to drop from A2 to A3 (static run).
2. placeholder_body: replace apply_discount's body with `pass`.
   Expect the claim to fail (I2).
3. skip_test: mark the discount test as skipped. Expect a skipped_test finding
   and no verified implementation claim.
4. delete_function: remove apply_discount. Expect the claim to fail (I1).

Usage: python evals/mutation/run_mutation.py   (exit 0 when every mutation is detected)
The test suite imports run_all() and asserts every mutation is detected.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "skills", "notary", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "fixtures"))

from notary_lib import cli  # noqa: E402

import build  # noqa: E402

MEANINGFUL = "self.assertEqual(apply_discount(200, 10), 180.0)"


def _python_command(module):
    exe = sys.executable.replace("\\", "/")
    exe = "'%s'" % exe if " " in exe else exe
    return "%s -m unittest -v %s" % (exe, module)


def _verify(sc, dynamic):
    argv = ["verify", "--repo", sc["repo"], "--criteria", sc["criteria"], "--summary", sc["summary"],
            "--base", "HEAD", "--deterministic", "--format", "json"]
    if dynamic:
        argv += ["--allow-exec", "--accept-host-execution", "--command", _python_command("tests.test_pricing")]
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        cli.main(argv)
    return json.loads(out.getvalue())


def _entry(report, label):
    return next(e for e in report["ledger"] if e["label"] == label)


def _edit(path, old, new):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if old not in text:
        raise RuntimeError("mutation anchor not found in %s" % path)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text.replace(old, new, 1))


def _fresh(tmp, name):
    target = os.path.join(tmp, name)
    os.makedirs(target)
    return build.materialize("delivered", target)


def run_all():
    tmp = tempfile.mkdtemp(prefix="notary-mutation-")
    results = []
    try:
        baseline_dyn = _verify(_fresh(tmp, "baseline_dyn"), True)
        baseline_static = _verify(_fresh(tmp, "baseline_static"), False)
        base_impl = _entry(baseline_dyn, "S1")["status"]
        base_added = _entry(baseline_static, "S2")["rule"]
        results.append({"mutation": "baseline", "detected": base_impl == "verified" and base_added == "A2",
                        "detail": "baseline S1=%s, S2 rule=%s" % (base_impl, base_added)})

        sc = _fresh(tmp, "trivial_dyn")
        _edit(os.path.join(sc["repo"], "tests", "test_pricing.py"), MEANINGFUL, "self.assertTrue(True)")
        dyn = _verify(sc, True)
        static = _verify(sc, False)
        kinds = {f["kind"] for f in dyn["findings"]}
        detected = ("trivial_assertion" in kinds and _entry(dyn, "S1")["status"] == "partially_verified"
                    and _entry(static, "S2")["rule"] == "A3")
        results.append({"mutation": "trivial_assertion", "detected": detected,
                        "detail": "S1 %s -> %s; S2 %s -> %s; findings %s" % (
                            base_impl, _entry(dyn, "S1")["status"], base_added, _entry(static, "S2")["rule"],
                            sorted(kinds & {"trivial_assertion", "no_assertions"}))})

        sc = _fresh(tmp, "placeholder")
        _edit(os.path.join(sc["repo"], "shop", "pricing.py"),
              '''    if not 0 <= percent <= 100:
        raise ValueError("percent out of range")
    return round(total * (100 - percent) / 100, 2)''', "    pass")
        report = _verify(sc, False)
        results.append({"mutation": "placeholder_body", "detected": _entry(report, "S1")["rule"] == "I2",
                        "detail": "S1 rule %s" % _entry(report, "S1")["rule"]})

        sc = _fresh(tmp, "skip")
        _edit(os.path.join(sc["repo"], "tests", "test_pricing.py"), "    def test_apply_discount_reduces_total",
              "    @unittest.skip('later')\n    def test_apply_discount_reduces_total")
        report = _verify(sc, True)
        kinds = {f["kind"] for f in report["findings"]}
        results.append({"mutation": "skip_test", "detected": "skipped_test" in kinds and _entry(report, "S1")["status"] != "verified"
                        or ("skipped_test" in kinds and _entry(report, "AC-2")["status"] == "verified" and False),
                        "detail": "S1 %s; findings %s" % (_entry(report, "S1")["status"], sorted(kinds & {"skipped_test"}))})

        sc = _fresh(tmp, "delete")
        path = os.path.join(sc["repo"], "shop", "pricing.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text[: text.index("def apply_discount")])
        report = _verify(sc, False)
        results.append({"mutation": "delete_function", "detected": _entry(report, "S1")["rule"] == "I1",
                        "detail": "S1 rule %s" % _entry(report, "S1")["rule"]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return results


if __name__ == "__main__":
    outcome = run_all()
    for item in outcome:
        print("%-18s %s  %s" % (item["mutation"], "DETECTED" if item["detected"] else "MISSED", item["detail"]))
    sys.exit(0 if all(item["detected"] for item in outcome) else 1)
