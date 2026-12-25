"""Unified diff parsing (git and plain unified formats).

Paths in a diff are untrusted: absolute paths and ``..`` segments are
rejected and reported, never resolved.
"""

from __future__ import annotations

import re
from bisect import bisect_left

from .fsguard import safe_rel

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_GIT_HEADER = re.compile(r'^diff --git (?:"?a/(.+?)"?) (?:"?b/(.+?)"?)$')
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}


def _unquote(path: str) -> str:
    """Undo git's C-style path quoting ("a\\tb", octal byte escapes)."""
    path = path.strip()
    if not (len(path) >= 2 and path[0] == '"' and path[-1] == '"'):
        return path
    body = path[1:-1]
    out = bytearray()
    i = 0
    simple = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            octal = body[i + 1:i + 4]
            if len(octal) == 3 and all(c in "01234567" for c in octal):
                out.append(int(octal, 8) & 0xFF)
                i += 4
                continue
            nxt = body[i + 1]
            if nxt in simple:
                out.append(simple[nxt])
            else:
                out.extend(nxt.encode("utf-8"))
            i += 2
            continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", "replace")


def _strip_prefix(path: str):
    path = _unquote(path)
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    # Drop a trailing timestamp from plain unified diffs ("file\t2024-...").
    path = path.split("\t")[0]
    return path


class FileDiff:
    __slots__ = ("old_path", "new_path", "status", "added", "removed", "hunks", "cuts", "binary", "_places")

    def __init__(self):
        self.old_path = None
        self.new_path = None
        self.status = "modified"
        self.added = []    # (new_line_no, text)
        self.removed = []  # (old_line_no, text)
        self.hunks = []    # (new_start, new_count)
        self.cuts = []     # new line numbers after which lines were deleted and none added
        self.binary = False
        self._places = None

    @property
    def path(self):
        return self.new_path or self.old_path

    def changed_new_lines(self):
        return {n for n, _ in self.added}

    def touches(self, start: int, end: int) -> bool:
        """True if a line in [start, end] was added, or lines were deleted between them or right after them."""
        many = len(self.added), len(self.cuts)
        if self._places is None or self._places[0] != many:
            self._places = many, sorted({*self.changed_new_lines(), *self.cuts})
        places = self._places[1]
        at = bisect_left(places, start)
        return at < len(places) and places[at] <= end


class ParsedDiff:
    def __init__(self):
        self.files = {}  # path -> FileDiff
        self.rejected_paths = []
        self.malformed = 0

    def changed_paths(self):
        return sorted(self.files)

    def get(self, path):
        return self.files.get(path)


def parse(text: str, max_files: int = 20000) -> ParsedDiff:
    result = ParsedDiff()
    current = None
    old_no = new_no = 0
    old_left = new_left = 0
    in_hunk = False

    def finish(fd):
        if fd is None:
            return
        path = fd.path
        if path is None:
            return
        safe = safe_rel(path)
        if safe is None:
            result.rejected_paths.append(path[:200])
            return
        if fd.new_path:
            fd.new_path = safe_rel(fd.new_path) or safe
        if fd.old_path:
            fd.old_path = safe_rel(fd.old_path)
        if len(result.files) < max_files:
            result.files[safe] = fd

    for raw_line in text.splitlines():
        line = raw_line
        m = _GIT_HEADER.match(line)
        if m:
            finish(current)
            current = FileDiff()
            current.old_path = _strip_prefix("a/" + m.group(1))
            current.new_path = _strip_prefix("b/" + m.group(2))
            in_hunk = False
            continue
        if line.startswith("--- ") and not in_hunk:
            if current is None or (current.added or current.removed):
                finish(current)
                current = FileDiff()
            current.old_path = _strip_prefix(line[4:])
            if current.old_path is None:
                current.status = "added"
            continue
        if line.startswith("+++ ") and not in_hunk and current is not None:
            current.new_path = _strip_prefix(line[4:])
            if current.new_path is None:
                current.status = "deleted"
            continue
        if current is None:
            continue
        if line.startswith("new file mode"):
            current.status = "added"
            continue
        if line.startswith("deleted file mode"):
            current.status = "deleted"
            continue
        if line.startswith("rename from "):
            current.old_path = _strip_prefix(line[len("rename from "):])
            current.status = "renamed"
            continue
        if line.startswith("rename to "):
            current.new_path = _strip_prefix(line[len("rename to "):])
            current.status = "renamed"
            continue
        if line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            current.binary = True
            continue
        hm = _HUNK.match(line)
        if hm:
            old_no = int(hm.group(1))
            new_no = int(hm.group(3))
            old_left = int(hm.group(2)) if hm.group(2) is not None else 1
            new_left = int(hm.group(4)) if hm.group(4) is not None else 1
            current.hunks.append((new_no, new_left))
            new_no += 0 if new_left else 1  # with no new lines the header names the line before the deletion
            in_hunk = old_left > 0 or new_left > 0
            continue
        if not in_hunk:
            continue
        if line.startswith("\\"):
            continue  # "\ No newline at end of file"
        if line.startswith("+"):
            if current.cuts and current.cuts[-1] == new_no - 1 and current.removed:
                current.cuts.pop()  # replaced, not deleted
            current.added.append((new_no, line[1:]))
            new_no += 1
            new_left -= 1
        elif line.startswith("-"):
            current.removed.append((old_no, line[1:]))
            if not current.cuts or current.cuts[-1] != new_no - 1:
                current.cuts.append(new_no - 1)
            old_no += 1
            old_left -= 1
        elif line.startswith(" ") or line == "":
            old_no += 1
            new_no += 1
            old_left -= 1
            new_left -= 1
        else:
            in_hunk = False
            result.malformed += 1
            continue
        if old_left <= 0 and new_left <= 0:
            in_hunk = False
    finish(current)
    return result


def synthesize_added(path: str, text: str) -> FileDiff:
    """Represent an untracked file as fully added."""
    fd = FileDiff()
    fd.new_path = path
    fd.status = "added"
    lines = text.splitlines()
    fd.added = [(i + 1, line) for i, line in enumerate(lines)]
    fd.hunks = [(1, len(lines))]
    return fd
