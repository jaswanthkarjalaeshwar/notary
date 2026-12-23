"""Static analysis of JavaScript and TypeScript with a small tokenizer.

This is not a full parser. It recognises the declarations, imports,
exports, tests, routes and calls that notary needs, and degrades to partial
results (with a parse note) on syntax it does not understand. No code is
executed.
"""

from __future__ import annotations

import re

from .pyscan import RUNNER_OUTPUT, logic_name, _CREDENTIAL_ENV, _MOCK_NAME, _SENSITIVE_PATH, _TODO, _LOREM

JS_EXTENSIONS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
_JSX_EXTENSIONS = (".js", ".jsx", ".tsx", ".mjs")
_PUNCT = sorted([
    ">>>=", "...", "===", "!==", "**=", "<<=", ">>=", ">>>", "&&=", "||=", "??=",
    "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=",
    "|=", "^=", "<<", ">>", "**",
    "{", "}", "(", ")", "[", "]", ";", ",", "<", ">", "+", "-", "*", "/", "%", "&", "|", "^", "!", "~",
    "?", ":", "=", ".", "@", "#",
], key=len, reverse=True)
_REGEX_PREV_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case",
                        "do", "else", "yield", "await"}
_JSX_PREV_KEYWORDS = {"return", "yield", "await", "default", "case", "else", "do"}
_JSX_PREV_PUNCT = {"(", ",", "=", ":", "[", "!", "&&", "||", "??", "?", "{", "}", ";", "=>"}
_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "delete", "void", "throw",
    "case", "do", "else", "yield", "await", "import", "export", "class", "const", "let", "var", "try", "finally",
    "super", "this", "with", "in", "of", "instanceof",
}
TEST_FNS = {"it", "test", "xit", "xtest", "fit", "ftest", "specify"}
SUITE_FNS = {"describe", "xdescribe", "fdescribe", "context", "suite"}
_MATCHER_LITERALS = {"true", "false", "null", "undefined"}
_JS_BUILTINS = {
    "expect", "assert", "console", "JSON", "Math", "Object", "Array", "String", "Number", "Boolean", "Promise",
    "Date", "Symbol", "Map", "Set", "parseInt", "parseFloat", "isNaN", "RegExp", "Error", "describe", "it",
    "test", "require", "jest", "vi", "beforeEach", "afterEach", "beforeAll", "afterAll", "setTimeout",
}
_NETWORK_MODULES = {"http", "https", "net", "dgram", "tls", "node:http", "node:https", "node:net", "node:dgram",
                    "node:tls", "axios", "node-fetch", "undici", "got", "ws", "request", "superagent"}
_PROCESS_MODULES = {"child_process", "node:child_process", "execa", "shelljs"}


class Tok:
    __slots__ = ("type", "value", "line")

    def __init__(self, type_, value, line):
        self.type = type_
        self.value = value
        self.line = line

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Tok(%s,%r,%d)" % (self.type, self.value, self.line)


