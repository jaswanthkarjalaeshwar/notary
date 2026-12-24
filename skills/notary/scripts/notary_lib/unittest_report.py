"""Runs Python's unittest like ``python -m unittest`` and writes every test outcome to a file notary chose.

notary starts this file as a separate process in place of ``-m unittest``. Console text can be printed by any code
under test; this file is written only after the whole run has finished, so a process that ends early leaves none.
It must stay importable by old interpreters because it runs under the Python that the repository's tests use.
"""
import os
import sys
import unittest


def _clean(text):
    return "".join(c if c in "\t\n" or ord(c) >= 32 else "?" for c in str(text))


def _attr(text):
    out = _clean(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    return out.replace("\n", " ")


class RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super(RecordingResult, self).__init__(*args, **kwargs)
        self.outcomes = {}
        self.order = []

    def _set(self, test, outcome, overwrite=True):
        key = test.id()
        if key not in self.outcomes:
            self.order.append(key)
            self.outcomes[key] = outcome
        elif overwrite and self.outcomes[key] == "passed":
            self.outcomes[key] = outcome

    def addSuccess(self, test):
        super(RecordingResult, self).addSuccess(test)
        self._set(test, "passed", overwrite=False)

    def addFailure(self, test, err):
        super(RecordingResult, self).addFailure(test, err)
        self._set(test, "failure")

    def addError(self, test, err):
        super(RecordingResult, self).addError(test, err)
        self._set(test, "error")

    def addSkip(self, test, reason):
        super(RecordingResult, self).addSkip(test, reason)
        self._set(test, "skipped")

    def addExpectedFailure(self, test, err):
        super(RecordingResult, self).addExpectedFailure(test, err)
        self._set(test, "skipped")

    def addUnexpectedSuccess(self, test):
        super(RecordingResult, self).addUnexpectedSuccess(test)
        self._set(test, "failure")

    def addSubTest(self, test, subtest, err):
        super(RecordingResult, self).addSubTest(test, subtest, err)
        if err is not None:
            self._set(test, "failure" if issubclass(err[0], test.failureException) else "error")


class RecordingRunner(unittest.TextTestRunner):
    resultclass = RecordingResult


def _write(path, result):
    count = {"passed": 0, "failure": 0, "error": 0, "skipped": 0}
    cases = []
    for key in result.order:
        outcome = result.outcomes[key]
        count[outcome] += 1
        owner, _, name = key.rpartition(".")
        body = "" if outcome == "passed" else "<%s/>" % outcome
        cases.append('<testcase classname="%s" name="%s">%s</testcase>' % (_attr(owner), _attr(name), body))
    head = '<?xml version="1.0" encoding="utf-8"?>\n<testsuite name="unittest" tests="%d" failures="%d" errors="%d" skipped="%d">\n'
    text = head % (len(result.order), count["failure"], count["error"], count["skipped"]) + "\n".join(cases) + "\n</testsuite>\n"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(handle, text.encode("utf-8", "replace"))
    finally:
        os.close(handle)


def main():
    path = sys.argv[1]
    sys.argv[:] = ["python -m unittest"] + sys.argv[2:]
    sys.path[0] = os.getcwd()  # what ``python -m`` does; this file's own folder must not be importable by the tests
    program = unittest.main(module=None, argv=sys.argv, testRunner=RecordingRunner, exit=False)
    result = program.result
    _write(path, result)
    if result.testsRun == 0 and not result.skipped and sys.version_info >= (3, 12):
        return 5
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
