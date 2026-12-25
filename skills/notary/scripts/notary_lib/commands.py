"""Test commands: which ones notary accepts, and which files a command runs.

A command is never passed to a shell. It has to start a known test runner, may not carry inline code and may not name
paths outside the repository.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex

from . import provenance as prov
from .common import UsageError
from .fsguard import safe_rel

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "cmd", "powershell", "pwsh", "busybox", "ash"}
LAUNCHERS = {
    "env", "nohup", "xargs", "timeout", "gtimeout", "nice", "ionice", "wsl", "conhost", "start", "sudo", "doas",
    "runas", "su", "chroot", "strace", "ltrace", "time", "watch", "setsid", "stdbuf", "unbuffer", "script", "flock",
    "chrt", "taskset", "caffeinate", "systemd-run", "firejail", "nsenter", "unshare", "explorer",
}
_META = re.compile(r"[;|&<>`$\n\r]")
_PYTHON = re.compile(r"^(?:python|pythonw|py)(?:\d+(?:\.\d+)*t?)?$")
PYTHON_MODULE_RUNNERS = {"pytest", "unittest", "nose2"}
JS_RUNNERS = {"jest", "vitest", "mocha", "ava", "playwright"}
NPM_LIKE = {"npm", "pnpm", "yarn"}
NPX_LIKE = {"npx", "pnpx", "bunx"}
OTHER_RUNNERS = {
    ("go", "test"), ("cargo", "test"), ("dotnet", "test"), ("mvn", "test"), ("mvn", "verify"), ("gradle", "test"),
    ("gradlew", "test"), ("rspec", None), ("pytest", None), ("py.test", None), ("jest", None), ("vitest", None),
    ("mocha", None), ("ava", None),
}


# -- validation ----------------------------------------------------------------------------------
def exe_name(token):
    name = os.path.basename(token.replace("\\", "/")).lower()
    return re.sub(r"\.(?:exe|cmd|bat|com|ps1)$", "", name)


def _path_outside(repo_root, value):
    if not value or value.startswith("-") or "::" in value:
        return False
    looks_like_path = "/" in value or "\\" in value or value.startswith(".") or bool(
        re.search(r"\.(?:py|[cm]?[jt]sx?|sh)$", value))
    if not looks_like_path:
        return False
    if os.path.isabs(value) or re.match(r"^[A-Za-z]:[/\\]", value):
        target = os.path.realpath(value)
    else:
        target = os.path.realpath(os.path.join(repo_root, value))
    root = os.path.normcase(os.path.realpath(repo_root))
    norm = os.path.normcase(target)
    return not (norm == root or norm.startswith(root.rstrip("\\/") + os.sep))


def interpreter_options(argv):
    """[(position, option, value)] of a Python command, up to what it runs: "c", "m" or "script"."""
    out, i = [], 1
    while i < len(argv):
        arg = argv[i]
        if arg == "-" or not arg.startswith("-"):
            return out + [(i, "script", arg)]
        if arg.startswith("--"):
            out.append((i, arg, ""))
        for pos, ch in enumerate("" if arg.startswith("--") else arg[1:], start=2):
            value = (arg[pos:] or (argv[i + 1] if i + 1 < len(argv) else "")) if ch in "cmWXQ" else ""
            out.append((i, ch, value))
            if ch in "cm":
                return out
            if ch in "WXQ":
                i += 0 if arg[pos:] else 1
                break
        i += 1
    return out


def _check_python(argv, allow_any):
    for _, option, value in interpreter_options(argv):
        if option == "c":
            raise UsageError("--command may not run inline code (python -c)",
                             "run a test runner instead, for example python -m pytest")
        if option == "X" and value.partition("=")[0] == "pycache_prefix":
            raise UsageError("--command may not choose where compiled Python files are read from (-X pycache_prefix)",
                             "leave the option out; notary uses an empty folder of its own")
        if option == "m":
            module = value.split(".")[0]
            if module in PYTHON_MODULE_RUNNERS:
                return module
            if allow_any:
                return "python_module"
            raise UsageError("--command runs python -m %s, which is not a known test runner" % value[:40],
                             "use python -m pytest or python -m unittest, or pass --allow-any-command")
        if option == "script":
            if value == "-":
                raise UsageError("--command may not read a script from standard input (python -)")
            if allow_any:
                return "python_script"
            raise UsageError("--command runs the script %s, which is not a known test runner" % value[:60],
                             "use python -m pytest or python -m unittest, or pass --allow-any-command")
    raise UsageError("--command starts python without a test runner")


def own_bytecode(argv, folder):
    """The same command with notary's folder for compiled files (see runfiles), which -E and -I would hide and -B leave empty."""
    if not _PYTHON.match(exe_name(argv[0])):
        return list(argv)
    options, out = interpreter_options(argv), list(argv)
    for at in {at for at, option, _ in options if option == "B"}:
        out[at] = out[at].replace("B", "", 1)
    at = options[-1][0]
    return [a for a in out[:at] if a != "-"] + ["-X", "pycache_prefix=" + folder, out[at]] + out[at + 1:]


