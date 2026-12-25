"""Hardened, read-only git access.

No git command that notary runs reads working-tree content. Comparisons with
the working tree are computed in Python (wtdiff.py) from index and tree
listings, raw blobs read with ``git cat-file --batch`` (no ``--filters``,
no ``--textconv``) and files read through the filesystem guard. That way a
repository-configured filter driver, whatever its name, attributes source
or include chain, has no code path through which it can run.

Every invocation also uses ``--no-pager`` and ``-c`` overrides that disable
fsmonitor, hooks, the untracked cache, external diff drivers and network
protocols, with a minimal environment. Configuration is read first (reading
config executes nothing) and risky keys are reported.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile

from . import proc
from .common import UsageError

REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}~^-]{0,199}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

_RISKY_KEYS = [
    (re.compile(r"^core\.fsmonitor$"), "neutralized"),
    (re.compile(r"^core\.hookspath$"), "neutralized"),
    (re.compile(r"^core\.pager$"), "neutralized"),
    (re.compile(r"^pager\..+$"), "neutralized"),
    (re.compile(r"^diff\.external$"), "neutralized"),
    (re.compile(r"^diff\..+\.(?:textconv|command)$"), "neutralized"),
    (re.compile(r"^filter\..+\.(?:clean|smudge|process)$"), "not_invoked"),
    (re.compile(r"^core\.attributesfile$"), "noted"),
    (re.compile(r"^core\.editor$"), "not_invoked"),
    (re.compile(r"^sequence\.editor$"), "not_invoked"),
    (re.compile(r"^core\.sshcommand$"), "not_invoked"),
    (re.compile(r"^core\.askpass$"), "not_invoked"),
    (re.compile(r"^core\.gitproxy$"), "not_invoked"),
    (re.compile(r"^credential\.(?:.+\.)?helper$"), "not_invoked"),
    (re.compile(r"^uploadpack\.packobjectshook$"), "not_invoked"),
    (re.compile(r"^gpg\.(?:.+\.)?program$"), "not_invoked"),
    (re.compile(r"^merge\..+\.driver$"), "not_invoked"),
    (re.compile(r"^alias\..+$"), "not_invoked"),
    (re.compile(r"^include\.path$"), "noted"),
    (re.compile(r"^includeif\..+\.path$"), "noted"),
]


def git_available() -> bool:
    return bool(shutil.which("git"))


def validate_ref(ref: str) -> str:
    if not isinstance(ref, str) or not REF_RE.match(ref) or ".." in ref or ref.startswith("-"):
        raise UsageError(
            "invalid git revision %r" % (ref,),
            "use a branch name, tag, commit SHA or an expression such as HEAD~1",
        )
    return ref


def blob_id(data: bytes, hex_len: int) -> str:
    """git's object id for a blob with this content (SHA-1 or SHA-256 repositories)."""
    digest = hashlib.sha256 if hex_len == 64 else hashlib.sha1
    return digest(b"blob %d\x00" % len(data) + data).hexdigest()


def _normalize_key(key: str) -> str:
    """Lower-case section and variable names; keep the case-sensitive subsection."""
    if key.count(".") >= 2:
        section, rest = key.split(".", 1)
        subsection, _, variable = rest.rpartition(".")
        return "%s.%s.%s" % (section.lower(), subsection, variable.lower())
    return key.lower()


