"""Filesystem boundary: explicit roots, containment, no symlink following.

Every repository read goes through ``RepoFS``. Paths in reports are
repo-relative with forward slashes.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys

from .common import UsageError

# Directories skipped when walking a plain (non-git) directory: version control data, installed
# dependencies and caches. Build output folders are not skipped because they can hold source.
# Files that git tracks are never skipped by directory name.
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".nox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".turbo", ".cache", "bower_components",
}
CREDENTIAL_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".gcloud", ".password-store"}
CREDENTIAL_FILES = {
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".htpasswd",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "credentials.json",
    "login data", "cookies", "key4.db", "logins.json", "keychain-db",
}
ENV_ALLOWED = {".env.example", ".env.sample", ".env.template"}
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_LFS_POINTER = re.compile(rb"\Aversion https://git-lfs\.github\.com/spec/v1\n(?:[^\n]*\n)*?oid sha256:([0-9a-f]{64})\nsize \d+\n")


def _is_reparse(st) -> bool:
    attrs = getattr(st, "st_file_attributes", 0) or 0
    return bool(attrs & _REPARSE)


def norm(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def is_within(root_real: str, candidate: str) -> bool:
    cand = norm(candidate)
    root = os.path.normcase(root_real)
    if cand == root:
        return True
    return cand.startswith(root.rstrip("\\/") + os.sep)


def is_secret_path(rel: str) -> bool:
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    lowered = [p.lower() for p in parts]
    if any(p in CREDENTIAL_DIRS for p in lowered[:-1]):
        return True
    name = lowered[-1] if lowered else ""
    if name in CREDENTIAL_FILES:
        return True
    if name == ".env" or (name.startswith(".env.") and name not in ENV_ALLOWED):
        return True
    if name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")):
        return True
    return False


def check_root(path: str, allow_broad: bool = False) -> str:
    """Validate an analysis root and return its canonical real path."""
    if not path:
        raise UsageError("--repo is required")
    if not os.path.exists(path):
        raise UsageError("repository path does not exist: %s" % path)
    if not os.path.isdir(path):
        raise UsageError("repository path is not a directory: %s" % path)
    real = os.path.realpath(path)
    if not allow_broad:
        home = os.path.realpath(os.path.expanduser("~"))
        drive_root = os.path.splitdrive(real)[0] + os.sep
        broad = {os.path.normcase(home), os.path.normcase(drive_root), os.path.normcase(os.path.abspath(os.sep))}
        if os.path.normcase(real) in broad or os.path.dirname(real) == real:
            raise UsageError(
                "refusing to analyse a home directory or filesystem root: %s" % path,
                "point --repo at the project directory, or pass --allow-broad-root",
            )
    return real


def to_rel(root_real: str, path: str) -> str:
    rel = os.path.relpath(os.path.realpath(path), root_real)
    return rel.replace("\\", "/")


def safe_rel(rel: str):
    """Validate an untrusted repo-relative path. Returns normalized path or None."""
    if not isinstance(rel, str) or not rel or len(rel) > 1024 or "\x00" in rel:
        return None
    candidate = rel.replace("\\", "/").strip()
    if candidate.startswith("./"):
        candidate = candidate[2:]
    if candidate.startswith("/") or (len(candidate) > 1 and candidate[1] == ":"):
        return None
    parts = []
    for part in candidate.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


class RepoFS:
    """Read-only access to files under one canonical root."""

    def __init__(self, root: str, max_file_bytes: int, max_total_bytes: int, max_files: int):
        self.root = os.path.realpath(root)  # containment checks compare real paths, so a linked root must be resolved
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.max_files = max_files
        self.bytes_read = 0
        self.files_read = 0
        self.skipped = []  # (path, reason)
        self.budget_hit = False
        self.security_skips = []  # (path, reason)
        self.size_skipped = []  # repo-relative paths skipped for size, binary content or read errors
        self._cache = {}

    # -- listing -----------------------------------------------------------
    def walk(self):
        """Yield repo-relative paths of regular files, without following links."""
        stack = [""]
        seen = 0
        while stack:
            rel_dir = stack.pop()
            abs_dir = os.path.join(self.root, rel_dir) if rel_dir else self.root
            try:
                entries = sorted(os.scandir(abs_dir), key=lambda e: e.name)
            except OSError as exc:
                self.skipped.append((rel_dir or ".", "unreadable directory: %s" % (exc.strerror or exc)))
                continue
            subdirs = []
            for entry in entries:
                rel = (rel_dir + "/" + entry.name) if rel_dir else entry.name
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    self.skipped.append((rel, "stat failed"))
                    continue
                if stat.S_ISLNK(st.st_mode) or _is_reparse(st):
                    self.security_skips.append((rel, "symlink_or_reparse_point_not_followed"))
                    continue
                if stat.S_ISDIR(st.st_mode):
                    lower = entry.name.lower()
                    if lower in SKIP_DIRS:
                        continue
                    if lower in CREDENTIAL_DIRS:
                        self.security_skips.append((rel, "credential_directory_skipped"))
                        continue
                    subdirs.append(rel)
                    continue
                if not stat.S_ISREG(st.st_mode):
                    self.skipped.append((rel, "not a regular file"))
                    continue
                seen += 1
                if seen > self.max_files:
                    self.budget_hit = True
                    self.skipped.append((rel, "max_files budget reached"))
                    return
                yield rel
            for sub in reversed(subdirs):
                stack.append(sub)

    def below(self, folder: str, limit: int):
        """Regular files under ``folder`` without links, caches and installed packages, or None when there are too many."""
        out, stack = [], [folder]
        while stack:
            at = stack.pop()
            try:
                entries = list(os.scandir(os.path.join(self.root, *at.split("/"))))
            except OSError:
                continue
            if any(e.name == "pyvenv.cfg" for e in entries):
                continue  # a Python environment
            for entry in entries:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode) or _is_reparse(st):
                    continue
                if stat.S_ISDIR(st.st_mode) and entry.name.lower() not in SKIP_DIRS and entry.name.lower() not in CREDENTIAL_DIRS:
                    stack.append(at + "/" + entry.name)
                elif stat.S_ISREG(st.st_mode):
                    out.append(at + "/" + entry.name)
            if len(out) + len(stack) > limit:
                return None
        return out

    def stamp(self, rel: str):
        """Size and modification time, to notice that a file was written."""
        try:
            st = os.lstat(os.path.join(self.root, *rel.split("/")))
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    def filter_listed(self, rels):
        """Filter a git-listed path list. Only unsafe paths and credential locations are dropped:
        tracked files are never skipped because of their directory name."""
        out = []
        for raw in rels:
            rel = safe_rel(raw)
            if rel is None:
                self.security_skips.append((str(raw)[:200], "unsafe_path_rejected"))
                continue
            parts = rel.split("/")
            if any(p.lower() in CREDENTIAL_DIRS for p in parts[:-1]):
                self.security_skips.append((rel, "credential_directory_skipped"))
                continue
            out.append(rel)
            if len(out) >= self.max_files:
                self.budget_hit = True
                self.skipped.append((rel, "max_files budget reached"))
                break
        return out

    # -- reading -------------------------------------------------------------
    def exists(self, rel: str) -> bool:
        rel = safe_rel(rel)
        if rel is None:
            return False
        path = os.path.join(self.root, *rel.split("/"))
        try:
            st = os.lstat(path)
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode) or _is_reparse(st):
            return False
        return is_within(self.root, path)

    def isdir(self, rel: str) -> bool:
        rel = safe_rel(rel)
        if rel is None:
            return False
        path = os.path.join(self.root, *rel.split("/"))
        try:
            st = os.lstat(path)
        except OSError:
            return False
        return stat.S_ISDIR(st.st_mode) and is_within(self.root, path)

    def mtime(self, rel: str):
        rel = safe_rel(rel)
        if rel is None:
            return None
        try:
            return os.lstat(os.path.join(self.root, *rel.split("/"))).st_mtime
        except OSError:
            return None

    def _safe_open(self, rel: str):
        """Open a repository file read-only after the same checks as ``read``. Returns (fd, lstat, reason)."""
        rel_ok = safe_rel(rel)
        if rel_ok is None:
            return None, None, "unsafe_path"
        if is_secret_path(rel_ok):
            return None, None, "credential_or_env_file"
        path = os.path.join(self.root, *rel_ok.split("/"))
        try:
            lst = os.lstat(path)
        except OSError:
            return None, None, "missing"
        if stat.S_ISLNK(lst.st_mode) or _is_reparse(lst) or not stat.S_ISREG(lst.st_mode):
            return None, lst, "not_a_regular_file"
        if not is_within(self.root, path):
            return None, lst, "path_outside_root"
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError:
            return None, lst, "open_failed"
        fst = os.fstat(fd)
        if (lst.st_ino and fst.st_ino and lst.st_ino != fst.st_ino) or (lst.st_dev and fst.st_dev and lst.st_dev != fst.st_dev):
            os.close(fd)
            return None, lst, "file_changed_between_check_and_open"
        return fd, lst, None

    def is_regular(self, rel: str) -> bool:
        rel_ok = safe_rel(rel)
        if rel_ok is None:
            return False
        try:
            lst = os.lstat(os.path.join(self.root, *rel_ok.split("/")))
        except OSError:
            return False
        return stat.S_ISREG(lst.st_mode) and not stat.S_ISLNK(lst.st_mode) and not _is_reparse(lst)

    def holds_lfs(self, rel: str, pointer) -> bool:
        """Whether a file is the content that a git-lfs pointer in the repository stands for."""
        match = _LFS_POINTER.match(pointer or b"")
        return bool(match) and self.blob_hash(rel, 64, header=False)[0] == match.group(1).decode("ascii")

    def blob_hash(self, rel: str, hex_len: int, max_bytes: int = 1024 * 1024 * 1024, header: bool = True):
        """git blob id of a file, streamed (no budget charge, nothing kept in memory). Returns (hex, reason)."""
        fd, lst, why = self._safe_open(rel)
        if fd is None:
            return None, why
        try:
            size = os.fstat(fd).st_size
            if size > max_bytes:
                return None, "too_large_to_hash"
            digest = hashlib.sha256() if hex_len == 64 else hashlib.sha1()
            if header:
                digest.update(b"blob %d\x00" % size)
            remaining = size
            while remaining > 0:
                chunk = os.read(fd, min(1 << 20, remaining))
                if not chunk:
                    break
                digest.update(chunk)
                remaining -= len(chunk)
            if remaining:
                return None, "file_changed_while_hashing"
            return digest.hexdigest(), None
        finally:
            os.close(fd)

    def contains_identifier(self, rel: str, name: str, max_bytes: int = 256 * 1024 * 1024):
        """Streaming search for a definition of ``name`` (used when a file was too large to index).

        Returns True, False, or None when the file could not be read at all.
        """
        fd, lst, why = self._safe_open(rel)
        if fd is None:
            return None
        pattern = re.compile(rb"(?:def|class|function|const|let|var)\s+" + re.escape(name.encode("utf-8")) + rb"\b")
        tail = b""
        read = 0
        try:
            while read < max_bytes:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    return False
                read += len(chunk)
                window = tail + chunk
                if pattern.search(window):
                    return True
                tail = window[-512:]
            return None
        finally:
            os.close(fd)

    def read(self, rel: str):
        """Return file bytes or None (reason recorded in ``skipped``)."""
        if rel in self._cache:
            return self._cache[rel]
        rel_ok = safe_rel(rel)
        if rel_ok is None:
            self.security_skips.append((str(rel)[:200], "unsafe_path_rejected"))
            return None
        rel = rel_ok
        if is_secret_path(rel):
            self.security_skips.append((rel, "credential_or_env_file_skipped"))
            return None
        path = os.path.join(self.root, *rel.split("/"))
        try:
            lst = os.lstat(path)
        except OSError:
            self.skipped.append((rel, "missing"))
            return None
        if stat.S_ISLNK(lst.st_mode) or _is_reparse(lst):
            self.security_skips.append((rel, "symlink_or_reparse_point_not_followed"))
            return None
        if not stat.S_ISREG(lst.st_mode):
            self.skipped.append((rel, "not a regular file"))
            return None
        if not is_within(self.root, path):
            self.security_skips.append((rel, "path_outside_root"))
            return None
        if lst.st_size > self.max_file_bytes:
            self.skipped.append((rel, "exceeds max_file_bytes (%d)" % lst.st_size))
            self.size_skipped.append(rel)
            return None
        if self.bytes_read + lst.st_size > self.max_total_bytes:
            self.budget_hit = True
            self.skipped.append((rel, "max_total_bytes budget reached"))
            self.size_skipped.append(rel)
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError as exc:
            self.skipped.append((rel, "open failed: %s" % (exc.strerror or exc)))
            return None
        try:
            fst = os.fstat(fd)
            if (lst.st_ino and fst.st_ino and lst.st_ino != fst.st_ino) or (
                lst.st_dev and fst.st_dev and lst.st_dev != fst.st_dev
            ):
                self.security_skips.append((rel, "file_changed_between_check_and_open"))
                return None
            chunks = []
            remaining = self.max_file_bytes + 1
            while remaining > 0:
                chunk = os.read(fd, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
        finally:
            os.close(fd)
        if len(data) > self.max_file_bytes:
            self.skipped.append((rel, "grew beyond max_file_bytes while reading"))
            return None
        self.bytes_read += len(data)
        self.files_read += 1
        self._cache[rel] = data
        return data

    def read_text(self, rel: str):
        data = self.read(rel)
        if data is None:
            return None
        if b"\x00" in data[:8192]:
            self.skipped.append((rel, "binary file"))
            return None
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        return data.decode("utf-8", errors="replace")


def platform_is_windows() -> bool:
    return sys.platform.startswith("win")