_PYTEST_VALUE_SHORT = set("kmpcoWrn")


def _pytest_options(args):
    """(option, value) pairs for pytest's -p, -o/--override-ini and -c/--config-file, short clusters included."""
    out = []
    longs = {"--override-ini": "o", "--config-file": "c"}
    i = 0
    while i < len(args):
        arg = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if arg in longs:
            out.append((longs[arg], nxt))
            i += 2
            continue
        long_hit = next((k for k in longs if arg.startswith(k + "=")), None)
        if long_hit:
            out.append((longs[long_hit], arg[len(long_hit) + 1:]))
        elif arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            for pos, ch in enumerate(arg[1:], start=1):
                if ch in _PYTEST_VALUE_SHORT:
                    rest = arg[pos + 1:]
                    if ch in "poc":
                        out.append((ch, rest.lstrip("=") if rest else nxt))
                    if not rest:
                        i += 1
                    break
        i += 1
    return out


def _check_pytest(argv, allow_any):
    for option, value in _pytest_options(runner_args(argv)):
        if option == "p" and not value.startswith("no:") and not allow_any:
            raise UsageError("--command loads the pytest plugin %r, which runs code before any test" % value[:60],
                             "remove -p (plugins disabled with -p no:NAME are fine), or pass --allow-any-command "
                             "after reviewing the plugin")
        if option == "o":
            key, _, setting = value.partition("=")
            if key.strip() in ("addopts", "required_plugins") or re.search(r"(?:^|\s)-p", setting):
                if not allow_any:
                    raise UsageError("--command overrides the pytest option %s, which can load plugins" % key.strip()[:40],
                                     "put test options on the command line instead")


def reads_language(argv):
    """notary reads the language of these tests, so finding no test file at all means that something is wrong."""
    exe = exe_name(argv[0])
    return bool(_PYTHON.match(exe)) or exe in ("pytest", "py.test", "node", "nodejs") or exe in NPX_LIKE


def config_files(argv):
    """Runner configuration files named on the command line; they are harness files for the trust check."""
    exe = exe_name(argv[0])
    args = runner_args(argv)
    found = []
    if _PYTHON.match(exe) or exe in ("pytest", "py.test"):
        found = [v for o, v in _pytest_options(args) if o == "c" and v]
    else:
        for i, arg in enumerate(args):
            if arg in ("--config", "-c") and i + 1 < len(args):
                found.append(args[i + 1])
            elif arg.startswith("--config="):
                found.append(arg.split("=", 1)[1])
    return [rel for rel in (safe_rel(f) for f in found) if rel]


