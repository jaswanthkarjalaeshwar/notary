"""Working-tree and commit comparisons computed in Python.

``git diff`` or ``git status`` against the working tree can run filter
drivers configured by the analysed repository. Predicting when git applies
one means re-implementing its attribute lookup (case-sensitive driver names,
``core.attributesFile``, include chains, nested and info attributes), which
is fragile. So no git command here reads working-tree content:

* the base side comes from ``git ls-tree`` (a commit) or ``git ls-files -s``
  (the index) and raw blobs from ``git cat-file --batch``;
* working-tree files are hashed and read through the filesystem guard;
* untracked files come from ``git ls-files --others --exclude-standard``;
* a file is modified when its blob id differs and its content still differs
  after CRLF normalization;
* skip-worktree entries are not compared with the working tree, as in git.

The approach follows the one used by the shockwave project (MIT).
"""

from __future__ import annotations

import difflib
import hashlib
from bisect import bisect_left
from collections import Counter
from itertools import accumulate

from .diffparse import FileDiff, ParsedDiff
from .fsguard import is_secret_path

_WORK = 10_000_000  # so many steps, about a second, go into comparing one file in the exact way


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", errors="replace")


def _lines(data: bytes):
    text = _decode(data).replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _norm(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _binary(data) -> bool:
    return data is not None and b"\x00" in data[:8192]


def _shared(old, new):
    """[(line in ``old``, line in ``new``, how many)]: what both versions have, in the same order.

    difflib finds that best, but would need hours when thousands of lines look the same, as ``},`` in a lock file. When it is too
    much, the file is first divided at the lines that occur only once, until the parts are small.
    """
    counts, matcher = Counter(new), difflib.SequenceMatcher(None, old, new, autojunk=False)
    steps = [0, *accumulate(1 + counts[line] for line in old)]
    for divide in (False, True):
        small = _WORK // 1000 if divide else _WORK
        todo, found, left, complete = [(0, len(old), 0, len(new))], [], _WORK, True
        while todo and (complete or divide):
            a, b, c, d = todo.pop()
            cost, search, blocks = steps[b] - steps[a], 4 * (b - a + d - c), []
            if cost > small or divide:
                blocks = [block for block in _divided(old, new, a, b, c, d, cost > small and search <= left) if block[2]]
                left -= search if cost > small and search <= left else 0
            if not blocks and cost <= left:
                blocks = [block for block in [tuple(matcher.find_longest_match(a, b, c, d))] if block[2]]
                left -= cost
            elif not blocks:
                complete = False
            for i, j, size in [*blocks, (b, d, 0)] if blocks else ():
                if a < i and c < j:
                    todo.append((a, i, c, j))
                a, c = i + size, j + size
            found += blocks
        if complete:
            break
    return sorted(found)


def _divided(old, new, a, b, c, d, search):
    """The same for one part: how it begins and ends and, with ``search``, the lines that each version has only once there."""
    first = last = 0
    while a + first < b and c + first < d and old[a + first] == new[c + first]:
        first += 1
    while a + first < b - last and c + first < d - last and old[b - last - 1] == new[d - last - 1]:
        last += 1
    ends, rows, once = [], [], []
    if search:
        part, counts, others = range(a + first, b - last), Counter(old[a + first:b - last]), Counter(new[c + first:d - last])
        at = {line: j for j, line in enumerate(new[c + first:d - last], c + first) if others[line] == 1}
        for i in part:  # the longest row of them that has the same order in both
            j = at.get(old[i]) if counts[old[i]] == 1 else None
            if j is not None:
                k = bisect_left(ends, j)
                ends[k:k + 1], rows[k:k + 1] = [j], [(i, j, rows[k - 1] if k else None)]
        row = rows[-1] if rows else None
        while row:
            once.append((row[0], row[1], 1))
            row = row[2]
    return [(a, c, first), *reversed(once), (b - last, d - last, last)]


def make_filediff(status, old_path, new_path, old_data, new_data):
    fd = FileDiff()
    fd.status = status
    fd.old_path = old_path
    fd.new_path = new_path
    if _binary(old_data) or _binary(new_data):
        fd.binary = True
        return fd
    old_lines = _lines(old_data) if old_data is not None else []
    new_lines = _lines(new_data) if new_data is not None else []
    i1 = j1 = 0
    for i2, j2, size in [*_shared(old_lines, new_lines), (len(old_lines), len(new_lines), 0)]:
        if i1 < i2 or j1 < j2:
            for k in range(i1, i2):
                fd.removed.append((k + 1, old_lines[k]))
            for k in range(j1, j2):
                fd.added.append((k + 1, new_lines[k]))
            fd.hunks.append((j1 + 1 if j2 > j1 else j1, j2 - j1))
            fd.cuts += [j1] if j2 == j1 else []
        i1, j1 = i2 + size, j2 + size
    return fd


def compare(git, fs, base, current=None, max_each=8 * 1024 * 1024, max_total=256 * 1024 * 1024):
    """Compare ``base`` ({path: blob sha}) with ``current`` ({path: sha}) or, when None, the working tree.

    Returns (ParsedDiff, info). Paths are relative to the analysed root.
    """
    info = {"not_compared": [], "eol_only": 0, "skipped_sensitive": 0, "skip_worktree": 0, "assume_unchanged": 0,
            "staged_only": 0}
    result = ParsedDiff()
    added, deleted, modified = [], [], []
    staged = {}
    if current is None:
        listing = set(git.ls_files() or [])
        flags = git.index_flags()
        frozen = {p for p, f in flags.items() if f["skip_worktree"]}
        info["skip_worktree"] = len(frozen)
        info["assume_unchanged"] = sum(1 for p, f in flags.items() if f["assume_unchanged"] and p not in frozen)
        index = git.index_entries() if frozen else {}
        for rel in sorted(set(base) | listing):
            if is_secret_path(rel):
                info["skipped_sensitive"] += 1
                continue
            if rel in frozen:
                if rel in index and index[rel] != base.get(rel):
                    staged[rel] = index[rel]
                continue
            exists = fs.is_regular(rel)
            if rel in base and not exists:
                deleted.append(rel)
            elif rel not in base:
                if exists:
                    added.append(rel)
            else:
                digest, why = fs.blob_hash(rel, len(base[rel]))
                if digest is None:
                    info["not_compared"].append((rel, why))
                elif digest != base[rel]:
                    modified.append(rel)
    else:
        for rel in sorted(set(base) | set(current)):
            if is_secret_path(rel):
                info["skipped_sensitive"] += 1
            elif rel in base and rel not in current:
                deleted.append(rel)
            elif rel not in base:
                added.append(rel)
            elif base[rel] != current[rel]:
                modified.append(rel)
    wanted = [base[r] for r in modified + deleted] + list(staged.values()) + [base[r] for r in staged if r in base]
    if current is not None:
        wanted += [current[r] for r in modified + added]
    blobs = git.read_objects(wanted, max_each, max_total) if wanted else {}

    def new_bytes(rel):
        if current is not None:
            return blobs.get(current[rel])
        return fs.read(rel)

    for rel in modified:
        old, new = blobs.get(base[rel]), new_bytes(rel)
        if old is None or new is None:
            info["not_compared"].append((rel, "too large or unreadable to diff"))
            fd = make_filediff("modified", rel, rel, None, None)
            fd.binary = True
            result.files[rel] = fd
            continue
        if _norm(old) == _norm(new):
            info["eol_only"] += 1
            continue
        if current is None and fs.holds_lfs(rel, old):
            continue  # git stores a git-lfs pointer in place of the content
        result.files[rel] = make_filediff("modified", rel, rel, old, new)
    for rel, sha in staged.items():
        info["staged_only"] += 1
        old = blobs.get(base[rel]) if rel in base else None
        new = blobs.get(sha)
        result.files[rel] = make_filediff("modified" if rel in base else "added", rel if rel in base else None, rel, old, new)
    for rel in added:
        data = new_bytes(rel)
        fd = make_filediff("added", None, rel, b"", data if data is not None else b"")
        if data is None:
            fd.binary = True
            info["not_compared"].append((rel, "too large or unreadable to diff"))
        result.files[rel] = fd
    for rel in deleted:
        old = blobs.get(base[rel])
        result.files[rel] = make_filediff("deleted", rel, None, old if old is not None else b"", b"")
    return result, info


def fingerprint(git, fs, untracked, max_each=8 * 1024 * 1024, max_total=256 * 1024 * 1024):
    """Repository state fingerprint without running git on working-tree content."""
    head = git.head()
    base = git.tree_entries(head) if head else git.index_entries()
    diff, info = compare(git, fs, base, None, max_each, max_total)
    digest = hashlib.sha256()
    for rel in sorted(diff.files):
        fd = diff.files[rel]
        content = fs.read(rel) if fd.status != "deleted" else None
        marker = hashlib.sha256(content).hexdigest() if content is not None else ("DELETED" if fd.status == "deleted" else "UNREAD")
        digest.update(("%s\x00%s\x00%s\n" % (rel, fd.status, marker)).encode("utf-8", "surrogateescape"))
    fp = {
        "kind": "git",
        "head": head,
        "dirty": bool(diff.files) or bool(untracked),
        "tracked_diff_sha256": digest.hexdigest(),
        "untracked_list_sha256": hashlib.sha256("\n".join(untracked or []).encode("utf-8")).hexdigest(),
        "untracked_count": len(untracked or []),
        "worktree_inspected": True,
        "worktree_method": "python",
        "not_compared": len(info["not_compared"]),
    }
    return fp, info