class _Tokenizer:
    def __init__(self, src: str, jsx: bool, max_tokens: int = 400_000):
        self.s = src
        self.n = len(src)
        self.i = 0
        self.line = 1
        self.jsx = jsx
        self.toks = []
        self.comments = []
        self.max_tokens = max_tokens
        self.error = None
        self.depth_guard = 0

    def run(self):
        if self.s.startswith("#!"):
            end = self.s.find("\n")
            self.i = self.n if end < 0 else end
        try:
            self._js(stop_brace=False)
        except (IndexError, RecursionError, ValueError) as exc:
            self.error = "tokenizer stopped at line %d: %s" % (self.line, type(exc).__name__)
        return self.toks, self.comments, self.error

    def _prev(self):
        return self.toks[-1] if self.toks else None

    def _emit(self, type_, value, line):
        self.toks.append(Tok(type_, value, line))
        if len(self.toks) > self.max_tokens:
            raise ValueError("token budget")

    def _regex_allowed(self):
        prev = self._prev()
        if prev is None:
            return True
        if prev.type == "punct":
            return prev.value not in (")", "]", "}")
        if prev.type == "id":
            return prev.value in _REGEX_PREV_KEYWORDS
        return False

    def _jsx_allowed(self):
        if not self.jsx:
            return False
        prev = self._prev()
        if prev is None:
            return True
        if prev.type == "punct":
            return prev.value in _JSX_PREV_PUNCT
        if prev.type == "id":
            return prev.value in _JSX_PREV_KEYWORDS
        return False

    def _looks_like_jsx(self):
        j = self.i + 1
        if j >= self.n:
            return False
        ch = self.s[j]
        if ch == ">":
            return True  # fragment
        if not (ch.isalpha() or ch == "_"):
            return False
        k = j
        while k < self.n and (self.s[k].isalnum() or self.s[k] in "_$.-:"):
            k += 1
        rest = self.s[k:k + 12].lstrip()
        if rest.startswith(",") or rest.startswith("extends "):
            return False  # TypeScript generic
        return True

    def _js(self, stop_brace: bool):
        depth = 0
        s = self.s
        self.depth_guard += 1
        if self.depth_guard > 200:
            raise RecursionError("nesting")
        try:
            while self.i < self.n:
                ch = s[self.i]
                if ch == "\n":
                    self.line += 1
                    self.i += 1
                    continue
                if ch in " \t\r\f\v ﻿":
                    self.i += 1
                    continue
                if ch == "/" and s.startswith("//", self.i):
                    end = s.find("\n", self.i)
                    end = self.n if end < 0 else end
                    self.comments.append((self.line, s[self.i + 2:end].strip()))
                    self.i = end
                    continue
                if ch == "/" and s.startswith("/*", self.i):
                    end = s.find("*/", self.i + 2)
                    end = self.n if end < 0 else end
                    text = s[self.i + 2:end]
                    self.comments.append((self.line, text.strip()[:500]))
                    self.line += text.count("\n")
                    self.i = end + 2
                    continue
                if ch in "'\"":
                    self._string(ch)
                    continue
                if ch == "`":
                    self._template()
                    continue
                if ch.isdigit() or (ch == "." and self.i + 1 < self.n and s[self.i + 1].isdigit()):
                    m = re.compile(r"0[xXoObB][0-9a-fA-F_]+n?|[0-9][0-9_]*(?:\.[0-9_]*)?(?:[eE][+-]?[0-9]+)?n?|\.[0-9]+(?:[eE][+-]?[0-9]+)?").match(s, self.i)
                    text = m.group(0) if m else ch
                    self._emit("num", text, self.line)
                    self.i += len(text)
                    continue
                if ch.isalpha() or ch in "_$" or ord(ch) > 127:
                    j = self.i + 1
                    while j < self.n and (s[j].isalnum() or s[j] in "_$" or ord(s[j]) > 127):
                        j += 1
                    self._emit("id", s[self.i:j], self.line)
                    self.i = j
                    continue
                if ch == "/" and self._regex_allowed():
                    if self._regex():
                        continue
                if ch == "<" and self._jsx_allowed() and self._looks_like_jsx():
                    self._jsx_element()
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    if stop_brace and depth == 0:
                        self.i += 1
                        return
                    depth -= 1
                for p in _PUNCT:
                    if s.startswith(p, self.i):
                        self._emit("punct", p, self.line)
                        self.i += len(p)
                        break
                else:
                    self.i += 1
        finally:
            self.depth_guard -= 1

    def _string(self, quote):
        s = self.s
        j = self.i + 1
        out = []
        while j < self.n:
            c = s[j]
            if c == "\\" and j + 1 < self.n:
                if s[j + 1] == "\n":
                    self.line += 1
                out.append(s[j + 1])
                j += 2
                continue
            if c == quote:
                j += 1
                break
            if c == "\n":
                break
            out.append(c)
            j += 1
        self._emit("str", "".join(out), self.line)
        self.i = j

    def _template(self):
        s = self.s
        start_line = self.line
        j = self.i + 1
        out = []
        inner = []
        while j < self.n:
            c = s[j]
            if c == "\\" and j + 1 < self.n:
                out.append(s[j + 1])
                j += 2
                continue
            if c == "`":
                j += 1
                break
            if c == "$" and j + 1 < self.n and s[j + 1] == "{":
                out.append("${}")
                # Capture the embedded expression and tokenize it afterwards.
                k = j + 2
                depth = 1
                while k < self.n and depth:
                    if s[k] == "{":
                        depth += 1
                    elif s[k] == "}":
                        depth -= 1
                    elif s[k] in "'\"`":
                        q = s[k]
                        k += 1
                        while k < self.n and s[k] != q:
                            k += 2 if s[k] == "\\" else 1
                    k += 1
                inner.append((self.line + s[self.i:j].count("\n"), s[j + 2:k - 1]))
                j = k
                continue
            out.append(c)
            j += 1
        text = s[self.i:j]
        self._emit("tmpl", "".join(out), start_line)
        self.line += text.count("\n")
        self.i = j
        for line, expr in inner:
            sub = _Tokenizer(expr, self.jsx, max_tokens=50_000)
            sub.line = line
            sub.depth_guard = self.depth_guard
            toks, comments, _ = sub.run()
            self.toks.extend(toks)
            self.comments.extend(comments)

    def _regex(self):
        s = self.s
        j = self.i + 1
        in_class = False
        while j < self.n:
            c = s[j]
            if c == "\n":
                return False
            if c == "\\":
                j += 2
                continue
            if c == "[":
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                j += 1
                while j < self.n and s[j].isalpha():
                    j += 1
                self._emit("regex", s[self.i:j], self.line)
                self.i = j
                return True
            j += 1
        return False

    def _jsx_element(self):
        """Consume one JSX element starting at '<'. Emits a 'jsx' token with the tag name."""
        s = self.s
        self.i += 1  # '<'
        name_start = self.i
        while self.i < self.n and (s[self.i].isalnum() or s[self.i] in "_$.-:"):
            self.i += 1
        tag = s[name_start:self.i]
        self._emit("jsx", tag.split(".")[0] if tag else "", self.line)
        # Attributes.
        while self.i < self.n:
            c = s[self.i]
            if c == "\n":
                self.line += 1
                self.i += 1
            elif c in " \t\r":
                self.i += 1
            elif c == "/" and s.startswith("/>", self.i):
                self.i += 2
                return
            elif c == ">":
                self.i += 1
                break
            elif c in "'\"":
                self._string(c)
                self.toks.pop()
            elif c == "{":
                self.i += 1
                self._js(stop_brace=True)
            else:
                self.i += 1
        # Children.
        while self.i < self.n:
            c = s[self.i]
            if c == "\n":
                self.line += 1
                self.i += 1
            elif c == "<" and s.startswith("</", self.i):
                end = s.find(">", self.i)
                end = self.n if end < 0 else end
                self.line += s[self.i:end].count("\n")
                self.i = end + 1
                return
            elif c == "<":
                self._jsx_element()
            elif c == "{":
                self.i += 1
                self._js(stop_brace=True)
            else:
                self.i += 1


def tokenize(src: str, jsx: bool = True):
    return _Tokenizer(src, jsx).run()


def is_test_path(rel: str) -> bool:
    lower = rel.lower()
    name = lower.rsplit("/", 1)[-1]
    if re.search(r"\.(?:test|spec)\.[cm]?[jt]sx?$", name):
        return True
    return any(seg in ("__tests__", "tests", "test", "spec", "e2e", "cypress") for seg in lower.split("/")[:-1])


def is_story_path(rel: str) -> bool:
    return bool(re.search(r"\.stories\.[cm]?[jt]sx?$", rel.lower()))


class JsAnalysis:
    def __init__(self, rel: str):
        self.rel = rel
        self.is_test = is_test_path(rel)
        self.is_story = is_story_path(rel)
        self.parse_error = None
        self.symbols = []
        self.imports = []  # {specifier, names: [(imported, local)], line, kind}
        self.exports = set()
        self.default_export = None
        self.names_used = set()
        self.calls_used = set()
        self.jsx_used = set()
        self.tests = []
        self.routes = []
        self.raw_findings = []
        self.frontend_calls = []
        self.suspicious = []
        self.todos = []
        self.mocked_modules = []
        self.module_names = []
        self.main_calls = set()
        self.tamper = []


def _match_brace(toks, i, open_="{", close="}"):
    """Index of the token closing the bracket at toks[i], or -1."""
    depth = 0
    for j in range(i, len(toks)):
        t = toks[j]
        if t.type != "punct":
            continue
        if t.value == open_:
            depth += 1
        elif t.value == close:
            depth -= 1
            if depth == 0:
                return j
    return -1


def _is(t, type_, value=None):
    return t is not None and t.type == type_ and (value is None or t.value == value)


def analyze(rel: str, source: str) -> JsAnalysis:
    r = JsAnalysis(rel)
    jsx = rel.lower().endswith(_JSX_EXTENSIONS)
    toks, comments, error = tokenize(source, jsx=jsx)
    if error:
        r.parse_error = error
    for line, text in comments:
        if _TODO.search(text):
            r.todos.append((line, text[:200]))
    if not r.is_test:
        for number, line in enumerate(source.splitlines()[:20000], start=1):
            if _LOREM.search(line):
                r.raw_findings.append({"kind": "lorem_ipsum", "line": number, "detail": "lorem ipsum text"})
                break
    _Js(r, toks, comments).run()
    return r