def parse_command(raw: str, allow_any: bool = False, repo_root: str = "."):
    """Parse one --command value into (argv, runner). Raises UsageError with remediation."""
    if not isinstance(raw, str) or not raw.strip():
        raise UsageError("empty --command value")
    if len(raw) > 8192:
        raise UsageError("--command value is too long")
    try:
        argv = shlex.split(raw, posix=True)
    except ValueError as exc:
        raise UsageError("cannot parse --command %r: %s" % (raw[:80], exc),
                         "balance the quotes; backslashes are escape characters, so use forward slashes in paths")
    if not argv:
        raise UsageError("empty --command value")
    if len(argv) > 128 or any(len(a) > 4096 for a in argv):
        raise UsageError("--command has too many or too long arguments")
    if argv[0].startswith("-"):
        raise UsageError("--command must start with a program, not an option (%s)" % argv[0][:40])
    bad = [a for a in argv if _META.search(a)]
    if bad:
        raise UsageError("--command contains a shell metacharacter in %r; commands run without a shell" % bad[0][:40],
                         "pass each command separately with its own --command and avoid ; | & < > ` $")
    exe = exe_name(argv[0])
    if exe in SHELLS:
        raise UsageError("--command may not start a shell (%s)" % exe,
                         "run the test runner directly, for example --command \"python -m pytest tests\"")
    if exe in LAUNCHERS:
        raise UsageError("--command may not use the launcher %s" % exe, "run the test runner directly")
    for value in argv[1:]:
        candidate = value.split("=", 1)[1] if value.startswith("-") and "=" in value else value
        if _path_outside(repo_root, candidate):
            raise UsageError("--command refers to a path outside the repository: %s" % candidate[:80])
    runner = None
    if _PYTHON.match(exe):
        runner = _check_python(argv, allow_any)
    elif exe in ("node", "nodejs"):
        for arg in argv[1:]:
            if arg in ("--eval", "--print") or arg.startswith(("--eval=", "--print=")) or (
                    re.match(r"^-[a-zA-Z]+$", arg) and re.search(r"[ep]", arg[1:])):
                raise UsageError("--command may not run inline code (node %s)" % arg[:20])
        runner = "node_test" if "--test" in argv[1:] else None
    elif exe in NPX_LIKE:
        if any(a in ("-c", "--call") or a.startswith("--call=") for a in argv[1:]):
            raise UsageError("--command may not pass a command string to %s" % exe)
        rest = [a for a in argv[1:] if not a.startswith("-")]
        runner = rest[0] if rest and exe_name(rest[0]) in JS_RUNNERS else None
    elif exe in NPM_LIKE:
        sub = argv[1] if len(argv) > 1 else ""
        script = argv[2] if len(argv) > 2 else ""
        if sub in ("test", "t", "tst") or (sub in ("run", "run-script") and script.startswith("test")):
            runner = "package_script"
        elif exe == "yarn" and sub in JS_RUNNERS:
            runner = sub
        elif exe == "pnpm" and sub == "exec" and script in JS_RUNNERS:
            runner = script
    elif exe in ("deno", "bun"):
        if len(argv) > 1 and argv[1] in ("eval", "-e", "--eval"):
            raise UsageError("--command may not run inline code (%s %s)" % (exe, argv[1]))
        runner = exe + "_test" if len(argv) > 1 and argv[1] == "test" else None
    else:
        sub = argv[1] if len(argv) > 1 else None
        if (exe, sub) in OTHER_RUNNERS or (exe, None) in OTHER_RUNNERS:
            runner = exe
    if runner in ("pytest", "py.test") or exe in ("pytest", "py.test"):
        _check_pytest(argv, allow_any)
    if runner is None:
        if not allow_any:
            raise UsageError("--command %r is not a known test runner" % exe,
                             "use pytest, python -m unittest, jest, vitest, npm test, node --test, go test or "
                             "cargo test, or pass --allow-any-command after reviewing the command")
        runner = "unrecognized"
    return argv, runner


def runner_args(argv):
    """Arguments that belong to the test runner (after ``python -m pytest`` or ``npx jest``)."""
    exe = exe_name(argv[0])
    if _PYTHON.match(exe):
        for i, arg in enumerate(argv[1:], start=1):
            if arg.startswith("-") and not arg.startswith("--") and arg.endswith("m"):
                return argv[i + 2:]
            if arg.startswith("-") and not arg.startswith("--") and "m" in arg[1:]:
                return argv[i + 1:]
        return argv[1:]
    if exe in NPX_LIKE or (exe in NPM_LIKE and len(argv) > 1 and argv[1] in ("exec",)):
        for i, arg in enumerate(argv[1:], start=1):
            if exe_name(arg) in JS_RUNNERS:
                return argv[i + 1:]
    return argv[1:]


