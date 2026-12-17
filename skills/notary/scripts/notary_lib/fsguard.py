"""Filesystem boundary: explicit roots, containment, no symlink following.

Every repository read goes through ``RepoFS``. Paths in reports are
repo-relative with forward slashes.
"""

from __future__ import annotations

import os
import stat
import sys

from .common import UsageError

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".nox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".next", ".nuxt", ".turbo", ".cache",
    "dist", "build", "coverage", ".idea", ".gradle", "target", "bower_components",
}
CREDENTIAL_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".gcloud", ".password-store"}
CREDENTIAL_FILES = {
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".htpasswd",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "credentials.json",
    "login data", "cookies", "key4.db", "logins.json", "keychain-db",
}
ENV_ALLOWED = {".env.example", ".env.sample", ".env.template"}
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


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
        self.root = root
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.max_files = max_files
        self.bytes_read = 0
        self.files_read = 0
        self.skipped = []  # (path, reason)
        self.budget_hit = False
        self.security_skips = []  # (path, reason)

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

    def filter_listed(self, rels):
        """Filter a path list (for example from git ls-files) with the same rules."""
        out = []
        for raw in rels:
            rel = safe_rel(raw)
            if rel is None:
                self.security_skips.append((str(raw)[:200], "unsafe_path_rejected"))
                continue
            parts = rel.split("/")
            if any(p.lower() in SKIP_DIRS for p in parts[:-1]):
                continue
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

    def read(self, rel: str):
        """Return file bytes or None (reason recorded in ``skipped``)."""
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
            return None
        if self.bytes_read + lst.st_size > self.max_total_bytes:
            self.budget_hit = True
            self.skipped.append((rel, "max_total_bytes budget reached"))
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