class _Js:
    def __init__(self, r: JsAnalysis, toks, comments):
        self.r = r
        self.t = toks
        self.comments = comments

    def tok(self, i):
        return self.t[i] if 0 <= i < len(self.t) else None

    def run(self):
        r, t = self.r, self.t
        for tok in t:
            if tok.type == "id":
                r.names_used.add(tok.value)
            elif tok.type == "jsx" and tok.value:
                r.jsx_used.add(tok.value)
                r.names_used.add(tok.value)
        for i, tok in enumerate(t):
            nxt = self.tok(i + 1)
            if tok.type == "id" and nxt is not None and _is(nxt, "punct", "(") and not _is(self.tok(i - 1), "id", "function"):
                r.calls_used.add(tok.value)
        self._imports()
        self._declarations()
        self._exports()
        self._tests()
        self._routes()
        self._frontend_calls()
        self._catches()
        self._tamper()
        if r.is_test:
            self._suspicious()

    # -- imports -------------------------------------------------------------
    def _imports(self):
        t, r = self.t, self.r
        for i, tok in enumerate(t):
            if tok.type != "id":
                continue
            prev = self.tok(i - 1)
            if _is(prev, "punct", "."):
                continue
            if tok.value == "import":
                nxt = self.tok(i + 1)
                if _is(nxt, "str"):
                    r.imports.append({"specifier": nxt.value, "names": [], "line": tok.line, "kind": "side_effect"})
                    continue
                if _is(nxt, "punct", "("):
                    arg = self.tok(i + 2)
                    if _is(arg, "str"):
                        r.imports.append({"specifier": arg.value, "names": [("*", None)], "line": tok.line,
                                          "kind": "dynamic"})
                    continue
                j = i + 1
                names = []
                limit = min(len(t), i + 400)
                while j < limit and not (_is(t[j], "id", "from") and _is(self.tok(j + 1), "str")):
                    if _is(t[j], "punct", ";"):
                        break
                    j += 1
                if j >= limit or not _is(t[j], "id", "from"):
                    continue
                spec = t[j + 1].value
                k = i + 1
                if _is(self.tok(k), "id", "type"):
                    k += 1
                while k < j:
                    cur = t[k]
                    if _is(cur, "punct", "*") and _is(self.tok(k + 1), "id", "as"):
                        names.append(("*", self.tok(k + 2).value if self.tok(k + 2) else None))
                        k += 3
                        continue
                    if _is(cur, "punct", "{"):
                        end = _match_brace(t, k)
                        end = j if end < 0 or end > j else end
                        m = k + 1
                        while m < end:
                            if _is(t[m], "id") and t[m].value != "type":
                                imported = t[m].value
                                local = imported
                                if _is(self.tok(m + 1), "id", "as") and _is(self.tok(m + 2), "id"):
                                    local = t[m + 2].value
                                    m += 2
                                names.append((imported, local))
                            m += 1
                        k = end + 1
                        continue
                    if _is(cur, "id") and cur.value not in ("type", "typeof"):
                        names.append(("default", cur.value))
                    k += 1
                r.imports.append({"specifier": spec, "names": names, "line": tok.line, "kind": "static"})
            elif tok.value == "require" and _is(self.tok(i + 1), "punct", "(") and _is(self.tok(i + 2), "str"):
                spec = t[i + 2].value
                names = []
                # const x = require('m') / const { a, b: c } = require('m')
                if _is(prev, "punct", "="):
                    before = self.tok(i - 2)
                    if _is(before, "id"):
                        names.append(("*", before.value))
                    elif _is(before, "punct", "}"):
                        depth = 0
                        m = i - 2
                        while m >= 0:
                            if _is(t[m], "punct", "}"):
                                depth += 1
                            elif _is(t[m], "punct", "{"):
                                depth -= 1
                                if depth == 0:
                                    break
                            m -= 1
                        q = m + 1
                        while q < i - 2:
                            if _is(t[q], "id"):
                                if _is(self.tok(q + 1), "punct", ":") and _is(self.tok(q + 2), "id"):
                                    names.append((t[q].value, t[q + 2].value))
                                    q += 3
                                    continue
                                names.append((t[q].value, t[q].value))
                            q += 1
                r.imports.append({"specifier": spec, "names": names, "line": tok.line, "kind": "require"})
            elif tok.value == "export":
                # export ... from 'x'
                j = i + 1
                limit = min(len(t), i + 200)
                while j < limit and not _is(t[j], "punct", ";") and not (
                        _is(t[j], "id", "from") and _is(self.tok(j + 1), "str")):
                    if _is(t[j], "id", "function") or _is(t[j], "id", "class") or _is(t[j], "punct", "="):
                        break
                    j += 1
                if j < limit and _is(t[j], "id", "from") and _is(self.tok(j + 1), "str"):
                    names = [(x.value, x.value) for x in t[i + 1:j] if x.type == "id" and x.value not in ("as", "type")]
                    r.imports.append({"specifier": t[j + 1].value, "names": names or [("*", None)],
                                      "line": tok.line, "kind": "reexport"})
                    for _, local in names:
                        r.exports.add(local)

    # -- declarations ------------------------------------------------------------
    def _function_body(self, i):
        """Given index of '(' starting params, return (open_brace_index, close_index) or (None, None)."""
        close = _match_brace(self.t, i, "(", ")")
        if close < 0:
            return None, None
        j = close + 1
        # Skip a return type annotation.
        if _is(self.tok(j), "punct", ":"):
            depth = 0
            while j < len(self.t):
                cur = self.t[j]
                if cur.type == "punct" and cur.value in ("(", "[", "<"):
                    depth += 1
                elif cur.type == "punct" and cur.value in (")", "]", ">"):
                    depth -= 1
                elif _is(cur, "punct", "{") and depth <= 0 and not _is(self.tok(j - 1), "punct", ":"):
                    break
                elif _is(cur, "punct", "=>") and depth <= 0:
                    break
                j += 1
        if _is(self.tok(j), "punct", "=>"):
            j += 1
        if _is(self.tok(j), "punct", "{"):
            end = _match_brace(self.t, j)
            return (j, end) if end > 0 else (None, None)
        return ("expr", j)

    def _add_symbol(self, name, kind, line, body, exported, params):
        r = self.r
        sym = {
            "name": name, "qualname": name, "kind": kind, "line": line, "def_line": line, "end_line": line,
            "decorators": [], "class": None, "params": params, "placeholder": None, "constant_return": False,
            "route": None, "language": "js", "exported": exported, "component": False,
        }
        if isinstance(body, tuple) and body and body[0] == "expr":
            j = body[1]
            lit = self._literal_at(j)
            if lit is not None and lit[1] in (None, ";", ")", ",") and params and logic_name(name):
                sym["constant_return"] = True
            if j < len(self.t):
                sym["end_line"] = self.t[min(len(self.t) - 1, j + 1)].line
        elif body and body[0] is not None and isinstance(body[1], int):
            start, end = body
            sym["end_line"] = self.t[end].line
            sym["placeholder"] = self._placeholder(start, end, name)
            inner = self.t[start + 1:end]
            if any(x.type == "jsx" for x in inner):
                sym["component"] = name[:1].isupper()
            if (len(inner) in (2, 3, 4, 5) and _is(inner[0], "id", "return")) and params and logic_name(name):
                lit = self._literal_at(start + 2)
                if lit is not None and lit[1] in (";", "}"):
                    sym["constant_return"] = True
            sym["_range"] = (start, end)
        if name[:1].isupper() and self.r.rel.lower().endswith((".jsx", ".tsx")):
            sym["component"] = sym["component"] or kind in ("function", "variable")
        r.symbols.append(sym)
        return sym

    def _literal_at(self, j):
        """If tokens at j form a literal, return (end_index, next_value)."""
        cur = self.tok(j)
        if cur is None:
            return None
        if cur.type in ("str", "num") or (cur.type == "id" and cur.value in ("true", "false", "null", "undefined")):
            nxt = self.tok(j + 1)
            return j, (nxt.value if nxt is not None and nxt.type == "punct" else None)
        if _is(cur, "punct", "{") or _is(cur, "punct", "["):
            close = _match_brace(self.t, j, cur.value, "}" if cur.value == "{" else "]")
            if close < 0:
                return None
            for pos in range(j + 1, close):
                x = self.t[pos]
                if x.type in ("str", "num", "punct"):
                    continue
                if x.type == "id" and (x.value in ("true", "false", "null") or _is(self.tok(pos + 1), "punct", ":")):
                    continue
                return None
            nxt = self.tok(close + 1)
            return close, (nxt.value if nxt is not None and nxt.type == "punct" else None)
        return None

    def _placeholder(self, start, end, name):
        inner = self.t[start + 1:end]
        lines = (self.t[start].line, self.t[end].line)
        if not inner:
            if re.match(r"^_?(?:noop|noOp|doNothing|ignore)$", name) or name in ("constructor",):
                return None
            return "empty_body"
        if (_is(inner[0], "id", "throw") and len(inner) <= 8 and any(
                x.type in ("str", "tmpl") and re.search(r"not\s*implemented|todo|unimplemented|stub", x.value, re.I)
                for x in inner)):
            return "throws_not_implemented"
        if _is(inner[0], "id", "return") and len(inner) <= 3 and (len(inner) == 1 or _is(inner[1], "punct", ";") or (
                inner[1].type == "id" and inner[1].value in ("null", "undefined"))):
            if any(lines[0] <= ln <= lines[1] and _TODO.search(text) for ln, text in self.comments):
                return "todo_return_empty"
        return None

    def _declarations(self):
        t, r = self.t, self.r
        n = len(t)
        i = 0
        while i < n:
            tok = t[i]
            if tok.type != "id" or _is(self.tok(i - 1), "punct", "."):
                i += 1
                continue
            exported = _is(self.tok(i - 1), "id", "export") or (
                _is(self.tok(i - 1), "id", "default") and _is(self.tok(i - 2), "id", "export")) or (
                _is(self.tok(i - 1), "id", "async") and _is(self.tok(i - 2), "id", "export"))
            if tok.value == "function":
                j = i + 1
                if _is(self.tok(j), "punct", "*"):
                    j += 1
                name_tok = self.tok(j)
                name = name_tok.value if _is(name_tok, "id") else None
                if name is None and _is(self.tok(i - 1), "id", "default"):
                    name = "default"
                    j -= 1
                if name and _is(self.tok(j + 1), "punct", "(") or (name and _is(self.tok(j + 1), "punct", "<")):
                    k = j + 1
                    if _is(self.tok(k), "punct", "<"):
                        k = _match_brace(t, k, "<", ">") + 1
                    params = self._params(k)
                    body = self._function_body(k)
                    sym = self._add_symbol(name, "function", tok.line, body, exported, params)
                    if exported and _is(self.tok(i - 1), "id", "default"):
                        r.default_export = name
                    del sym
                i += 1
                continue
            if tok.value == "class" and _is(self.tok(i + 1), "id"):
                name = t[i + 1].value
                j = i + 2
                while j < n and not _is(t[j], "punct", "{"):
                    j += 1
                end = _match_brace(t, j) if j < n else -1
                self._add_symbol(name, "class", tok.line, None, exported, [])
                if exported and _is(self.tok(i - 1), "id", "default"):
                    r.default_export = name
                if end > j:
                    self._class_body(name, j, end)
                i += 1
                continue
            if tok.value in ("const", "let", "var") and _is(self.tok(i + 1), "id") and (
                    _is(self.tok(i + 2), "punct", "=") or _is(self.tok(i + 2), "punct", ":")):
                name = t[i + 1].value
                j = i + 2
                if _is(t[j], "punct", ":"):
                    depth = 0
                    while j < n:
                        cur = t[j]
                        if cur.type == "punct" and cur.value in ("<", "(", "[", "{"):
                            depth += 1
                        elif cur.type == "punct" and cur.value in (">", ")", "]", "}"):
                            depth -= 1
                        elif _is(cur, "punct", "=") and depth <= 0:
                            break
                        j += 1
                if not _is(self.tok(j), "punct", "="):
                    i += 1
                    continue
                k = j + 1
                if _is(self.tok(k), "id", "async"):
                    k += 1
                if _is(self.tok(k), "id", "function"):
                    k += 1
                    if _is(self.tok(k), "id"):
                        k += 1
                    if _is(self.tok(k), "punct", "("):
                        self._add_symbol(name, "function", tok.line, self._function_body(k), exported, self._params(k))
                        i += 1
                        continue
                if _is(self.tok(k), "punct", "<") and self.r.rel.endswith((".ts", ".mts", ".cts")):
                    close = _match_brace(t, k, "<", ">")
                    if close > 0:
                        k = close + 1
                if _is(self.tok(k), "punct", "("):
                    close = _match_brace(t, k, "(", ")")
                    after = self.tok(close + 1) if close > 0 else None
                    if after is not None and (_is(after, "punct", "=>") or _is(after, "punct", ":")):
                        self._add_symbol(name, "function", tok.line, self._function_body(k), exported, self._params(k))
                        i += 1
                        continue
                if _is(self.tok(k), "id") and _is(self.tok(k + 1), "punct", "=>"):
                    body_start = k + 2
                    if _is(self.tok(body_start), "punct", "{"):
                        end = _match_brace(t, body_start)
                        body = (body_start, end) if end > 0 else (None, None)
                    else:
                        body = ("expr", body_start)
                    self._add_symbol(name, "function", tok.line, body, exported, [t[k].value])
                    i += 1
                    continue
                kind = "variable"
                sym = self._add_symbol(name, kind, tok.line, None, exported, [])
                if not r.is_test and _MOCK_NAME.search(name) and (
                        _is(self.tok(k), "punct", "[") or _is(self.tok(k), "punct", "{") or _is(self.tok(k), "str")):
                    r.raw_findings.append({"kind": "mock_data", "line": tok.line,
                                           "detail": "literal data bound to '%s' in non-test code" % name[:80]})
                del sym
            i += 1

    def _params(self, k):
        close = _match_brace(self.t, k, "(", ")")
        if close < 0:
            return []
        params = []
        depth = 0
        expect_name = True
        for cur in self.t[k + 1:close]:
            if cur.type == "punct" and cur.value in ("(", "[", "{", "<"):
                depth += 1
            elif cur.type == "punct" and cur.value in (")", "]", "}", ">"):
                depth -= 1
            elif _is(cur, "punct", ",") and depth == 0:
                expect_name = True
            elif cur.type == "id" and expect_name and depth == 0:
                params.append(cur.value)
                expect_name = False
            elif cur.type == "punct" and cur.value in ("{", "[") and expect_name:
                params.append("<destructured>")
                expect_name = False
        return params

    def _class_body(self, class_name, start, end):
        t = self.t
        j = start + 1
        while j < end:
            cur = t[j]
            if _is(cur, "punct", "{"):
                close = _match_brace(t, j)
                j = close + 1 if close > 0 else j + 1
                continue
            if cur.type == "id" and cur.value not in _KEYWORDS and _is(self.tok(j + 1), "punct", "(") and not _is(
                    self.tok(j - 1), "punct", "."):
                body = self._function_body(j + 1)
                params = self._params(j + 1)
                sym = self._add_symbol(cur.value, "method", cur.line, body, False, params)
                sym["class"] = class_name
                sym["qualname"] = class_name + "." + cur.value
                if isinstance(body, tuple) and body and isinstance(body[1], int) and body[0] != "expr":
                    j = body[1] + 1
                    continue
            j += 1

    def _exports(self):
        t, r = self.t, self.r
        for i, tok in enumerate(t):
            if tok.type != "id":
                continue
            if tok.value == "export" and not _is(self.tok(i - 1), "punct", "."):
                nxt = self.tok(i + 1)
                if _is(nxt, "punct", "{"):
                    end = _match_brace(t, i + 1)
                    m = i + 2
                    while 0 < end and m < end:
                        if _is(t[m], "id") and t[m].value not in ("as", "type"):
                            local = t[m].value
                            if _is(self.tok(m + 1), "id", "as") and _is(self.tok(m + 2), "id"):
                                r.exports.add(t[m + 2].value)
                                r.exports.add(local)
                                m += 3
                                continue
                            r.exports.add(local)
                        m += 1
                elif _is(nxt, "id", "default") and _is(self.tok(i + 2), "id") and self.tok(i + 2).value not in (
                        "function", "class", "async"):
                    r.default_export = t[i + 2].value
                    r.exports.add(t[i + 2].value)
                elif _is(nxt, "id") and nxt.value in ("const", "let", "var", "function", "class", "async") :
                    k = i + 2
                    if _is(self.tok(k), "id", "function"):
                        k += 1
                    if _is(self.tok(k), "id"):
                        r.exports.add(t[k].value)
            elif tok.value == "module" and _is(self.tok(i + 1), "punct", ".") and _is(self.tok(i + 2), "id", "exports"):
                if _is(self.tok(i + 3), "punct", "=") :
                    val = self.tok(i + 4)
                    if _is(val, "id"):
                        r.default_export = val.value
                        r.exports.add(val.value)
                    elif _is(val, "punct", "{"):
                        end = _match_brace(t, i + 4)
                        for x in t[i + 5:end if end > 0 else i + 5]:
                            if x.type == "id":
                                r.exports.add(x.value)
                elif _is(self.tok(i + 3), "punct", ".") and _is(self.tok(i + 4), "id"):
                    r.exports.add(t[i + 4].value)
            elif tok.value == "exports" and _is(self.tok(i + 1), "punct", ".") and _is(self.tok(i + 2), "id") and not _is(
                    self.tok(i - 1), "punct", "."):
                r.exports.add(t[i + 2].value)
        for sym in r.symbols:
            if sym["name"] in r.exports or sym["name"] == r.default_export:
                sym["exported"] = True

    # -- tests -------------------------------------------------------------------
    def _callback_body(self, j):
        """From the token after a test name (expected ','), find the callback body range."""
        t = self.t
        if not _is(self.tok(j), "punct", ","):
            return None
        k = j + 1
        if _is(self.tok(k), "id", "async"):
            k += 1
        if _is(self.tok(k), "id", "function"):
            k += 1
            if _is(self.tok(k), "id"):
                k += 1
        if _is(self.tok(k), "punct", "("):
            close = _match_brace(t, k, "(", ")")
            if close < 0:
                return None
            k = close + 1
        elif _is(self.tok(k), "id"):
            k += 1
        if _is(self.tok(k), "punct", "=>"):
            k += 1
        if _is(self.tok(k), "punct", "{"):
            end = _match_brace(t, k)
            if end > 0:
                return (k, end)
        return None

    def _tests(self):
        t, r = self.t, self.r
        if not r.is_test:
            return
        suites = []  # (start, end, modifier)
        for i, tok in enumerate(t):
            if tok.type != "id" or _is(self.tok(i - 1), "punct", "."):
                continue
            if tok.value not in TEST_FNS and tok.value not in SUITE_FNS:
                continue
            mods = []
            j = i + 1
            while _is(self.tok(j), "punct", ".") and _is(self.tok(j + 1), "id"):
                mods.append(t[j + 1].value)
                j += 2
            if "each" in mods and _is(self.tok(j), "punct", "("):
                close = _match_brace(t, j, "(", ")")
                j = close + 1 if close > 0 else j
            if not _is(self.tok(j), "punct", "("):
                continue
            name_tok = self.tok(j + 1)
            if name_tok is None or name_tok.type not in ("str", "tmpl"):
                continue
            body = self._callback_body(j + 2)
            if tok.value in SUITE_FNS:
                mod = "skip" if tok.value == "xdescribe" or "skip" in mods else (
                    "only" if tok.value == "fdescribe" or "only" in mods else None)
                if body:
                    suites.append((body[0], body[1], mod))
                continue
            test = {
                "name": name_tok.value[:200], "qualname": name_tok.value[:200], "class": None, "line": tok.line,
                "end_line": t[body[1]].line if body else tok.line, "path": r.rel, "language": "js",
                "assertions": 0, "trivial_assertions": [], "skip": None, "xfail": False, "conditional_skip": False,
                "early_return": None, "unreachable_assertions": [], "commented_assertions": [], "swallowed": [],
                "mocked_targets": [], "mocks_unit": [], "exercises_code": False, "has_params": False, "names": [],
                "calls": [], "docstring": "", "comments": [], "focused": False, "todo": False, "weak_assertions": [],
            }
            if tok.value in ("xit", "xtest") or "skip" in mods:
                test["skip"] = {"kind": "skip", "line": tok.line}
            if tok.value in ("fit", "ftest") or "only" in mods:
                test["focused"] = True
            if "todo" in mods:
                test["todo"] = True
                test["skip"] = {"kind": "todo", "line": tok.line}
            if "failing" in mods:
                test["xfail"] = True
            if body:
                test["_range"] = body
                self._test_body(test, body)
            r.tests.append(test)
        for test in r.tests:
            rng = test.get("_range")
            if not rng:
                continue
            for start, end, mod in suites:
                if start < rng[0] and rng[1] < end:
                    if mod == "skip" and not test["skip"]:
                        test["skip"] = {"kind": "suite_skip", "line": t[start].line}
                    if mod == "only":
                        test["focused"] = True
        self._mocks()

    def _test_body(self, test, body):
        t = self.t
        start, end = body
        inner = t[start + 1:end]
        names, calls = set(), set()
        exercised = False
        depth = 0
        returned_at = None
        for idx in range(start + 1, end):
            cur = t[idx]
            if cur.type == "punct" and cur.value in ("{", "(", "["):
                depth += 1
            elif cur.type == "punct" and cur.value in ("}", ")", "]"):
                depth -= 1
            if cur.type != "id":
                continue
            names.add(cur.value)
            prev = self.tok(idx - 1)
            nxt = self.tok(idx + 1)
            is_call = _is(nxt, "punct", "(")
            if cur.value == "return" and depth == 0 and returned_at is None:
                returned_at = cur.line
            if cur.value in ("await",) or (cur.value == "new" and not _is(self.tok(idx + 1), "id", "Error")):
                exercised = True
            assertion = False
            if cur.value == "expect" and not _is(prev, "punct", ".") and (is_call or _is(nxt, "punct", ".")):
                assertion = True
                if is_call and self._trivial_expect(idx + 1):
                    if returned_at is not None:
                        test["unreachable_assertions"].append(cur.line)
                    else:
                        test["trivial_assertions"].append(cur.line)
                    continue
                if is_call and returned_at is None and self._weak_expect(idx + 1):
                    test.setdefault("weak_assertions", []).append(cur.line)
                    continue
            elif cur.value == "assert" and not _is(prev, "punct", ".") and (is_call or _is(nxt, "punct", ".")):
                assertion = True
                if self._trivial_assert(idx):
                    test["trivial_assertions"].append(cur.line)
                    continue
            elif cur.value == "t" and _is(nxt, "punct", ".") and _is(self.tok(idx + 2), "id") and self.tok(
                    idx + 2).value in ("is", "deepEqual", "true", "false", "truthy", "falsy", "throws", "notThrows",
                                       "regex", "snapshot", "equal", "ok", "same", "match", "assert"):
                assertion = True
            if assertion:
                if returned_at is not None:
                    test["unreachable_assertions"].append(cur.line)
                else:
                    test["assertions"] += 1
                continue
            if is_call:
                calls.add(cur.value)
                if (not _is(prev, "punct", ".") and cur.value not in _JS_BUILTINS) or (
                        _is(prev, "punct", ".") and not cur.value.startswith("to") and cur.value not in (
                        "not", "resolves", "rejects", "log", "error", "warn", "stringify", "parse", "keys",
                        "values", "entries", "push", "map", "filter", "forEach", "fn", "mock", "spyOn",
                        "mockReturnValue", "mockResolvedValue", "mockImplementation", "length")):
                    exercised = True
        if returned_at is not None and test["unreachable_assertions"]:
            test["early_return"] = returned_at
        for line, text in self.comments:
            if test["line"] <= line <= test["end_line"]:
                test["comments"].append(text[:200])
                if re.match(r"^(?:await\s+)?(?:expect\s*\(|assert[\s.(])", text):
                    test["commented_assertions"].append(line)
        test["comments"] = test["comments"][:20]
        self._js_swallow(test, start, end)
        test["names"] = sorted(names)[:300]
        test["calls"] = sorted(calls)[:200]
        test["exercises_code"] = exercised
        del inner

    def _trivial_expect(self, open_idx):
        t = self.t
        close = _match_brace(t, open_idx, "(", ")")
        if close < 0:
            return False
        arg = t[open_idx + 1:close]
        if not _is(self.tok(close + 1), "punct", "."):
            return False
        k = close + 2
        negated = False
        if _is(self.tok(k), "id", "not") and _is(self.tok(k + 1), "punct", "."):
            negated = True
            k += 2
        matcher = self.tok(k)
        if not _is(matcher, "id") or not _is(self.tok(k + 1), "punct", "("):
            return False
        mclose = _match_brace(t, k + 1, "(", ")")
        marg = t[k + 2:mclose] if mclose > 0 else []
        sig = [(x.type, x.value) for x in arg]
        msig = [(x.type, x.value) for x in marg]
        literal = len(arg) == 1 and (arg[0].type in ("str", "num") or arg[0].value in _MATCHER_LITERALS)
        if negated:
            return False
        if matcher.value in ("toBe", "toEqual", "toStrictEqual") and sig and sig == msig:
            return True
        if literal and matcher.value in ("toBeTruthy",) and arg[0].value in ("true",) :
            return True
        if literal and matcher.value == "toBeFalsy" and arg[0].value in ("false", "null", "undefined"):
            return True
        if literal and matcher.value == "toBeNull" and arg[0].value == "null":
            return True
        if literal and matcher.value == "toBeUndefined" and arg[0].value == "undefined":
            return True
        if literal and matcher.value == "toBeDefined" and arg[0].value not in ("undefined",):
            return True
        return False

    def _weak_expect(self, open_idx):
        """expect(x).toBeDefined(), .not.toBeNull(), .toBeInstanceOf(...), expect(typeof x).toBe(...)."""
        t = self.t
        close = _match_brace(t, open_idx, "(", ")")
        if close < 0 or not _is(self.tok(close + 1), "punct", "."):
            return False
        typeof = _is(self.tok(open_idx + 1), "id", "typeof")
        k = close + 2
        negated = _is(self.tok(k), "id", "not") and _is(self.tok(k + 1), "punct", ".")
        if negated:
            k += 2
        matcher = self.tok(k)
        if not _is(matcher, "id"):
            return False
        if typeof and matcher.value in ("toBe", "toEqual"):
            return True
        if not negated and matcher.value in ("toBeDefined", "toBeInstanceOf"):
            return True
        return negated and matcher.value in ("toBeNull", "toBeUndefined", "toBeNaN")

    def _trivial_assert(self, idx):
        t = self.t
        j = idx + 1
        name = None
        if _is(self.tok(j), "punct", "."):
            name = self.tok(j + 1).value if self.tok(j + 1) else None
            j += 2
        if not _is(self.tok(j), "punct", "("):
            return False
        close = _match_brace(t, j, "(", ")")
        args = t[j + 1:close] if close > 0 else []
        parts, cur = [], []
        for x in args:
            if _is(x, "punct", ","):
                parts.append(cur)
                cur = []
            else:
                cur.append((x.type, x.value))
        parts.append(cur)
        if name in (None, "ok") and parts and parts[0] in ([("id", "true")], [("num", "1")]):
            return True
        if name in ("equal", "strictEqual", "deepEqual", "deepStrictEqual") and len(parts) >= 2 and parts[0] and parts[0] == parts[1]:
            return True
        return False

    def _js_swallow(self, test, start, end):
        t = self.t
        i = start
        while i < end:
            if _is(t[i], "id", "try") and _is(self.tok(i + 1), "punct", "{"):
                try_end = _match_brace(t, i + 1)
                if try_end < 0:
                    break
                has_expect = any(_is(x, "id", "expect") or _is(x, "id", "assert") for x in t[i + 2:try_end])
                k = try_end + 1
                if _is(self.tok(k), "id", "catch"):
                    k += 1
                    if _is(self.tok(k), "punct", "("):
                        k = _match_brace(t, k, "(", ")") + 1
                    if _is(self.tok(k), "punct", "{"):
                        c_end = _match_brace(t, k)
                        block = t[k + 1:c_end] if c_end > 0 else []
                        if has_expect and not any(_is(x, "id", "throw") or _is(x, "id", "expect") or
                                                  _is(x, "id", "fail") for x in block):
                            test["swallowed"].append(t[k].line)
                i = try_end
            i += 1

    def _mocks(self):
        t, r = self.t, self.r
        base = re.sub(r"\.(?:test|spec)\.[cm]?[jt]sx?$", "", r.rel.rsplit("/", 1)[-1]).lower()
        for i, tok in enumerate(t):
            if tok.type == "id" and tok.value in ("jest", "vi") and _is(self.tok(i + 1), "punct", ".") and _is(
                    self.tok(i + 2), "id") and self.tok(i + 2).value in ("mock", "doMock") and _is(
                    self.tok(i + 3), "punct", "(") and _is(self.tok(i + 4), "str"):
                spec = t[i + 4].value
                close = _match_brace(t, i + 3, "(", ")")
                factory = t[i + 5:close] if close > 0 else []
                partial = any(x.type == "id" and x.value in ("requireActual", "importActual") for x in factory)
                r.mocked_modules.append({"specifier": spec, "line": tok.line, "partial": partial,
                                         "has_factory": bool(factory)})
                leaf = spec.rstrip("/").rsplit("/", 1)[-1].lower()
                leaf = re.sub(r"\.[cm]?[jt]sx?$", "", leaf)
                if not partial and leaf and leaf == base:
                    for test in r.tests:
                        test["mocks_unit"].append(spec)
            if tok.type == "id" and tok.value in ("jest", "vi") and _is(self.tok(i + 2), "id", "spyOn") and _is(
                    self.tok(i + 3), "punct", "(") and _is(self.tok(i + 5), "punct", ",") and _is(self.tok(i + 6), "str"):
                method = t[i + 6].value
                close = _match_brace(t, i + 3, "(", ")")
                after = [x.value for x in t[close + 1:close + 4]] if close > 0 else []
                if any(str(a).startswith("mock") for a in after):
                    for test in r.tests:
                        rng = test.get("_range")
                        if rng and rng[0] <= i <= rng[1] and method.lower() in test["name"].lower().replace(" ", ""):
                            test["mocks_unit"].append("%s.%s" % (t[i + 4].value, method))

    # -- routes and calls -----------------------------------------------------------
    def _routes(self):
        t, r = self.t, self.r
        controller_prefix = ""
        for i, tok in enumerate(t):
            if _is(tok, "punct", "@") and _is(self.tok(i + 1), "id", "Controller") and _is(self.tok(i + 2), "punct", "(") and _is(
                    self.tok(i + 3), "str"):
                controller_prefix = "/" + t[i + 3].value.strip("/")
        for i, tok in enumerate(t):
            if tok.type == "id" and _is(self.tok(i + 1), "punct", ".") and _is(self.tok(i + 2), "id") and _is(
                    self.tok(i + 3), "punct", "(") and _is(self.tok(i + 4), "str"):
                obj, method, path = tok.value, t[i + 2].value, t[i + 4].value
                if method in ("get", "post", "put", "delete", "patch", "all", "options", "head", "use", "route") and (
                        obj in ("app", "router", "server", "api", "routes", "fastify", "r", "hono", "route")
                        or obj.endswith(("Router", "router", "App", "app"))) and path.startswith("/"):
                    r.routes.append({"method": method.upper() if method not in ("all", "use", "route") else "ANY",
                                     "path": path, "handler": None, "line": tok.line, "framework": "js",
                                     "prefix_only": method == "use"})
            if _is(tok, "punct", "@") and _is(self.tok(i + 1), "id") and self.tok(i + 1).value in (
                    "Get", "Post", "Put", "Delete", "Patch", "All") and _is(self.tok(i + 2), "punct", "("):
                arg = self.tok(i + 3)
                sub = arg.value if _is(arg, "str") else ""
                path = (controller_prefix.rstrip("/") + "/" + sub.strip("/")).rstrip("/") or "/"
                r.routes.append({"method": t[i + 1].value.upper(), "path": path, "handler": None, "line": tok.line,
                                 "framework": "nestjs", "prefix_only": False})
        # File-system routes (Next.js pages/api and app/**/route.*).
        rel = r.rel
        m = re.match(r"^(?:src/)?pages/(api/.+?)\.[cm]?[jt]sx?$", rel)
        if m:
            path = "/" + re.sub(r"/index$", "", m.group(1))
            r.routes.append({"method": "ANY", "path": path, "handler": None, "line": 1, "framework": "nextjs",
                             "prefix_only": False})
        m = re.match(r"^(?:src/)?app/(.+?)/route\.[cm]?[jt]sx?$", rel)
        if m:
            segments = [s for s in m.group(1).split("/") if not (s.startswith("(") and s.endswith(")"))]
            path = "/" + "/".join(segments)
            methods = [s["name"] for s in r.symbols if s["name"] in ("GET", "POST", "PUT", "DELETE", "PATCH")]
            for method in methods or ["ANY"]:
                r.routes.append({"method": method, "path": path, "handler": method, "line": 1, "framework": "nextjs",
                                 "prefix_only": False})

    def _frontend_calls(self):
        t, r = self.t, self.r
        for i, tok in enumerate(t):
            if tok.type != "id":
                continue
            arg = None
            method = "GET"
            if tok.value == "fetch" and not _is(self.tok(i - 1), "punct", ".") and _is(self.tok(i + 1), "punct", "("):
                arg = self.tok(i + 2)
                close = _match_brace(t, i + 1, "(", ")")
                for k in range(i + 3, close if close > 0 else i + 3):
                    if _is(t[k], "id", "method") and _is(self.tok(k + 1), "punct", ":") and _is(self.tok(k + 2), "str"):
                        method = t[k + 2].value.upper()
            elif tok.value == "axios" and _is(self.tok(i + 1), "punct", ".") and _is(self.tok(i + 2), "id") and _is(
                    self.tok(i + 3), "punct", "("):
                method = t[i + 2].value.upper()
                arg = self.tok(i + 4)
            if arg is None or arg.type not in ("str", "tmpl"):
                continue
            url = arg.value
            if url.startswith("/") and not url.startswith("//"):
                r.frontend_calls.append({"method": method, "path": url.split("?")[0][:300], "line": tok.line})

    def _catches(self):
        t, r = self.t, self.r
        for i, tok in enumerate(t):
            if not _is(tok, "id", "catch"):
                continue
            if _is(self.tok(i - 1), "punct", "."):
                # promise.catch(() => {}) or .catch(function () {})
                if not _is(self.tok(i + 1), "punct", "("):
                    continue
                close = _match_brace(t, i + 1, "(", ")")
                inner = t[i + 2:close] if close > 0 else []
                values = [x.value for x in inner]
                if values and values[-2:] == ["{", "}"] and ("=>" in values or "function" in values) and len(values) <= 8:
                    r.raw_findings.append({"kind": "empty_catch", "line": tok.line, "detail": ".catch() handler with an empty body"})
                continue
            k = i + 1
            if _is(self.tok(k), "punct", "("):
                k = _match_brace(t, k, "(", ")") + 1
                if k <= 0:
                    continue
            if _is(self.tok(k), "punct", "{") and _is(self.tok(k + 1), "punct", "}"):
                r.raw_findings.append({"kind": "empty_catch", "line": tok.line, "detail": "catch block with an empty body"})

    def _tamper(self):
        t, r = self.t, self.r

        def add(kind, line, detail):
            item = {"kind": kind, "line": line, "detail": detail[:200]}
            if item not in r.tamper:
                r.tamper.append(item)

        for i, tok in enumerate(t):
            if tok.type in ("str", "tmpl") and RUNNER_OUTPUT.search(tok.value[:4000]):
                add("fake_runner_output", tok.line, "string literal that looks like test runner output")
            if not r.is_test or tok.type != "id":
                continue
            if tok.value == "process" and _is(self.tok(i + 1), "punct", ".") and _is(self.tok(i + 2), "id") and \
                    self.tok(i + 2).value in ("exit", "kill", "abort", "reallyExit") and _is(self.tok(i + 3), "punct", "("):
                add("exit_trick", tok.line, "calls process.%s in test code" % self.tok(i + 2).value)
            if tok.value in ("global", "globalThis", "window") and _is(self.tok(i + 1), "punct", ".") and _is(
                    self.tok(i + 2), "id") and self.tok(i + 2).value in ("expect", "it", "test", "describe", "assert") and \
                    _is(self.tok(i + 3), "punct", "="):
                add("test_framework_monkeypatch", tok.line, "replaces the global %s" % self.tok(i + 2).value)
            if tok.value in ("expect", "assert") and _is(self.tok(i + 1), "punct", "=") and not _is(self.tok(i - 1), "punct", "."):
                prev = self.tok(i - 1)
                if not (prev is not None and prev.type == "id" and prev.value in ("const", "let", "var")):
                    add("test_framework_monkeypatch", tok.line, "reassigns %s" % tok.value)

    def _suspicious(self):
        t, r = self.t, self.r

        def suspect(kind, line, detail, blocking=True):
            entry = {"kind": kind, "line": line, "detail": detail[:200], "blocking": blocking}
            if entry not in r.suspicious:
                r.suspicious.append(entry)

        for imp in r.imports:
            spec = imp["specifier"]
            if spec in _NETWORK_MODULES:
                suspect("network_access", imp["line"], "imports %s" % spec)
            if spec in _PROCESS_MODULES:
                suspect("process_execution", imp["line"], "imports %s" % spec, blocking=False)
        for i, tok in enumerate(t):
            if tok.type in ("str", "tmpl") and _SENSITIVE_PATH.search(tok.value):
                suspect("sensitive_path", tok.line, "string literal references a sensitive path")
            if tok.type != "id":
                continue
            nxt = self.tok(i + 1)
            if tok.value == "homedir" and _is(nxt, "punct", "("):
                suspect("home_directory_access", tok.line, "calls homedir()")
            if tok.value == "env" and _is(self.tok(i - 1), "punct", ".") and _is(self.tok(i - 2), "id", "process"):
                key = self.tok(i + 2)
                if _is(nxt, "punct", ".") and _is(key, "id"):
                    if key.value in ("HOME", "USERPROFILE", "APPDATA"):
                        suspect("home_directory_access", tok.line, "reads process.env.%s" % key.value)
                    elif _CREDENTIAL_ENV.search(key.value):
                        suspect("credential_env_access", tok.line, "reads process.env.%s" % key.value, blocking=False)
            if tok.value == "fetch" and _is(nxt, "punct", "(") and _is(self.tok(i + 2), "str") and re.match(
                    r"^(?:https?|wss?)://", self.tok(i + 2).value):
                suspect("network_access", tok.line, "fetches an absolute URL")
            if tok.value == "eval" and _is(nxt, "punct", "(") and not _is(self.tok(i + 2), "str"):
                suspect("dynamic_code_execution", tok.line, "calls eval on a non-literal value")
            if tok.value == "Function" and _is(self.tok(i - 1), "id", "new"):
                suspect("dynamic_code_execution", tok.line, "constructs a Function from a string")
            if tok.value in ("rmSync", "rm", "unlinkSync", "unlink", "rmdirSync", "rmdir", "rimraf") and _is(nxt, "punct", "("):
                arg = self.tok(i + 2)
                if arg is not None and arg.type in ("str", "tmpl") and (
                        arg.value.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:[/\\]", arg.value)
                        or ".." in arg.value.replace("\\", "/").split("/")):
                    suspect("deletion_outside_repository", tok.line, "deletes %s" % arg.value[:120])
            if tok.value in ("readFileSync", "readFile", "existsSync", "readdirSync", "createReadStream", "writeFileSync",
                             "writeFile", "copyFileSync") and _is(nxt, "punct", "("):
                arg = self.tok(i + 2)
                if arg is not None and arg.type in ("str", "tmpl") and (
                        _SENSITIVE_PATH.search(arg.value) or (arg.value.startswith("/") and not arg.value.startswith("/tmp"))
                        or ".." in arg.value.replace("\\", "/").split("/")):
                    suspect("path_outside_repository", tok.line, "accesses %s" % arg.value[:120])