# -- what a command runs ---------------------------------------------------------------------------
# How a runner reads the word after an option: options that stand alone and options that take the word as their value,
# as (letters, long names). After any other option the word can be either.
_ALONE = {
    "pytest": ("xvqslh", "verbose quiet exitfirst lf last-failed ff failed-first nf new-first sw stepwise sw-skip stepwise-skip "
                         "showlocals no-header no-summary no-cov strict strict-markers strict-config disable-warnings "
                         "disable-pytest-warnings cache-clear runxfail full-trace noconftest doctest-modules setup-show"),
    "unittest": ("vqfcbh", "verbose quiet failfast catch buffer locals"),
    "js": ("iob", "runInBand ci coverage silent verbose passWithNoTests bail forceExit detectOpenHandles runTestsByPath test no-warnings"),
}
_WITH_VALUE = {
    "pytest": ("kmpcoWrn", "ignore ignore-glob deselect rootdir confcutdir basetemp config-file override-ini junitxml junit-xml maxfail "
                           "durations verbosity capture show-capture tb color import-mode log-level log-cli-level cov-report "
                           "cov-config cov-fail-under numprocesses dist timeout reruns"),
    "unittest": ("kpts", "pattern top-level-directory start-directory durations"),
    "js": ("tcwrgR", "config testNamePattern test-name-pattern testTimeout maxWorkers reporter reporters environment require import "
                     "loader grep project setupFiles globalSetup testPathIgnorePatterns"),
}
_LEFT_OUT = {"ignore", "ignore-glob", "deselect", "testPathIgnorePatterns"}
# Options that leave out tests of the files a command runs.
_PICKS = {
    "pytest": set("k m deselect ignore ignore-glob lf last-failed sw stepwise sw-skip stepwise-skip o override-ini".split()),
    "unittest": {"k", "p", "pattern"},
    "js": set("t testNamePattern test-name-pattern test-skip-pattern test-only test-shard shard g grep f fgrep invert o changed onlyChanged onlyFailures only-failures "
              "lastCommit findRelatedTests testPathPattern testPathPatterns testPathIgnorePatterns exclude project selectProjects ignoreProjects".split()),
}
_SETUP_KEYS = re.compile(
    r"""["']?\b(?:setupFiles(?:AfterEnv)?|globalSetup|globalTeardown|reporters?|testEnvironment|environment|snapshotSerializers|"""
    r"""snapshotResolver|testRunner|testResultsProcessor|runner|transform|resolver|require|import|file)["']?\s*[:=]\s*"""
    r"""(\[[^\]]*\]|\{[^{}]*\}|"[^"]*"|'[^']*'|`[^`]*`)""")


def _family(argv):
    exe = exe_name(argv[0])
    if _PYTHON.match(exe):
        module = next((v for _, o, v in interpreter_options(argv) if o == "m"), "").split(".")[0]
        return module if module in ("pytest", "unittest") else None
    if exe in ("pytest", "py.test"):
        return "pytest"
    js = exe in JS_RUNNERS or (exe in ("node", "nodejs") and "--test" in argv) or (exe in NPX_LIKE and any(exe_name(a) in JS_RUNNERS for a in argv[1:]))
    return "js" if js else None


def _words(argv):
    """(words that name tests, [(option, value)], words that can be either, all options) of a command with a known runner."""
    family, args = _family(argv), runner_args(argv)
    letters, names = _ALONE[family][0], set(_ALONE[family][1].split())
    value_letters, value_names = _WITH_VALUE[family][0], set(_WITH_VALUE[family][1].split())
    words, values, either, options, i = [], [], [], set(), 0
    while i < len(args):
        word, i = args[i], i + 1
        if word == "--":
            words += args[i:]
            break
        if not word.startswith("-") or word == "-":
            words.append(word)
            continue
        if word.startswith("--"):
            name, given, value = word[2:].partition("=")
            takes, alone = name in value_names, name in names
        else:
            rest = word[1:].lstrip(letters)
            options.update(word[1:len(word) - len(rest)])
            name, value = rest[:1], rest[1:].lstrip("=")
            takes, alone, given = name in value_letters and bool(name), not name, value
        options.update({name} - {""})
        if given:
            values.append((name, value))
        elif not alone and i < len(args) and (takes or not args[i].startswith("-")):
            values.append((name, args[i]))
            if not takes:
                either.append(args[i])
            i += 1
    if family == "unittest":
        words += [v for o, v in values if o in ("s", "start-directory")]
    if words and words[0] in ("discover", "run", "test"):
        words = words[1:]
    return words, values, either, options


def start_folders(argv):
    """The words of a unittest command that can be the folder where it starts looking for tests."""
    return [f for f in (safe_rel(w) for w in _words(argv)[0]) if f]