class Git:
    def __init__(self, root: str, timeout: float = 120.0):
        self.root = root
        self.timeout = timeout
        self._hooks = tempfile.mkdtemp(prefix="notary-empty-hooks-")
        self.calls = 0

    def close(self):
        shutil.rmtree(self._hooks, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _argv(self, args):
        return [
            "git", "--no-pager",
            "-c", "core.fsmonitor=false",
            "-c", "core.hooksPath=" + self._hooks.replace("\\", "/"),
            "-c", "core.untrackedCache=false",
            "-c", "diff.external=",
            "-c", "protocol.allow=never",
            "-c", "core.quotePath=false",
        ] + list(args)

    def _env(self):
        env = proc.minimal_env({
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_PAGER": "cat",
            "PAGER": "cat",
            "LC_ALL": "C",
        })
        for key in ("GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "SSH_ASKPASS", "GIT_DIR", "GIT_WORK_TREE",
                    "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
            env.pop(key, None)
        return env

    def run(self, args, max_stdout: int = 50_000_000, input_bytes=None):
        self.calls += 1
        return proc.run(self._argv(args), cwd=self.root, env=self._env(), timeout=self.timeout,
                        max_stdout=max_stdout, max_stderr=200_000, input_bytes=input_bytes)

    def ok(self, args, max_stdout: int = 50_000_000, input_bytes=None):
        res = self.run(args, max_stdout=max_stdout, input_bytes=input_bytes)
        if res.error or res.timed_out or res.returncode != 0:
            return None
        return res.stdout

    # -- basic facts -----------------------------------------------------------
    def is_repo(self) -> bool:
        out = self.ok(["rev-parse", "--is-inside-work-tree"])
        return bool(out) and out.strip() == b"true"

    def git_dir(self):
        out = self.ok(["rev-parse", "--absolute-git-dir"])
        return out.decode("utf-8", "replace").strip() if out else None

    def head(self):
        out = self.ok(["rev-parse", "--verify", "--quiet", "HEAD"])
        return out.decode("ascii", "replace").strip() if out else None

    def is_shallow(self) -> bool:
        out = self.ok(["rev-parse", "--is-shallow-repository"])
        return bool(out) and out.strip() == b"true"

    def resolve_commit(self, ref: str):
        validate_ref(ref)
        out = self.ok(["rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}"])
        if not out:
            hint = "check the name with git log"
            if self.is_shallow():
                hint = "this repository is a shallow clone; fetch more history (git fetch --deepen or --unshallow)"
            raise UsageError("git revision not found: %s" % ref, hint)
        sha = out.decode("ascii", "replace").strip()
        if not _SHA_RE.match(sha):
            raise UsageError("could not resolve git revision: %s" % ref)
        return sha

    def commit_time(self, sha):
        """Committer time of a commit as ISO 8601 UTC, parsed from ``cat-file commit`` (runs no helpers)."""
        if not _SHA_RE.match(sha or ""):
            return None
        out = self.ok(["cat-file", "commit", sha], max_stdout=4_000_000)
        if not out:
            return None
        for line in out.split(b"\n"):
            if not line:
                break
            if line.startswith(b"committer "):
                parts = line.rsplit(b" ", 2)
                if len(parts) == 3 and parts[1].isdigit():
                    import datetime
                    stamp = datetime.datetime.fromtimestamp(int(parts[1]), datetime.timezone.utc)
                    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
        return None

    def ancestry(self, base, head):
        """(base is an ancestor of head, number of commits in head that base lacks); None values when unknown."""
        if not (_SHA_RE.match(base or "") and _SHA_RE.match(head or "")):
            return None, None
        res = self.run(["merge-base", "--is-ancestor", base, head])
        ancestor = None if (res.error or res.timed_out or res.returncode not in (0, 1)) else res.returncode == 0
        out = self.ok(["rev-list", "--count", base + ".." + head])
        count = int(out.strip()) if out and out.strip().isdigit() else None
        return ancestor, count

    def ls_files(self):
        """Tracked plus untracked-not-ignored files, relative to the analysed root. Reads no file content."""
        out = self.ok(["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        if out is None:
            return None
        names = [n.decode("utf-8", "replace") for n in out.split(b"\x00") if n]
        return sorted(set(names))

    def untracked(self):
        out = self.ok(["ls-files", "-z", "--others", "--exclude-standard"])
        if out is None:
            return None
        return sorted(n.decode("utf-8", "replace") for n in out.split(b"\x00") if n)

    def ignored(self):
        """Files git ignores. A folder that is ignored as a whole is listed once, with a slash at the end."""
        out = self.ok(["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"])
        return sorted(n.decode("utf-8", "replace") for n in (out or b"").split(b"\x00") if n)

    def ignores(self, rels):
        """Which of these files git ignores. Tracked files never count as ignored."""
        res = self.run(["check-ignore", "-z", "--stdin"], input_bytes=b"".join(r.encode("utf-8", "surrogateescape") + b"\0" for r in sorted(rels)))
        return {n.decode("utf-8", "replace") for n in (res.stdout or b"").split(b"\0") if n} if not res.error and not res.timed_out else set()

    def same_above(self, base, path):
        """Whether a file of this git repository that lies above the analysed folder still equals ``base``."""
        top = self.ok(["rev-parse", "--show-toplevel"])
        if not (top and base):
            return False
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(top.decode("utf-8", "replace").strip())).replace("\\", "/")
        out = None if rel.startswith("..") else self.ok(["rev-parse", "--verify", "--quiet", "--end-of-options", "%s:%s" % (base, rel)])
        sha = (out or b"").decode("ascii", "replace").strip()
        try:
            with open(path, "rb") as handle:
                data = handle.read(8 * 1024 * 1024)
        except OSError:
            return False
        return bool(sha) and sha in (blob_id(data, len(sha)), blob_id(data.replace(b"\r\n", b"\n"), len(sha)))

    def tree_entries(self, rev: str):
        """{path: blob_sha} for regular files at a commit, relative to the analysed root."""
        out = self.ok(["ls-tree", "-r", "-z", "--end-of-options", rev, "--", "."])
        entries = {}
        if out is None:
            return entries
        for raw in out.split(b"\x00"):
            if not raw:
                continue
            meta, _, path = raw.partition(b"\t")
            parts = meta.split()
            if len(parts) < 3 or parts[1] != b"blob" or parts[0] == b"120000":
                continue
            entries[path.decode("utf-8", "replace")] = parts[2].decode("ascii")
        return entries

    def index_entries(self):
        """{path: blob_sha} for stage-0 regular files in the index."""
        out = self.ok(["ls-files", "-s", "-z"])
        entries = {}
        if out is None:
            return entries
        for raw in out.split(b"\x00"):
            if not raw:
                continue
            meta, _, path = raw.partition(b"\t")
            parts = meta.split()
            if len(parts) < 3 or parts[0] in (b"120000", b"160000") or parts[2] != b"0":
                continue
            entries[path.decode("utf-8", "replace")] = parts[1].decode("ascii")
        return entries

    def index_flags(self):
        """{path: {"skip_worktree", "assume_unchanged"}} from ``git ls-files -v -z`` (index only)."""
        out = self.ok(["ls-files", "-v", "-z"])
        flags = {}
        if out is None:
            return flags
        for raw in out.split(b"\x00"):
            if len(raw) < 3 or raw[1:2] != b" ":
                continue
            tag = chr(raw[0])
            flags[raw[2:].decode("utf-8", "replace")] = {"skip_worktree": tag in "Ss",
                                                         "assume_unchanged": tag.islower()}
        return flags

    def read_objects(self, shas, max_each: int, max_total: int):
        """Raw blob bytes via ``cat-file --batch``. Returns {sha: bytes or None (missing or too large)}."""
        result = {}
        names = sorted({s for s in shas if _SHA_RE.match(s or "")})
        if not names:
            return result
        check = self.ok(["cat-file", "--batch-check"], input_bytes=("\n".join(names) + "\n").encode("ascii"))
        sizes = {}
        if check is not None:
            for name, line in zip(names, check.decode("ascii", "replace").split("\n")):
                parts = line.split()
                if len(parts) == 3 and parts[1] == "blob" and parts[2].isdigit():
                    sizes[name] = int(parts[2])
        wanted, total = [], 0
        for name in names:
            size = sizes.get(name)
            if size is None or size > max_each or total + size > max_total:
                result[name] = None
                continue
            total += size
            wanted.append(name)
        if not wanted:
            return result
        data = self.ok(["cat-file", "--batch"], max_stdout=total + 128 * len(wanted) + 4096,
                       input_bytes=("\n".join(wanted) + "\n").encode("ascii"))
        if data is None:
            for name in wanted:
                result[name] = None
            return result
        pos = 0
        for name in wanted:
            nl = data.find(b"\n", pos)
            if nl < 0:
                result[name] = None
                continue
            header = data[pos:nl].split()
            pos = nl + 1
            if len(header) != 3 or header[1] != b"blob":
                result[name] = None
                continue
            size = int(header[2])
            result[name] = data[pos:pos + size]
            pos += size + 1
        return result

    # -- config preflight -------------------------------------------------------
    def config_entries(self):
        out = self.ok(["config", "--list", "--show-origin", "-z"])
        entries = []
        if not out:
            return entries
        parts = out.split(b"\x00")
        i = 0
        while i + 1 < len(parts):
            origin = parts[i].decode("utf-8", "replace")
            kv = parts[i + 1].decode("utf-8", "replace")
            i += 2
            key, _, value = kv.partition("\n")
            entries.append((origin, _normalize_key(key.strip()), value))
        return entries

    def _origin_is_repo(self, origin: str, git_dir) -> bool:
        if not origin.startswith("file:"):
            # "command line:" entries are notary's own -c overrides.
            return False
        path = origin[5:]
        if not os.path.isabs(path):
            return True
        real = os.path.normcase(os.path.realpath(path))
        roots = [os.path.normcase(os.path.realpath(self.root))]
        if git_dir:
            roots.append(os.path.normcase(os.path.realpath(git_dir)))
        return any(real == r or real.startswith(r.rstrip("\\/") + os.sep) for r in roots)

    def preflight(self):
        """Report risky configuration. Nothing here decides whether git may read the worktree:
        notary never lets it. Filter drivers are listed so the report can say they were not run."""
        git_dir = self.git_dir()
        risky = []
        filter_names = set()
        for origin, key, value in self.config_entries():
            for pattern, action in _RISKY_KEYS:
                if not pattern.match(key.lower()):
                    continue
                is_filter = key.lower().startswith("filter.")
                if is_filter:
                    filter_names.add(key.split(".")[1] if key.count(".") >= 2 else key)
                repo_origin = self._origin_is_repo(origin, git_dir)
                if repo_origin or is_filter:
                    risky.append({"key": key, "origin": "repository" if repo_origin else "user_or_global",
                                  "action": action})
                break
        return {"risky_keys": sorted(risky, key=lambda r: (r["key"], r["origin"])),
                "filter_drivers": sorted(filter_names), "git_dir": git_dir}
