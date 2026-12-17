"""Hardened, read-only git access.

Every invocation uses ``--no-pager`` and ``-c`` overrides that disable
fsmonitor, hooks, the untracked cache, external diff drivers and network
protocols; diff-like commands add ``--no-ext-diff --no-textconv``. The
environment is minimal. Repository configuration is read first (reading
config executes nothing) and risky keys are reported. If a filter driver is
configured and referenced from .gitattributes, worktree comparisons (which
could run the filter) are refused unless the user passes --trust-repo-config.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile

from . import proc
from .common import UsageError, sha256_bytes

REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}~^-]{0,199}$")

_RISKY_KEYS = [
    (re.compile(r"^core\.fsmonitor$"), "neutralized"),
    (re.compile(r"^core\.hookspath$"), "neutralized"),
    (re.compile(r"^core\.pager$"), "neutralized"),
    (re.compile(r"^pager\..+$"), "neutralized"),
    (re.compile(r"^diff\.external$"), "neutralized"),
    (re.compile(r"^diff\..+\.(?:textconv|command)$"), "neutralized"),
    (re.compile(r"^filter\..+\.(?:clean|smudge|process)$"), "filter_driver"),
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


class Git:
    def __init__(self, root: str, timeout: float = 60.0):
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
            "GIT_PAGER": "cat",
            "PAGER": "cat",
            "LC_ALL": "C",
        })
        for key in ("GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "SSH_ASKPASS", "GIT_DIR", "GIT_WORK_TREE",
                    "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
            env.pop(key, None)
        return env

    def run(self, args, max_stdout: int = 50_000_000):
        self.calls += 1
        res = proc.run(self._argv(args), cwd=self.root, env=self._env(), timeout=self.timeout,
                       max_stdout=max_stdout, max_stderr=200_000)
        return res

    def ok(self, args, max_stdout: int = 50_000_000):
        res = self.run(args, max_stdout=max_stdout)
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

    def resolve_commit(self, ref: str):
        validate_ref(ref)
        out = self.ok(["rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}"])
        if not out:
            raise UsageError("git revision not found: %s" % ref)
        sha = out.decode("ascii", "replace").strip()
        if not re.match(r"^[0-9a-f]{40,64}$", sha):
            raise UsageError("could not resolve git revision: %s" % ref)
        return sha

    def commit_time(self, sha: str):
        out = self.ok(["log", "-1", "--no-ext-diff", "--no-textconv", "--format=%ct", sha, "--"])
        try:
            return float(out.decode().strip()) if out else None
        except ValueError:
            return None

    def ls_files(self):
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
            entries.append((origin, key.strip().lower(), value))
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

    def preflight(self, attributes_texts):
        """Inspect configuration. Returns dict with risky keys and filter state."""
        git_dir = self.git_dir()
        risky = []
        filter_names = set()
        for origin, key, value in self.config_entries():
            for pattern, action in _RISKY_KEYS:
                if not pattern.match(key):
                    continue
                if action == "filter_driver":
                    filter_names.add(key.split(".")[1] if key.count(".") >= 2 else key)
                repo_origin = self._origin_is_repo(origin, git_dir)
                if repo_origin or action == "filter_driver":
                    risky.append({
                        "key": key,
                        "origin": "repository" if repo_origin else "user_or_global",
                        "action": action,
                    })
                break
        referenced = set()
        for text in attributes_texts:
            for name in filter_names:
                if re.search(r"(?:^|\s)filter=" + re.escape(name) + r"(?:\s|$)", text, re.M):
                    referenced.add(name)
        return {
            "risky_keys": sorted(risky, key=lambda r: (r["key"], r["origin"])),
            "filter_drivers": sorted(filter_names),
            "filters_referenced": sorted(referenced),
            "git_dir": git_dir,
        }

    # -- fingerprint and diffs -------------------------------------------------------
    def fingerprint(self, allow_worktree: bool):
        head = self.head()
        fp = {
            "kind": "git",
            "head": head,
            "dirty": None,
            "tracked_diff_sha256": None,
            "untracked_list_sha256": None,
            "untracked_count": None,
            "worktree_inspected": bool(allow_worktree),
        }
        untracked = self.untracked()
        if untracked is not None:
            fp["untracked_count"] = len(untracked)
            fp["untracked_list_sha256"] = sha256_bytes("\n".join(untracked).encode("utf-8"))
        if allow_worktree:
            if head:
                diff = self.ok(["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--binary", "HEAD", "--"])
            else:
                diff = self.ok(["ls-files", "-s"])
            if diff is not None:
                fp["tracked_diff_sha256"] = sha256_bytes(diff)
                fp["dirty"] = bool(diff.strip()) or bool(untracked)
        return fp

    def diff(self, base_sha: str, head_sha=None):
        args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "-M", "--unified=3", base_sha]
        if head_sha:
            args.append(head_sha)
        args.append("--")
        out = self.ok(args)
        if out is None:
            raise UsageError("git diff failed for %s" % base_sha)
        return out.decode("utf-8", "replace")