def _as_path(index, word):
    """The file or folder of the repository that a word means, as a path or as a dotted name. "." is all of it."""
    if word.rstrip("/") in (".", ""):
        return "."
    rel = safe_rel(word.split("::")[0])
    if rel and (rel in index.file_set or index.fs.isdir(rel)):
        return rel
    parts = word.split(".") if re.match(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$", word) else []
    for n in range(len(parts), 0, -1):
        base = "/".join(parts[:n])
        if base + ".py" in index.file_set:
            return base + ".py"
        if index.fs.isdir(base):
            return base
    return None


def scope_paths(index, argv):
    """(files and folders the command limits the run to, whether that is certain). No paths means all tests."""
    if _family(argv) is None:
        return [], True
    words, _, either, _ = _words(argv)
    paths = [_as_path(index, w) for w in words]
    if None in paths or any(_family(argv) == "js" or _as_path(index, w) for w in either):
        return [], False
    return ([], True) if "." in paths else (sorted(set(paths)), True)


def test_files_in_scope(index, argv):
    """(scope, test files the command can run). Every ``conftest.py`` counts."""
    scope, _ = scope_paths(index, argv)
    anywhere = _family(argv) == "js"  # JavaScript runners look for the word anywhere in a path
    files = {rel for rel, a in list(index.py.items()) + list(index.js.items()) if a.is_test and (
        not scope or rel.rsplit("/", 1)[-1] == "conftest.py"
        or any(rel == p or rel.startswith(p + "/") or (anywhere and p in rel) for p in scope))}
    return scope, sorted(files)


def picks_by_name(index, argv):
    """Whether the command selects tests inside the files it runs, so that others in the same files can be left out."""
    family, args = _family(argv), runner_args(argv)
    if family is None:  # npm test -- -t name
        return bool({a.lstrip("-").split("=", 1)[0] for a in args if a.startswith("-")} & set().union(*_PICKS.values()))
    words, _, _, options = _words(argv)
    if options & _PICKS[family] or any("::" in a for a in args):
        return True
    paths = [(w, _as_path(index, w) or "") for w in words if family == "unittest" and not w.endswith(".py")]
    return any(path.endswith(".py") and path.count("/") < w.count(".") for w, path in paths)  # tests.test_cart.CartTest


def takes_whole_files(index, argv):
    """Whether the command names files and folders at most, so that the project's own settings decide which tests in them run."""
    family = _family(argv)
    if family is None:
        words = [a for a in argv[1:] if not a.startswith("-") and a not in ("run", "run-script")]
        return exe_name(argv[0]) in NPM_LIKE and len(words) == 1 and "--" not in argv
    known = {*_ALONE[family][0], *_ALONE[family][1].split(), *_WITH_VALUE[family][0], *_WITH_VALUE[family][1].split()}
    return not picks_by_name(index, argv) and scope_paths(index, argv)[1] and _words(argv)[3] <= known


def is_full_suite(index, argv, scope):
    if picks_by_name(index, argv):
        return False
    if not scope_paths(index, argv)[1]:
        return False
    if scope:
        test_files = [rel for rel, a in list(index.py.items()) + list(index.js.items()) if a.is_test and a.tests]
        return all(any(rel == p or rel.startswith(p + "/") for p in scope) for rel in test_files)
    return True


def _code_named(index, name, folder="", folders=False):
    """The code file of the repository that an option or a setting names, as a path or as a Python module."""
    name = name.replace("<rootDir>/", "").strip("\"'` ")
    if not name or name.startswith("-"):
        return None
    for start in dict.fromkeys((folder, "")):
        rel = posixpath.normpath(posixpath.join(start, name))
        found = rel if rel in index.py else index._js_candidate(rel)
        if found and (found in index.py or found in index.js) and (folders or not found.startswith(rel + "/")):
            return found
    return index.resolve_py(name) if re.match(r"^[A-Za-z_][\w.]*$", name) else None


def setup_files(index, argv):
    """Files that run with the tests because the command, a setting or ``pytest_plugins`` names them."""
    found = set(config_files(argv))
    if _family(argv):
        found |= {_code_named(index, v) for o, v in _words(argv)[1] if o not in _LEFT_OUT}
    for analysis in index.py.values():
        found |= {index.resolve_py(name) for name in analysis.plugins}
    for rel, text in index.configs.items():
        if not prov.is_harness(rel):
            continue
        folder, _, base = rel.rpartition("/")
        if base in prov.SHARED_CONFIG:
            text = prov.test_sections(rel, text) or ""
        if base == "package.json":
            sections = json.loads(text) if text else {}
            found |= {_code_named(index, w, folder) for line in (sections.get("scripts") or {}).values() for w in re.split(r"[\s=]+", str(line))}
            text = json.dumps({k: sections[k] for k in ("jest", "vitest", "mocha", "ava") if k in sections})
        elif base.endswith((".ini", ".cfg", ".toml")):
            found |= {index.resolve_py(name) for name in re.findall(r"(?:^|[\s\"'=\[,])-p[\s\"',=]*(?!no:)([A-Za-z_][\w.]*)", text)}
        elif base.endswith((".yml", ".yaml")):
            found |= {_code_named(index, w, folder, True) for w in re.findall(r"[\w./-]+", text)}
        for value in _SETUP_KEYS.findall(text):
            found |= {_code_named(index, name, folder, True) for name in re.findall(r"""["'`]([^"'`]+)["'`]""", value)}
    return found - {None}
