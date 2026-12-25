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
    "conftest.py", "pytest.ini", "pytest.toml", ".pytest.ini", ".pytest.toml", "setup.cfg", "tox.ini", "pyproject.toml",
    "noxfile.py", "sitecustomize.py",
    "usercustomize.py", "package.json", ".mocharc.js", ".mocharc.cjs", ".mocharc.json", ".mocharc.yml",
    ".mocharc.yaml", "karma.conf.js", "babel.config.js", "babel.config.json", ".babelrc", "setup.py",
}
_HARNESS_RE = re.compile(
    r"(?:^|/)(?:jest|vitest|vite|playwright|cypress|ava)\.(?:config|workspace)\.(?:[cm]?[jt]s|json)$"
    r"|(?:^|/)(?:jest|vitest)\.setup\.[cm]?[jt]sx?$"
    r"|(?:^|/)setupTests\.[cm]?[jt]sx?$|\.pth$", re.I)
STARTUP_HOOKS = re.compile(r"(?:^|/)(?:sitecustomize|usercustomize)\.py$|\.pth$", re.I)
_TEST_DIR = re.compile(r"(?:^|/)(?:tests?|testing|__tests__|spec|specs)/")


def is_harness(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if name in HARNESS_NAMES or _HARNESS_RE.search(rel):
        return True
    return name == "__init__.py" and bool(_TEST_DIR.search(rel))


_TEST_DATA_DIR = re.compile(
    r"(?:^|/)(?:tests?|testing|__tests__|specs?|fixtures?|goldens?|snapshots?|__snapshots__|test[-_]?data|test[-_]?fixtures|"
    r"expected|approvals?|cassettes|baselines?)/", re.I)
_TEST_DATA_FILE = re.compile(r"\.(?:snap|ambr|golden|approved\.\w+|expected(?:\.\w+)?)$", re.I)


def is_test_data(rel: str) -> bool:
    """A file whose place or name says it holds test input or expected output."""
    return bool(_TEST_DATA_DIR.search(rel) or _TEST_DATA_FILE.search(rel))


# Statuses of files whose content the change under review decided, or whose origin notary could not observe.
CHANGED = ("unknown_no_base", "added_in_review", "changed_in_review", "removed_in_review", "not_in_git")
SHARED_CONFIG = {"pyproject.toml", "setup.cfg", "tox.ini", "package.json"}
_INI_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def test_sections(rel, text):
    """The parts of a shared configuration file that a test runner reads, as comparable text (None if unknown)."""
    name = rel.rsplit("/", 1)[-1]
    if name == "package.json":
        import json
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if not isinstance(data, dict):
            return None
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        picked = {k: data.get(k) for k in ("jest", "vitest", "mocha", "ava", "type", "main", "imports", "exports")}
        picked["scripts"] = {k: v for k, v in sorted(scripts.items()) if "test" in k.lower()}
        return json.dumps(picked, sort_keys=True)
    wanted = {"pyproject.toml": lambda sec: sec.startswith(("tool.pytest", "tool.coverage", "tool.tox")),
              "setup.cfg": lambda sec: sec.startswith(("tool:pytest", "coverage:")),
              "tox.ini": lambda sec: sec in ("pytest", "tox") or sec.startswith("testenv")}[name]
    out, keep = [], False
    for line in text.splitlines():
        m = _INI_SECTION.match(line)
        if m:
            keep = wanted(m.group(1).strip().strip('"'))
        if keep and line.strip() and not line.strip().startswith(("#", ";")):
            out.append(line.rstrip())
    return "\n".join(out)


class Provenance:
    def __init__(self, git, fs, diff_info, trusted=()):
        self.git = git
        self.fs = fs
        self.base = diff_info.get("base") if diff_info and diff_info.get("provenance") == "observed" else None
        self.base_entries = git.tree_entries(self.base) if (self.base and git is not None) else None
        self.trusted = [t for t in (safe_rel(p) for p in trusted) if t]
        self.removed_tests = []
        self.ignored = ()  # files git ignores that the index took in or knows about
        head = diff_info.get("head") if self.base else None
        self.head_entries = git.tree_entries(head) if head else None
        self._cache = {}

    def vouched(self, rel: str) -> bool:
        return any(rel == t or rel.startswith(t.rstrip("/") + "/") for t in self.trusted)

    def status(self, rel: str) -> str:
        if self.vouched(rel):
            return "vouched_by_user"
        return self.base_status(rel)

    def vouched_changed(self, rel: str) -> bool:
        """Vouched for by the caller although it changed since the base (or no base was observed)."""
        return self.vouched(rel) and self.base_status(rel) in CHANGED

    def vouch_summary(self, files):
        """For each --trusted-tests path: the repository files it covers and which of them changed since the base."""
        out = []
        for path in self.trusted:
            covered = sorted(f for f in files if f == path or f.startswith(path.rstrip("/") + "/"))
            changed = [f for f in covered if self.base_status(f) in CHANGED]
            out.append({"path": path, "files": covered[:200], "changed_since_base": changed[:200]})
        return out

    def base_status(self, rel: str) -> str:
        """Status relative to the base revision, ignoring --trusted-tests."""
        if rel in self._cache:
            return self._cache[rel]
        shared = rel.rsplit("/", 1)[-1] in SHARED_CONFIG
        if self.base_entries is None:
            result = "unknown_no_base"
        elif rel not in self.base_entries:
            result = "not_in_git" if rel in self.ignored else "added_in_review"
            if shared and self._same_sections(rel, "", None):
                result = "unchanged_test_sections"
        elif not self.fs.exists(rel):
            result = "removed_in_review"
            if shared and self._same_sections(rel, None, ""):
                result = "unchanged_test_sections"
        else:
            sha = self.base_entries[rel]
            digest, _ = self.fs.blob_hash(rel, len(sha))
            if digest == sha:
                result = "unchanged_from_base"
            else:
                old = self.git.read_objects([sha], 8 * 1024 * 1024, 8 * 1024 * 1024).get(sha)
                new = self.fs.read(rel)
                same = old is not None and new is not None and old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n")
                same = same or self.fs.holds_lfs(rel, old)
                result = "unchanged_from_base" if same else "changed_in_review"
                if not same and shared and old is not None and new is not None and self._same_sections(rel, None, None):
                    result = "unchanged_test_sections"
        self._cache[rel] = result
        return result

    def before_change(self, rel, diff, first, last):
        """The base revision holds lines ``first`` to ``last`` of this file just like that; False when notary cannot tell."""
        status = self.base_status(rel)
        fd = diff.get(rel) if diff is not None and status in ("changed_in_review", "unchanged_test_sections") else None
        return status == "unchanged_from_base" or bool(fd and not fd.binary and fd.status != "added" and not fd.touches(first, last))

    def _same_sections(self, rel, old, new):
        """Shared files: only the sections a test runner reads decide whether the harness changed."""
        empty = "{}" if rel.endswith(".json") else ""
        old = self.base_text(rel) if old is None else empty
        new = (self.fs.read_text(rel) if new is None else empty)
        sections = test_sections(rel, old) if new is not None else None
        return sections is not None and sections == test_sections(rel, new)

    def off_head(self, rels):
        """Files on disk that are not what the commit under review holds, when the caller named that commit."""
        if self.head_entries is None:
            return []
        out = []
        for rel in sorted(rels):
            sha = self.head_entries.get(rel)
            if sha is None or self.fs.blob_hash(rel, len(sha))[0] == sha:
                if sha is None and self.fs.exists(rel):
                    out.append(rel)
                continue
            old, new = self.git.read_objects([sha], 8 * 1024 * 1024, 8 * 1024 * 1024).get(sha), self.fs.read(rel)
            if old is None or new is None or old.replace(b"\r\n", b"\n") != new.replace(b"\r\n", b"\n") and not self.fs.holds_lfs(rel, old):
                out.append(rel)
        return out

    def agent_controlled(self, rel: str) -> bool:
        return self.status(rel) in CHANGED

    def base_text(self, rel: str) -> str:
        """A file as it was in the base revision ("" when it is unknown or too large)."""
        sha = (self.base_entries or {}).get(rel)
        data = self.git.read_objects([sha], 8 * 1024 * 1024, 8 * 1024 * 1024).get(sha) if sha else None
        return (data or b"").decode("utf-8", "replace")

    def removed_harness(self):
        """Harness and runner configuration files of the base revision that the change deleted."""
        return [f for f in sorted(self.base_entries or ()) if is_harness(f) and self.base_status(f) == "removed_in_review"]

    def describe(self):
        return {"base": self.base, "trusted_paths": list(self.trusted),
                "basis": "compared with the base revision" if self.base_entries is not None
                else "no base revision observed by notary; every test and harness file counts as agent-controlled"}
