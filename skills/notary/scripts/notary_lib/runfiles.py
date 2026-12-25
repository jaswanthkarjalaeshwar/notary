"""What a test run really used, compared with the files under review.

A run can use other files than the ones a reviewer sees. Git may ignore a file the tests load, compiled bytecode may
differ from its source, another copy of the package may be imported in place of the repository, and settings above the
repository may apply.

notary gives the runs an empty folder for compiled Python files. Compiled files that lie around are then not used, and
every module that any process of a run loads leaves an entry in that folder, which names its source file. Library files
stay there for the next command, so Python compiles them only once.
"""

from __future__ import annotations

import os
import posixpath
import re

from .fsguard import norm

_PYTEST_FILES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_PYTEST_SECTIONS = {"pyproject.toml": "[tool.pytest", "tox.ini": "[pytest]", "setup.cfg": "[tool:pytest]"}
_INSTALLED = re.compile(r"/(?:site|dist)-packages/", re.I)
RECORD_OFF = re.compile(r"\b(?:dont_write_bytecode|pycache_prefix)\b")


def _key(path):
    """A path in the form the bytecode folder uses: absolute, without the drive."""
    return os.path.normcase(os.path.splitdrive(path)[1]).replace("\\", "/").rstrip("/")


def loaded(cache):
    """Source files the run loaded: {path in the form of ``_key``, without its ending: compiled file}."""
    out = {}
    for folder, _, names in os.walk(cache):
        place = os.path.relpath(folder, cache).replace("\\", "/")
        out.update({_key("/%s/%s" % (place, n.split(".")[0])): os.path.join(folder, n) for n in names if n.endswith(".pyc")})
    return out


def forget(seen, index, root):
    """Remove what the next command has to load itself: files of the repository, installed copies of them and conftest files."""
    own = {m.replace(".", "/").lower() for a in index.py.values() for m in a.module_names}
    inside = set(_inside(seen, root).values())
    for path, compiled in seen.items():
        at = [m.end() for m in _INSTALLED.finditer(path)]
        module = path[at[-1]:].lower() if at else None
        if path.endswith("/conftest") or (path in inside and not at) or (at and (module in own or module.rpartition("/__init__")[0] in own)):
            try:
                os.remove(compiled)
            except OSError:
                continue


def _inside(seen, root):
    """The loaded files that lie in the repository, as {relative path without ending: key}."""
    bases = {_key(root) + "/", _key(norm(root)) + "/"}
    return {p[len(b):]: p for p in seen for b in bases if p.startswith(b)}


def in_repository(seen, index, root):
    """Repository files the run loaded: ({the ones notary read}, [the ones it did not]). Python environments do not count."""
    listed = {os.path.normcase(f[:-3]).replace("\\", "/"): f for f in index.files if f.lower().endswith(".py")}
    pythons = {p[:-len("encodings/__init__")] for p in seen if p.endswith("/encodings/__init__")}
    known, out = set(), []
    for rel, path in sorted(_inside(seen, root).items()):
        if rel in listed:
            known.add(listed[rel])
        if rel in listed or _INSTALLED.search("/" + rel) or ".egg/" in rel or any(path.startswith(p) for p in pythons):
            continue
        folder, own = posixpath.dirname(rel), False
        while folder and not own:
            own, folder = os.path.exists(os.path.join(root, folder, "pyvenv.cfg")), posixpath.dirname(folder)
        if not own:
            out.append(rel + ".py")
    return known, out


def _source(path):
    """Bytes of a loaded file. Its drive is not recorded, so the likely ones are tried."""
    import sys
    for drive in dict.fromkeys([os.path.splitdrive(os.getcwd())[0], os.path.splitdrive(sys.executable)[0], os.environ.get("SystemDrive", "")]):
        try:
            with open(drive + path + ".py", "rb") as handle:
                return handle.read(8 * 1024 * 1024).replace(b"\r\n", b"\n")
        except OSError:
            continue
    return None


def other_copies(seen, index, root, files):
    """Files among ``files`` of which another copy was loaded instead, where the copy differs from the repository.

    It can be an installed copy, or one from any folder that the environment or an editable install puts on the path.
    """
    inside, by_name = _inside(seen, root), {}
    outside = seen.keys() - set(inside.values())
    for path in outside:
        by_name.setdefault(path.rpartition("/")[2], []).append(path)
    imported = {name for a in index.py.values() for i in a.imports if i["module"] for name in (i["module"], "%s.%s" % (i["module"], i["name"]))}
    known = []  # (file, name under which Python looks for it, whether an import says that name)
    for rel in sorted(files):
        analysis = index.py.get(rel)
        if analysis is not None and os.path.normcase(rel[:-3]).replace("\\", "/") not in inside:
            ending = "/__init__" if rel.endswith("__init__.py") else ""
            known += [(rel, os.path.normcase(module.replace(".", "/") + ending).replace("\\", "/"), module in imported) for module in analysis.module_names]
    # The folders on the path that modules of the repository came from. One inside a package or with Python's own library is none.
    places = {p[:m.end()] for p in outside for m in _INSTALLED.finditer(p)}
    places |= {p[:-len(name)] for _, name, says in known if says for p in by_name.get(name.rpartition("/")[2], ()) if p.endswith("/" + name)}
    places = {p for p in places if p + "__init__" not in seen and p + "encodings/__init__" not in seen}

    def differs(rel, path):
        data = index.fs.read(rel)
        return data is None or _source(path) != data.replace(b"\r\n", b"\n")

    return sorted({rel for rel, name, _ in known for place in places if place + name in outside and differs(rel, place + name)})


def _has_settings(folder):
    for name in _PYTEST_FILES:
        if os.path.isfile(os.path.join(folder, name)):
            return os.path.join(folder, name)
    for name, section in _PYTEST_SECTIONS.items():
        try:
            with open(os.path.join(folder, name), "rb") as handle:
                if section in handle.read(1024 * 1024).decode("utf-8", "replace"):
                    return os.path.join(folder, name)
        except OSError:
            continue
    return None


def settings_above(root, scope, seen):
    """pytest settings and conftest files from folders above the repository that this run used."""
    folder = root
    if scope:
        folder = os.path.join(root, *posixpath.commonpath(scope).split("/"))
        folder = folder if os.path.isdir(folder) else os.path.dirname(folder)
    found, top = None, os.path.normcase(root)
    while found is None and os.path.dirname(folder) != folder:
        found, folder = _has_settings(folder), os.path.dirname(folder)
    out = [found] if found and not os.path.normcase(found).startswith(top.rstrip("\\/") + os.sep) else []
    folder = os.path.dirname(root)
    while True:
        if _key(os.path.join(folder, "conftest")) in seen:
            out.append(os.path.join(folder, "conftest.py"))
        if os.path.dirname(folder) == folder:
            return out
        folder = os.path.dirname(folder)
