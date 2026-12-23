"""Who controls the tests: provenance of test and test harness files.

Test code written or changed by the party whose work is under review can
make a failing implementation look like it passes (assertion overrides,
reporting hooks, fake transcripts). So results only count as independent
when every test file in the run and every harness file is either identical
to the base revision (``--base``, computed by notary from git objects) or
vouched for by the user (``--trusted-tests PATH``). Without a base revision
observed by notary, test provenance is unknown and treated as agent-controlled.
"""

from __future__ import annotations

import re

from .fsguard import safe_rel

HARNESS_NAMES = {
    "conftest.py", "pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml", "noxfile.py", "sitecustomize.py",
    "usercustomize.py", "package.json", ".mocharc.js", ".mocharc.cjs", ".mocharc.json", ".mocharc.yml",
    ".mocharc.yaml", "karma.conf.js", "babel.config.js", "babel.config.json", ".babelrc", "setup.py",
}
_HARNESS_RE = re.compile(
    r"(?:^|/)(?:jest|vitest|vite|playwright|cypress|ava)\.config\.[cm]?[jt]s$|(?:^|/)(?:jest|vitest)\.setup\.[cm]?[jt]sx?$"
    r"|(?:^|/)setupTests\.[cm]?[jt]sx?$|\.pth$", re.I)
STARTUP_HOOKS = re.compile(r"(?:^|/)(?:sitecustomize|usercustomize)\.py$|\.pth$", re.I)
_TEST_DIR = re.compile(r"(?:^|/)(?:tests?|testing|__tests__|spec|specs)/")


def is_harness(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if name in HARNESS_NAMES or _HARNESS_RE.search(rel):
        return True
    return name == "__init__.py" and bool(_TEST_DIR.search(rel))


class Provenance:
    def __init__(self, git, fs, diff_info, trusted=()):
        self.git = git
        self.fs = fs
        self.base = diff_info.get("base") if diff_info and diff_info.get("provenance") == "observed" else None
        self.base_entries = git.tree_entries(self.base) if (self.base and git is not None) else None
        self.trusted = [t for t in (safe_rel(p) for p in trusted) if t]
        self._cache = {}

    def vouched(self, rel: str) -> bool:
        return any(rel == t or rel.startswith(t.rstrip("/") + "/") for t in self.trusted)

    def status(self, rel: str) -> str:
        if rel in self._cache:
            return self._cache[rel]
        if self.vouched(rel):
            result = "vouched_by_user"
        elif self.base_entries is None:
            result = "unknown_no_base"
        elif rel not in self.base_entries:
            result = "added_in_review"
        else:
            sha = self.base_entries[rel]
            digest, _ = self.fs.blob_hash(rel, len(sha))
            if digest == sha:
                result = "unchanged_from_base"
            else:
                old = self.git.read_objects([sha], 8 * 1024 * 1024, 8 * 1024 * 1024).get(sha)
                new = self.fs.read(rel)
                same = old is not None and new is not None and old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n")
                result = "unchanged_from_base" if same else "changed_in_review"
        self._cache[rel] = result
        return result

    def agent_controlled(self, rel: str) -> bool:
        return self.status(rel) in ("unknown_no_base", "added_in_review", "changed_in_review")

    def describe(self):
        return {"base": self.base, "trusted_paths": list(self.trusted),
                "basis": "compared with the base revision" if self.base_entries is not None
                else "no base revision observed by notary; every test and harness file counts as agent-controlled"}
