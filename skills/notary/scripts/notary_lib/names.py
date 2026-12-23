"""Names that are never a missing implementation.

Acceptance criteria mention builtins (`ValueError`, `round`), standard-library calls
(`json.loads`), declared dependencies (`requests.get`), literals (`true`, `None`), HTTP terms
(`GET`, `404`), configuration and environment names (`DATABASE_URL`), and plain words (`status`).
None of these is something the repository has to define, so their absence proves nothing.
"""

from __future__ import annotations

import builtins
import json
import keyword
import re
import sys

PY_BUILTINS = set(dir(builtins))
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"typing_extensions"}
JS_GLOBALS = {
    "Object", "Array", "String", "Number", "Boolean", "Symbol", "BigInt", "Math", "JSON", "Date", "RegExp", "Map", "Set",
    "WeakMap", "WeakSet", "Promise", "Proxy", "Reflect", "Intl", "Error", "TypeError", "RangeError", "SyntaxError",
    "ReferenceError", "EvalError", "URIError", "AggregateError", "console", "window", "document", "globalThis", "process",
    "require", "module", "exports", "Buffer", "URL", "URLSearchParams", "fetch", "Request", "Response", "Headers",
    "FormData", "Blob", "File", "setTimeout", "setInterval", "clearTimeout", "clearInterval", "queueMicrotask",
    "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURIComponent", "decodeURIComponent", "localStorage",
    "sessionStorage", "navigator", "location", "history", "crypto", "structuredClone", "atob", "btoa", "Event",
    "CustomEvent", "AbortController", "TextEncoder", "TextDecoder", "Uint8Array", "ArrayBuffer", "DataView", "Function",
    "Infinity", "NaN", "undefined", "arguments", "this", "super",
}
REACT_NAMES = {"useState", "useEffect", "useMemo", "useCallback", "useRef", "useContext", "useReducer", "useLayoutEffect",
               "useId", "useTransition", "Fragment", "createContext", "forwardRef", "memo", "React"}
LITERALS = {"true", "false", "null", "none", "undefined", "nan", "infinity", "nil", "yes", "no", "on", "off"}
HTTP_TERMS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "OK", "HTTP", "HTTPS", "JSON", "XML", "HTML",
              "CSV", "UTF", "API", "URL", "URI", "REST", "SQL", "UNIQUE", "NULL", "NOT", "PRIMARY", "KEY", "INDEX"}
_IMPORT_ALIASES = {
    "beautifulsoup4": "bs4", "pyyaml": "yaml", "pillow": "pil", "scikit_learn": "sklearn", "python_dateutil": "dateutil",
    "opencv_python": "cv2", "protobuf": "google", "python_dotenv": "dotenv", "pyjwt": "jwt", "psycopg2_binary": "psycopg2",
    "msgpack_python": "msgpack", "attrs": "attr", "typing_extensions": "typing_extensions",
}


def _norm(name: str) -> str:
    return re.sub(r"[-.]", "_", name.strip().lower())


def parse_dependencies(files_texts):
    """Declared dependency names from requirements files, pyproject, setup.cfg and package.json."""
    deps = set()
    for rel, text in files_texts.items():
        name = rel.rsplit("/", 1)[-1].lower()
        if re.match(r"^requirements.*\.(?:txt|in)$", name) or name in ("constraints.txt",):
            for line in text.splitlines():
                line = line.split("#", 1)[0].strip()
                if not line or line.startswith("-"):
                    continue
                m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", line)
                if m:
                    deps.add(_norm(m.group(1)))
        elif name == "pyproject.toml":
            in_list = False
            for line in text.splitlines():
                stripped = line.strip()
                if re.match(r"^(?:dependencies|optional-dependencies|requires)\s*=\s*\[", stripped):
                    in_list = True
                if in_list or re.match(r"^\[tool\.poetry\.(?:dev-)?dependencies\]", stripped):
                    for m in re.finditer(r"[\"']([A-Za-z0-9][A-Za-z0-9._-]*)", stripped):
                        deps.add(_norm(m.group(1)))
                    if in_list and "]" in stripped:
                        in_list = False
                m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*=", stripped)
                if m and not stripped.startswith(("name", "version", "description", "python")):
                    deps.add(_norm(m.group(1)))
        elif name == "setup.cfg":
            capture = False
            for line in text.splitlines():
                if re.match(r"^\s*install_requires\s*=", line):
                    capture = True
                    continue
                if capture:
                    if line and not line[0].isspace():
                        capture = False
                        continue
                    m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line)
                    if m:
                        deps.add(_norm(m.group(1)))
        elif name == "package.json":
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                continue
            if isinstance(data, dict):
                for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                    value = data.get(key)
                    if isinstance(value, dict):
                        for dep in value:
                            deps.add(_norm(str(dep).split("/")[-1]))
                            deps.add(_norm(str(dep)))
    deps |= {_IMPORT_ALIASES[d] for d in list(deps) if d in _IMPORT_ALIASES}
    return deps


def classify(name: str, dependencies=frozenset()):
    """Return the external category of a referenced name, or None when it may be repository code."""
    base = name.strip().rstrip("()")
    if not base or not re.match(r"^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*$", base):
        return "not_code"
    first = base.split(".")[0]
    lowered = base.lower()
    if lowered in LITERALS:
        return "literal"
    if base.upper() == base and (base in HTTP_TERMS or first in HTTP_TERMS):
        return "http_or_format_term"
    if first in PY_BUILTINS or keyword.iskeyword(first):
        return "builtin"
    if first in STDLIB:
        return "standard_library"
    if first in JS_GLOBALS:
        return "js_builtin"
    if "react" in dependencies and first in REACT_NAMES:
        return "dependency"
    if _norm(first) in dependencies:
        return "dependency"
    if re.match(r"^[A-Z][A-Z0-9_]*$", first) and len(first) > 1:
        return "config_or_environment"
    if re.match(r"^[a-z]+$", base):
        return "plain_word"
    return None
