"""Shared helpers: errors, ids, hashing, clocks and atomic output."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import tempfile
import time

# Exit codes (CLI contract).
EXIT_OK = 0
EXIT_GATE = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 3
EXIT_FAILED = 4


class NotaryError(Exception):
    """Base error. ``exit_code`` follows the CLI contract."""

    exit_code = EXIT_FAILED

    def __init__(self, message: str, remediation: str = ""):
        super().__init__(message)
        self.message = message
        self.remediation = remediation


class UsageError(NotaryError):
    exit_code = EXIT_USAGE


class InputError(NotaryError):
    exit_code = EXIT_FAILED


class BlockedError(NotaryError):
    exit_code = EXIT_BLOCKED


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def stable_id(prefix: str, *parts: object) -> str:
    """Deterministic id: prefix plus 12 hex chars of sha256 over the parts."""
    key = "\x1f".join("" if p is None else str(p) for p in parts)
    return "%s-%s" % (prefix, sha256_text(key)[:12])


def iso_utc(epoch: float) -> str:
    return _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str):
    """Parse an ISO 8601 timestamp to epoch seconds, or None.

    Naive timestamps (no offset) are interpreted as local time, which is how
    JUnit producers usually write them. The caller records that assumption.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 64:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    try:
        return stamp.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


class RunContext:
    """Clock and identity for one run.

    In deterministic mode timestamps come from SOURCE_DATE_EPOCH (or 0),
    elapsed times are null and the run id derives from input hashes.
    Security-relevant checks (for example "timestamp in the future") always
    use the real clock via ``real_now``.
    """

    def __init__(self, deterministic: bool = False):
        self.deterministic = bool(deterministic)
        self._t0 = time.monotonic()
        self.started_at = self.now_iso()

    def fixed_epoch(self) -> float:
        raw = os.environ.get("SOURCE_DATE_EPOCH", "0") or "0"
        try:
            return float(int(raw))
        except ValueError:
            return 0.0

    def now_iso(self) -> str:
        if self.deterministic:
            return iso_utc(self.fixed_epoch())
        return iso_utc(time.time())

    @staticmethod
    def real_now() -> float:
        return time.time()

    def elapsed_ms(self):
        if self.deterministic:
            return None
        return int((time.monotonic() - self._t0) * 1000)

    def run_id(self, input_hashes) -> str:
        if self.deterministic:
            return stable_id("RUN", *sorted(input_hashes))
        return "RUN-" + os.urandom(6).hex()


def to_json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def write_output(path: str, text: str, overwrite: bool = False) -> str:
    """Write ``text`` atomically to an explicit output path.

    Refuses to overwrite an existing file unless ``overwrite`` and refuses to
    write through a symlink. Parent directories are created when missing.
    """
    target = os.path.abspath(path)
    if os.path.islink(target):
        raise UsageError("refusing to write through a symlink: %s" % path)
    if os.path.lexists(target) and not overwrite:
        raise UsageError(
            "refusing to overwrite existing file: %s" % path,
            "pass --overwrite to replace it, or choose another path",
        )
    if os.path.isdir(target):
        raise UsageError("output path is a directory: %s" % path)
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".notary-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def read_input_file(path: str, max_bytes: int, label: str) -> bytes:
    """Read an explicitly supplied input file with a size cap."""
    if not path:
        raise UsageError("%s path is empty" % label)
    try:
        st = os.stat(path)
    except OSError as exc:
        raise UsageError("cannot read %s %r: %s" % (label, path, exc.strerror or exc))
    if not os.path.isfile(path):
        raise UsageError("%s is not a regular file: %s" % (label, path))
    if st.st_size > max_bytes:
        raise InputError(
            "%s exceeds the size limit (%d bytes > %d)" % (label, st.st_size, max_bytes),
            "pass a smaller file or raise --max-input-bytes",
        )
    with open(path, "rb") as handle:
        return handle.read(max_bytes + 1)[:max_bytes]


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", errors="replace")


SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


def severity_at_least(severity: str, floor: str) -> bool:
    return SEVERITY_ORDER.get(severity, 0) >= SEVERITY_ORDER.get(floor, 0)
