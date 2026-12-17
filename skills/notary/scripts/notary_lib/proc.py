"""The only subprocess wrapper in notary.

argv list only, ``shell=False``, no stdin, explicit cwd and environment,
timeout with process-tree kill, and byte caps on stdout and stderr.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time

ENV_ALLOWLIST = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "SYSTEMDRIVE",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "LANG", "LC_ALL", "LC_CTYPE",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
)


class ProcResult:
    __slots__ = ("returncode", "stdout", "stderr", "timed_out", "duration_ms",
                 "stdout_truncated", "stderr_truncated", "error", "executable")

    def __init__(self):
        self.returncode = None
        self.stdout = b""
        self.stderr = b""
        self.timed_out = False
        self.duration_ms = 0
        self.stdout_truncated = False
        self.stderr_truncated = False
        self.error = None
        self.executable = None


def minimal_env(extra=None, passthrough=()):
    env = {}
    for key in ENV_ALLOWLIST:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    for key in passthrough:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    if extra:
        env.update(extra)
    return env


def resolve_executable(name: str, env) -> str:
    """Resolve argv[0] against the PATH of ``env``. Returns path or ''."""
    if os.path.isabs(name) or os.sep in name or (os.altsep and os.altsep in name):
        return name if os.path.isfile(name) else ""
    found = shutil.which(name, path=env.get("PATH", ""))
    return found or ""


def _reader(stream, cap, sink, flag_index, flags):
    total = 0
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if total < cap:
                keep = chunk[: cap - total]
                sink.append(keep)
                if len(keep) < len(chunk):
                    flags[flag_index] = True
            else:
                flags[flag_index] = True
            total += len(chunk)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _kill_tree(proc):
    if proc.poll() is not None:
        return
    if sys.platform.startswith("win"):
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, shell=False, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _writer(stream, data):
    try:
        stream.write(data)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def run(argv, cwd, env, timeout: float, max_stdout: int = 2_000_000, max_stderr: int = 1_000_000, input_bytes=None):
    """Run ``argv`` and return a ProcResult. Never raises for process errors.

    ``input_bytes`` is written to stdin (used only for git object reads); otherwise stdin is closed.
    """
    result = ProcResult()
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(a, str) for a in argv):
        result.error = "invalid argv"
        return result
    exe = resolve_executable(argv[0], env)
    if not exe:
        result.error = "executable not found: %s" % argv[0]
        return result
    result.executable = exe
    kwargs = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            [exe] + list(argv[1:]), cwd=cwd, env=env, shell=False,
            stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **kwargs
        )
    except OSError as exc:
        result.error = "failed to start: %s" % (exc.strerror or exc)
        return result
    out_chunks, err_chunks = [], []
    flags = [False, False]
    t_out = threading.Thread(target=_reader, args=(proc.stdout, max_stdout, out_chunks, 0, flags), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, max_stderr, err_chunks, 1, flags), daemon=True)
    t_out.start()
    t_err.start()
    t_in = None
    if input_bytes is not None:
        t_in = threading.Thread(target=_writer, args=(proc.stdin, input_bytes), daemon=True)
        t_in.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        result.timed_out = True
        _kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    except KeyboardInterrupt:
        _kill_tree(proc)
        raise
    if t_in is not None:
        t_in.join(timeout=10)
    t_out.join(timeout=10)
    t_err.join(timeout=10)
    result.duration_ms = int((time.monotonic() - start) * 1000)
    result.returncode = proc.returncode
    result.stdout = b"".join(out_chunks)
    result.stderr = b"".join(err_chunks)
    result.stdout_truncated, result.stderr_truncated = flags
    return result
