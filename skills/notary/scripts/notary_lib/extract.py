"""Deterministic extraction of claims and acceptance criteria.

Sources: agent completion summaries, acceptance criteria, implementation
plans. Items come from bullets, numbered lists, checklists, Given/When/Then
scenarios, RFC 2119 sentences and claim-like prose sentences. Every item
keeps its line number. Nothing in the text is ever executed or followed.
"""

from __future__ import annotations

import re

from .sanitize import clean_line, strip_controls

MAX_ITEMS = 2000
MAX_ITEM_CHARS = 4000
CLAIM_TYPES = (
    "tests_pass", "deployed", "tests_added", "fixed", "removed", "integrated", "performance",
    "documented", "refactored", "implemented", "other",
)

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_PSEUDO_HEADING = re.compile(r"^\s*(?:\*\*|__)?([A-Za-z][A-Za-z0-9 /&'()-]{1,48}?)(?:\*\*|__)?\s*:\s*(?:\*\*|__)?\s*$")
_LIST = re.compile(r"^(?P<indent>[ \t]*)(?:(?P<bullet>[-*+•])|(?P<num>\(?\d{1,3}[.)]|\(?[a-zA-Z][.)]))\s+(?P<body>\S.*)$")
_CHECK = re.compile(r"^\[(?P<mark>[ xX✓✔~-])\]\s+(?P<text>.+)$")
_LABEL = re.compile(
    r"^(?:\*\*|__)?\[?(?P<id>(?:AC|REQ|FR|NFR|US|CR|SC|TC|R|C)[-_.]?\d{1,4}(?:\.\d{1,3})*)\]?(?:\*\*|__)?"
    r"\s*[:.)\]\-–—]\s*(?P<text>\S.*)$", re.I)
_SCENARIO_LABEL = re.compile(
    r"^\[?(?P<id>(?:AC|REQ|FR|NFR|US|CR|SC|TC|R|C)[-_.]?\d{1,4}(?:\.\d{1,3})*)\]?\s+(?P<text>\S.*)$", re.I)
_GWT = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*)?(?P<kw>given|when|then|and|but)(?:\*\*)?\b[\s:,]+(?P<text>\S.*)$", re.I)
_SCENARIO = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*)?(?:scenario(?:\s+outline)?|example)(?:\*\*)?\s*:\s*(?P<title>.*)$", re.I)
_GWT_INLINE = re.compile(r"\bgiven\b(?P<g>.+?)\bwhen\b(?P<w>.+?)\bthen\b(?P<t>.+)$", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*\"'(\[])")
_COMPOUND_SPLIT = re.compile(
    r"(?:\s*;\s*|,?\s+(?:and|also|plus|then)\s+)(?=(?:also\s+|then\s+)?(?:I\s+(?:have\s+|also\s+)?)?"
    r"(?:add|implement|fix|wr[io]te|written|updat|creat|document|refactor|remov|delet|deploy|integrat|"
    r"introduc|extend|renam|built|build|enabl|ran|run|verif)\w*\b)", re.I)

_RFC_UPPER = re.compile(r"\b(MUST NOT|MUST|SHALL NOT|SHALL|SHOULD NOT|SHOULD|REQUIRED|NOT RECOMMENDED|RECOMMENDED|MAY|OPTIONAL)\b")
_RFC_LOWER = re.compile(r"\b(must not|must|shall not|shall|should not|should|is required to|are required to|"
                        r"cannot|can not|must never|should never|never|no longer)\b", re.I)

class _Removal:
    """Is this text about removing code? Deleting things can also be the behaviour that is being asked for."""
    _VERB = r"(?:remov(?:ed|es)|delet(?:ed|es)|dropp?(?:ed|s)|eliminat(?:ed|es))"
    _CODE = (r"(?:`[^`]+`|--[a-z][\w-]*|\S+\.(?:py|[cm]?[jt]sx?|json|ya?ml|toml|css|html|sql)\b|(?:[\w-]+\s+){0,3}(?:functions?|methods?|class(?:es)?|"
             r"modules?|files?|endpoints?|routes?|flags?|options?|dependenc(?:y|ies)|packages?|imports?|scripts?|columns?|features?|"
             r"components?|helpers?|code|support)\b)")
    _BUILDS = re.compile(r"^\W*(?:\(?[A-Z]{1,4}-?\d+\)?:?\s*)?(?:add|implement|creat|introduc|build|built|wrote|support|now\b)", re.I)
    _STARTS = re.compile(r"^\W*(?:\(?[A-Z]{1,4}-?\d+\)?:?\s*)?(?:(?:i|we)\s+)?(?:have\s+)?(?:removed|deleted|dropped|eliminated)\b", re.I)
    _OBJECT = re.compile(r"\b" + _VERB + r"\s+(?:(?:the|an?|all|any|old|legacy|unused|obsolete|deprecated)\s+)*" + _CODE, re.I)
    _PASSIVE = re.compile(_CODE + r"\s+(?:(?:is|are|was|were|has been|have been|got)\s+)(?:now\s+)?(?:removed|deleted|dropped|eliminated)\b"
                          r"(?!\s+(?:when|after|once|if|on|upon|from|by|at|within)\b)", re.I)

    def search(self, text):
        if self._BUILDS.search(text):
            return None
        return self._STARTS.search(text) or self._OBJECT.search(text) or self._PASSIVE.search(text)


_REMOVAL = _Removal()


_TYPE_RULES = [
    ("tests_pass", re.compile(
        r"\b(?:all\s+)?(?:the\s+)?(?:\d+\s+)?(?:unit\s+|integration\s+|e2e\s+|existing\s+|new\s+)?tests?\s+"
        r"(?:now\s+|still\s+|are\s+|is\s+|all\s+)*(?:pass(?:es|ed|ing)?|green|succeed(?:s|ed)?)\b|"
        r"\btest\s+suite\s+(?:now\s+)?(?:passes|passed|is\s+green|succeeds)\b|"
        r"\b(?:ci|build|pipeline|checks)\s+(?:is\s+|are\s+)?(?:now\s+)?(?:green|passing|passes|passed)\b|"
        r"\bno\s+failing\s+tests\b|\bpass(?:es|ed)?\s+all\s+(?:the\s+)?tests\b", re.I)),
    ("deployed", re.compile(
        r"\bdeploy(?:ed|s|ment)?\b|\bshipped\s+to\b|\breleased\s+to\b|\blive\s+(?:on|in)\s+(?:prod|production|staging)\b|"
        r"\bpublished\s+(?:to|on)\s+(?:npm|pypi|production|the\s+app\s+store)\b|\brolled\s+out\b", re.I)),
    ("tests_added", re.compile(
        r"\b(?:add(?:ed|s)?|wr(?:ote|itten|ite)|creat(?:ed|es)|introduc(?:ed|es)|extend(?:ed|s)?|expand(?:ed|s)?)\s+"
        r"(?:[\w`'-]+\s+){0,4}?(?:unit\s+|integration\s+|e2e\s+|end-to-end\s+|regression\s+|snapshot\s+)?tests?\b|"
        r"\btest\s+coverage\s+(?:for|of)\b|\bcovered\s+by\s+(?:new\s+)?tests\b|\bnew\s+tests?\s+(?:for|in|cover)\b", re.I)),
    ("fixed", re.compile(
        r"\bfix(?:ed|es)?\b|\bresolv(?:ed|es)\b|\bbug\b|\bpatch(?:ed)?\b|"
        r"\baddress(?:ed)?\s+(?:the\s+)?(?:issue|bug|regression|crash)\b|\bno\s+longer\s+(?:crash|fail|throw|error)", re.I)),
    ("removed", _REMOVAL),
    ("integrated", re.compile(
        r"\bintegrat(?:ed|es|ion)\b|\b(?:connected|hooked\s+up|wired\s+up)\s+(?:it\s+)?(?:to|with)\b|"
        r"\b(?:stripe|paypal|twilio|sendgrid|mailgun|slack|openai|anthropic|firebase|auth0|okta|salesforce|shopify|"
        r"hubspot|segment|sentry|datadog|algolia|plaid|braintree|github|google|aws|s3)\s+(?:api|integration|webhooks?|"
        r"sandbox|account|live)\b", re.I)),
    ("performance", re.compile(
        r"\bfaster\b|\bspeed(?:s|ed)?\s+up\b|\bperformance\b|\blatency\b|\bthroughput\b|\boptimi[sz](?:ed|es|ation)\b|"
        r"\breduc(?:ed|es)\s+(?:memory|load\s+time|latency|cpu|bundle\s+size)\b|\b\d+(?:\.\d+)?\s*x\s+faster\b", re.I)),
    ("documented", re.compile(
        r"\bdocument(?:ed|s|ation)?\b|\breadme\b|\bdocstrings?\b|\bchangelog\b|\bapi\s+docs?\b|\bjsdoc\b|\busage\s+guide\b", re.I)),
    ("refactored", re.compile(
        r"\brefactor(?:ed|s|ing)?\b|\brestructur(?:ed|es)\b|\bcleaned\s+up\b|\brenam(?:ed|es)\b|\bsimplif(?:ied|ies)\b|"
        r"\bextract(?:ed|s)\s+(?:[\w`'-]+\s+){0,4}(?:into|to|from)\b|\bmoved\s+\S+\s+(?:to|into)\b", re.I)),
    ("implemented", re.compile(
        r"\bimplement(?:ed|s)?\b|\badd(?:ed|s)?\b|\bcreat(?:ed|es)\b|\bbuil[dt]\b|\bintroduc(?:ed|es)\b|\bwired\b|"
        r"\bsupport(?:s|ed)?\b|\benabl(?:ed|es)\b|\bexpos(?:ed|es)\b|\bhandl(?:ed|es)\b|\bvalidat(?:ed|es)\b|"
        r"\breturns?\b|\ballows?\b|\bsends?\b|\bstores?\b|\brejects?\b|\bdisplays?\b|\bshows?\b|\brespond(?:s|ed)?\b|"
        r"\bnew\s+(?:endpoint|feature|function|component|route|page|command|module|class)\b", re.I)),
]

_SUBJECTIVE = re.compile(
    r"\b(?:intuitive(?:ly)?|user[- ]friendly|easy\s+to\s+(?:use|understand|read|navigate|learn)|beautiful(?:ly)?|"
    r"clean(?:er)?\s+(?:ui|design|look|interface)|elegant(?:ly)?|modern\s+(?:look|design|feel)|"
    r"looks?\s+(?:good|great|nice|professional|polished|modern)|pleasant|delightful|seamless(?:ly)?|polished|"
    r"professional[- ]looking|aesthetic(?:ally)?|visually\s+appealing|feels?\s+(?:fast|snappy|smooth|responsive|natural)|"
    r"simple\s+to\s+use|nicer?\s+(?:ui|ux|experience)|good\s+(?:ux|user\s+experience)|well[- ]designed|engaging|"
    r"attractive|user\s+experience\s+is\s+(?:good|great))\b", re.I)
_VAGUE = re.compile(r"\b(?:fast|quick(?:ly)?|responsive|performant|snappy|scalable|efficient(?:ly)?|robust)\b", re.I)
_MEASURABLE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:ms|milliseconds?|s|secs?|seconds?|minutes?|%|percent|kb|mb|gb|rps|qps|requests?|"
    r"users?|items?|x|chars?|characters?|px|retries|attempts?)\b", re.I)
_OUT_OF_SCOPE = re.compile(
    r"\b(?:n/a|not\s+applicable|out\s+of\s+scope|won'?t\s+(?:do|fix)|descoped|not\s+in\s+scope)\b|^~~.*~~$", re.I)
_NOT_CLAIMED = re.compile(
    r"\b(?:not\s+(?:yet\s+)?(?:been\s+)?(?:implemented|done|added|completed|finished|tested|verified|deployed|fixed|started)|"
    r"didn'?t|did\s+not|couldn'?t|could\s+not|unable\s+to|wasn'?t\s+able|was\s+not\s+able|haven'?t|have\s+not|"
    r"hasn'?t|has\s+not|not\s+yet|left\s+to\s+do|still\s+needs?\s+to|needs?\s+to\s+be\s+(?:done|implemented|added)|"
    r"deferred|blocked\s+on|todo:)", re.I)
_NONCLAIM_HEADING = re.compile(
    r"\b(?:next\s+steps?|todo|to\s+do|remaining|not\s+done|known\s+(?:issues|limitations|gaps)|limitations|"
    r"out\s+of\s+scope|future(?:\s+work)?|follow[- ]?ups?|open\s+questions|caveats|blocked|not\s+implemented|"
    r"what'?s\s+left|pending)\b", re.I)

_KNOWN_EXT = (
    "py|pyi|js|jsx|ts|tsx|mjs|cjs|mts|cts|json|md|rst|txt|yml|yaml|toml|cfg|ini|html|htm|css|scss|sql|sh|ps1|"
    "go|rs|java|rb|php|cs|kt|swift|vue|svelte|xml|lock|env|graphql|proto"
)
_PATH = re.compile(r"(?<![\w/.@-])((?:\.{0,2}/)?(?:[\w@.-]+/)*[\w.-]+\.(?:%s))(?::(\d+)(?:-(\d+))?)?(?![\w/])" % _KNOWN_EXT)
_BACKTICK = re.compile(r"`([^`\n]{1,200})`")
_CALL = re.compile(r"(?<![\w.`])([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*){0,3})\(\)")
_SNAKE = re.compile(r"(?<![\w./`-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![\w(`])")
_URL = re.compile(r"https?://[^\s<>()`\"']{3,300}")
_JSX = re.compile(r"<([A-Z][A-Za-z0-9]{1,60})\s*/?>")
_ROUTE = re.compile(r"(?:\b(GET|POST|PUT|PATCH|DELETE)\s+)?(/(?:api|v\d+|auth|admin|users?|graphql)(?:/[\w:{}\[\].-]*)*)")
_IDENT = re.compile(r"^[A-Za-z_$][\w$]*(?:(?:\.|::|#)[A-Za-z_$][\w$]*){0,3}(?:\(\))?$")
_CALL_WITH_ARGS = re.compile(r"^([A-Za-z_$][\w$]*(?:(?:\.|::|#)[A-Za-z_$][\w$]*){0,3})\((.{1,120})\)$")
# Words that make a sentence assert that this repository defines a name.
_DEFINE_VERB = re.compile(
    r"\b(?:add(?:ed|s|ing)?|implement(?:ed|s|ing)?|creat(?:ed|es|e|ing)|introduc(?:ed|es|e|ing)|defin(?:ed|es|e|ing)|"
    r"wr(?:ote|itten|ite|iting)|buil[dt]|expos(?:ed|es|e)|export(?:ed|s)?|renam(?:ed|es|e|ing)|mov(?:ed|es|e|ing)|"
    r"extract(?:ed|s)?|new)\b", re.I)
_FILE_VERB = re.compile(r"\b(?:updat(?:ed|es|e)|chang(?:ed|es|e)|modif(?:ied|ies|y)|edit(?:ed|s)?|touch(?:ed|es))\b", re.I)
_USAGE_BEFORE = re.compile(
    r"\b(?:using|uses?|used|with|via|through|calls?|calling|called|raises?|raising|raised|throws?|throwing|thrown|"
    r"returns?|returning|returned|from|imports?|importing|imported|on|of|as an?|as the|is|are|be|equals?|reads?|"
    r"reading|sets?|setting|accepts?|accepting|requires?|includes?|including|contains?|shows?|labelled|labeled|"
    r"named|than|like|by|for|reject(?:s|ed)?)\s+(?:the\s+|a\s+|an\s+)?$", re.I)
_DEF_AFTER = re.compile(r"^[`'\s]{0,3}(?:was|were|is|are|has been|have been|now)?\s*(?:added|implemented|created|introduced|"
                        r"defined|exported|exposed)\b", re.I)
_DATA_AFTER = re.compile(
    r"^[`'\s]{0,3}(?:field|column|key|property|attribute|parameter|param|argument|flag|option|header|label|button|link|"
    r"environment variable|env var|variable|setting|value|status|code|table|endpoint|route|event|message|text|"
    r"string|format|type)s?\b", re.I)
_DATA_BEFORE = re.compile(r"\b(?:field|column|key|property|attribute|parameter|param|argument|flag|option|header|"
                          r"label|button|setting|value|table|event|message)\s+$", re.I)
_CLAUSE_BREAK = re.compile(r"[.;!?](?=\s|$)|\bbut\b|\bso that\b|\bwhich\b|\bwhile\b")
_PATH_LINK = re.compile(r"\b(?:in|to|inside|into|within|under|at)\s+$", re.I)
_COMMAND_WORDS = {
    "python", "python3", "py", "pytest", "npm", "npx", "yarn", "pnpm", "node", "make", "go", "cargo", "git",
    "docker", "uv", "poetry", "tox", "jest", "vitest", "bash", "sh", "pip", "deno", "bun", "mvn", "gradle",
    "dotnet", "ruby", "rspec", "bundle", "php", "composer", "curl", "kubectl", "terraform",
}
_SHELL_FENCE_LANGS = {"sh", "bash", "shell", "console", "powershell", "ps1", "pwsh", "zsh", "cmd", "bat", "terminal"}
_RENAME = re.compile(r"\brenam(?:ed|e|es)\s+`?([\w.$]+)(?:\(\))?`?\s+(?:to|into|as)\s+`?([\w.$]+)", re.I)

STOPWORDS = {
    "a", "an", "the", "be", "been", "being", "to", "of", "in", "on", "for", "with", "and", "or", "is", "are",
    "was", "were", "it", "its", "this", "that", "these", "those", "by", "as", "at", "from", "must", "shall",
    "should", "may", "not", "never", "no", "can", "cannot", "will", "would", "could", "able", "all", "any",
    "each", "every", "when", "then", "given", "if", "so", "into", "onto", "than", "also", "now", "new", "i",
    "we", "you", "they", "he", "she", "has", "have", "had", "do", "does", "did", "done", "via", "using", "use",
    "used", "only", "just", "there", "their", "our", "my", "your", "which", "who", "what", "where", "how",
    "added", "add", "adds", "implemented", "implement", "implements", "created", "create", "creates", "fixed",
    "fix", "fixes", "updated", "update", "updates", "made", "make", "makes", "wrote", "write", "written",
    "file", "files", "function", "functions", "method", "class", "module", "code", "line", "lines", "change",
    "changes", "changed", "work", "works", "working", "properly", "correctly", "ensure", "ensures", "still",
    "after", "before", "same", "other", "some", "more", "most", "such", "own", "per", "out", "up", "down",
    "over", "under", "again", "very", "too", "s", "t", "e", "g", "ie", "eg", "etc", "required", "requires",
    "require", "need", "needs", "user", "users", "system", "feature", "test", "tests", "verify", "verified",
}


def split_identifier(name: str):
    parts = re.split(r"[_\-.$/:#\s]+", name)
    out = []
    for part in parts:
        out.extend(re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", part))
    return [p.lower() for p in out if p]


def stem(token: str) -> str:
    """One form for the forms of a word: delete, deletes, deleted, deleting; retry, retries; stop, stopping; key, keys."""
    if len(token) >= 4 and token.endswith("s") and not token.endswith(("ss", "us")):
        token = token[:-1]
    verb = re.match(r"(\w*[aeiouy]\w*?)(?:ing|(?<!e)ed)$", token)
    if verb and len(verb.group(1)) >= 3:
        token = verb.group(1)
    elif len(token) >= 4 and token.endswith("e"):
        token = token[:-1]
    if len(token) >= 4 and token[-1] == token[-2]:
        token = token[:-1]
    return token[:-1] + "y" if len(token) >= 4 and token.endswith("i") else token


def content_tokens(text: str):
    tokens = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text or ""):
        for piece in split_identifier(word):
            if len(piece) < 2 or piece in STOPWORDS or piece.isdigit():
                continue
            tokens.append(stem(piece))
    return tokens


def classify(text: str) -> str:
    for name, pattern in _TYPE_RULES:
        if pattern.search(text):
            return name
    return "other"


def matched_types(text: str):
    return [name for name, pattern in _TYPE_RULES if pattern.search(text)]


def modality(text: str):
    upper = _RFC_UPPER.search(text)
    if upper:
        word = upper.group(1)
        mapping = {
            "MUST NOT": "must_not", "SHALL NOT": "must_not", "MUST": "must", "SHALL": "must", "REQUIRED": "must",
            "SHOULD NOT": "should_not", "NOT RECOMMENDED": "should_not", "SHOULD": "should",
            "RECOMMENDED": "should", "MAY": "may", "OPTIONAL": "may",
        }
        return mapping[word], True
    lower = _RFC_LOWER.search(text)
    if lower:
        word = lower.group(1).lower()
        if word in ("must not", "shall not", "cannot", "can not", "must never", "never", "no longer"):
            return "must_not", False
        if word in ("should not", "should never"):
            return "should_not", False
        if word == "should":
            return "should", False
        return "must", False
    return None, False


def subjective_terms(text: str, claim_type: str):
    terms = sorted({m.group(0).lower() for m in _SUBJECTIVE.finditer(text)})
    if not terms and claim_type in ("performance", "other", "implemented", "refactored"):
        vague = sorted({m.group(0).lower() for m in _VAGUE.finditer(text)})
        if vague and not _MEASURABLE.search(text):
            terms = vague
    return terms


def _classify_backtick(content: str, refs):
    body = content.strip()
    if not body:
        return
    first = body.split()[0].lower() if body.split() else ""
    if first in _COMMAND_WORDS or (first.startswith("./") and " " in body):
        refs["commands"].append(body)
        return
    route = re.match(r"^(?:(GET|POST|PUT|PATCH|DELETE)\s+)?(/[\w:{}\[\]./-]*)$", body)
    if route and "." not in body.rsplit("/", 1)[-1]:
        refs["routes"].append(((route.group(1) or "").upper(), route.group(2)))
        return
    jsx = re.match(r"^<([A-Za-z][\w.]*)\s*/?>$", body)
    if jsx:
        refs["symbols"].append(jsx.group(1))
        return
    path = _PATH.fullmatch(body) if " " not in body else None
    if path:
        refs["files"].append(_norm_path(path.group(1)))
        return
    if ("/" in body or "\\" in body) and " " not in body and not body.startswith("http"):
        refs["files"].append(_norm_path(body.split(":")[0]))
        return
    if _IDENT.match(body):
        name = body[:-2] if body.endswith("()") else body
        refs["symbols"].append(name.replace("::", ".").replace("#", "."))
        return
    call = _CALL_WITH_ARGS.match(body)
    if call:
        refs["symbols"].append(call.group(1).replace("::", ".").replace("#", "."))
        if re.search(r"[A-Za-z_]", call.group(2)):
            refs.setdefault("signatures", []).append(call.group(1))
        return


def _norm_path(path: str) -> str:
    path = path.replace("\\", "/").strip().strip("'\"")
    while path.startswith("./"):
        path = path[2:]
    return path


def _clause_around(text, start, end):
    """The clause that contains text[start:end], split at sentence punctuation and a few conjunctions."""
    left = 0
    for m in _CLAUSE_BREAK.finditer(text, 0, start):
        left = m.end()
    m = _CLAUSE_BREAK.search(text, end)
    right = m.start() if m else len(text)
    return text[left:start], text[end:right]


def reference_meta(text: str, refs):
    """For each symbol or file reference: does the text assert that this repository defines it?"""
    meta = {}
    signatures = set(refs.get("signatures", []))
    files = list(refs.get("files", []))

    def occurrences(name):
        for m in re.finditer(r"`([^`\n]{1,200})`", text):
            body = m.group(1).strip()
            base = body[:-2] if body.endswith("()") else body
            call = _CALL_WITH_ARGS.match(body)
            if base == name or (call and call.group(1) == name) or base.rstrip("/") == name:
                yield m.start(), m.end()
        for m in re.finditer(r"(?<![\w./`-])" + re.escape(name) + r"(?:\(\))?(?![\w`])", text):
            yield m.start(), m.end()

    for kind, names in (("symbol", refs.get("symbols", []) + refs.get("weak_symbols", [])), ("file", files)):
        for name in names:
            info = meta.setdefault(name, {"kind": kind, "asserted": False, "data_term": False, "signature": name in signatures,
                                          "path_qualified": False})
            for start, end in occurrences(name):
                before, after = _clause_around(text, start, end)
                tail = before[-40:]
                usage = bool(_USAGE_BEFORE.search(tail))
                if _DATA_AFTER.match(after) or _DATA_BEFORE.search(tail):
                    info["data_term"] = True
                defined = (_DEFINE_VERB.search(before) and not usage) or _DEF_AFTER.match(after)
                if kind == "file" and _FILE_VERB.search(before) and not usage:
                    defined = True
                if kind == "file" and _DEFINE_VERB.search(before) and _PATH_LINK.search(tail):
                    defined = True
                if defined:
                    info["asserted"] = True
                if kind == "symbol" and any(f in before + after for f in files) and re.search(
                        r"\b(?:in|inside|within|from|of|to|into)\s+[`'\"]?[\w./-]+\.\w+", after + " " + before):
                    info["path_qualified"] = True
            if info["signature"] or (info["path_qualified"] and kind == "symbol"):
                info["asserted"] = True
            if info["data_term"] and kind == "symbol":
                info["asserted"] = False
    return meta


def references(text: str):
    refs = {"files": [], "symbols": [], "weak_symbols": [], "commands": [], "urls": [], "routes": [], "signatures": []}
    for m in _URL.finditer(text):
        refs["urls"].append(m.group(0).rstrip(".,;:"))
    stripped = _URL.sub(" ", text)
    for m in _BACKTICK.finditer(stripped):
        _classify_backtick(m.group(1), refs)
    no_ticks = _BACKTICK.sub(" ", stripped)
    for m in _PATH.finditer(no_ticks):
        refs["files"].append(_norm_path(m.group(1)))
    for m in _CALL.finditer(no_ticks):
        refs["symbols"].append(m.group(1))
    for m in _JSX.finditer(stripped):
        refs["symbols"].append(m.group(1))
    path_free = _PATH.sub(" ", no_ticks)
    for m in _SNAKE.finditer(path_free):
        refs["weak_symbols"].append(m.group(1))
    for m in _ROUTE.finditer(no_ticks):
        refs["routes"].append(((m.group(1) or "").upper(), m.group(2)))
    out = {}
    for key, values in refs.items():
        seen = []
        for value in values:
            if value not in seen:
                seen.append(value)
        out[key] = seen
    out["weak_symbols"] = [w for w in out["weak_symbols"] if w not in out["symbols"]]
    out["routes"] = [{"method": m, "path": p} for m, p in out["routes"]]
    return out


_BOUND_UPPER = re.compile(r"\b(?:at\s+most|no\s+more\s+than|maximum(?:\s+of)?|max(?:imum)?\.?|up\s+to|under|less\s+than|"
                          r"below|fewer\s+than|within|<=?)\s*(\d+(?:\.\d+)?)\s*([a-z%]+)?", re.I)
_BOUND_LOWER = re.compile(r"\b(?:at\s+least|no\s+less\s+than|no\s+fewer\s+than|minimum(?:\s+of)?|min\.?|more\s+than|"
                          r"over|above|greater\s+than|>=?)\s*(\d+(?:\.\d+)?)\s*([a-z%]+)?", re.I)


def numeric_bounds(text: str):
    bounds = []
    for m in _BOUND_UPPER.finditer(text):
        bounds.append({"kind": "upper", "value": float(m.group(1)), "unit": (m.group(2) or "").lower()})
    for m in _BOUND_LOWER.finditer(text):
        bounds.append({"kind": "lower", "value": float(m.group(1)), "unit": (m.group(2) or "").lower()})
    return bounds


class Item:
    __slots__ = ("source", "line", "raw", "label", "explicit_label", "checked", "heading", "gwt", "listed")

    def __init__(self, source, line, raw, label=None, explicit_label=False, checked=None, heading=None, gwt=None,
                 listed=False):
        self.listed = listed
        self.source = source
        self.line = line
        self.raw = raw
        self.label = label
        self.explicit_label = explicit_label
        self.checked = checked
        self.heading = heading
        self.gwt = gwt


def _strip_markup(text: str) -> str:
    return text.strip()


def _clean_label_text(text: str) -> str:
    return re.sub(r"^(?:\*\*|__)\s*", "", text.strip()).strip()


def _iter_lines(text: str):
    """Yield (line_no, line, in_code, fence_lang)."""
    in_code = False
    lang = ""
    for number, line in enumerate(text.splitlines(), start=1):
        fence = _FENCE.match(line)
        if fence:
            if not in_code:
                in_code = True
                lang = line.strip()[3:].strip().lower()
            else:
                in_code = False
                lang = ""
            continue
        yield number, line, in_code, lang


def _split_compound(text: str):
    parts = [p.strip(" ,;") for p in _COMPOUND_SPLIT.split(text)]
    parts = [p for p in parts if len(p.split()) >= 2]
    return parts or [text]


def _split_sentences(text: str):
    return [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]


def extract_items(text: str, source: str):
    """Split a document into raw items. Returns (items, commands_in_code)."""
    items = []
    code_commands = []
    heading = None
    heading_level = 99
    scenario = None
    gwt_lines = []

    def flush_gwt():
        nonlocal scenario, gwt_lines
        if not gwt_lines:
            scenario = None
            return
        parts = {"given": [], "when": [], "then": []}
        last = "given"
        for kw, body in gwt_lines:
            kw = kw.lower()
            if kw in parts:
                last = kw
            parts[last].append(body.strip())
        title = scenario[1] if scenario else ""
        line_no = scenario[0] if scenario else gwt_lines_start[0]
        label = None
        explicit = False
        lm = (_LABEL.match(title) or _SCENARIO_LABEL.match(title)) if title else None
        if lm:
            label, title, explicit = lm.group("id").upper(), lm.group("text"), True
        pieces = []
        for key in ("given", "when", "then"):
            if parts[key]:
                pieces.append(key.capitalize() + " " + " and ".join(parts[key]))
        body = ", ".join(pieces)
        raw = (title.strip() + ": " + body) if title.strip() else body
        items.append(Item(source, line_no, raw, label=label, explicit_label=explicit, heading=heading,
                          gwt={k: v for k, v in parts.items()}))
        scenario = None
        gwt_lines = []

    gwt_lines_start = [0]
    for number, line, in_code, lang in _iter_lines(text):
        if in_code:
            stripped = line.strip().lstrip("$> ").strip()
            if lang in _SHELL_FENCE_LANGS and stripped and stripped.split()[0].lower() in _COMMAND_WORDS:
                code_commands.append((number, stripped))
            continue
        if not line.strip():
            if gwt_lines and scenario is None:
                flush_gwt()
            continue
        hm = _HEADING.match(line)
        if hm:
            flush_gwt()
            level = len(hm.group(1))
            title = hm.group(2)
            if heading is None or level <= heading_level or not _NONCLAIM_HEADING.search(heading or ""):
                heading, heading_level = title, level
            continue
        sc = _SCENARIO.match(line)
        if sc:
            flush_gwt()
            scenario = (number, sc.group("title"))
            continue
        gm = _GWT.match(line)
        if gm and (scenario is not None or gwt_lines or gm.group("kw").lower() == "given"):
            if not gwt_lines:
                gwt_lines_start[0] = number
            gwt_lines.append((gm.group("kw"), gm.group("text")))
            continue
        flush_gwt()
        ph = _PSEUDO_HEADING.match(line)
        if ph and not _LIST.match(line):
            heading, heading_level = ph.group(1), 7
            continue
        lm = _LIST.match(line)
        if lm:
            body = lm.group("body").strip()
            checked = None
            cm = _CHECK.match(body)
            if cm:
                checked = cm.group("mark") in ("x", "X", "✓", "✔")
                body = cm.group("text").strip()
            label, explicit = None, False
            lab = _LABEL.match(_strip_markup(body))
            if lab:
                label, body, explicit = lab.group("id").upper(), _clean_label_text(lab.group("text")), True
            items.append(Item(source, number, body, label=label, explicit_label=explicit, checked=checked,
                              heading=heading, listed=True))
            continue
        lab = _LABEL.match(_strip_markup(line.strip()))
        if lab:
            items.append(Item(source, number, _clean_label_text(lab.group("text")), label=lab.group("id").upper(),
                              explicit_label=True, heading=heading))
            continue
        for sentence in _split_sentences(line.strip()):
            items.append(Item(source, number, sentence, heading=heading))
        if len(items) > MAX_ITEMS:
            break
    flush_gwt()
    return items[:MAX_ITEMS], code_commands


def _is_claim_like(text: str, source: str) -> bool:
    if source in ("criteria",):
        return True
    if len(text.split()) < 2:
        return False
    if text.rstrip().endswith("?"):
        return False
    if classify(text) != "other":
        return True
    refs = references(text)
    return bool(refs["files"] or refs["symbols"])


def build_entries(text: str, source: str):
    """Return (entries, code_commands). Entries are plain dicts."""
    items, code_commands = extract_items(text, source)
    entries = []
    counters = {}
    prefix = {"agent_summary": "S", "criteria": "C", "plan": "P", "user": "U"}.get(source, "X")
    any_rfc = any(_RFC_UPPER.search(it.raw) or _RFC_LOWER.search(it.raw) for it in items)
    for item in items:
        raw = item.raw.strip()[:MAX_ITEM_CHARS]
        if not raw:
            continue
        parts = [raw]
        if source in ("agent_summary", "plan") and not item.gwt:
            parts = _split_compound(raw)
        for part in parts:
            if source == "criteria":
                # Keep list items, labelled lines and scenarios. In a prose document
                # that uses requirement language, keep only requirement sentences.
                has_rfc = bool(_RFC_UPPER.search(part) or _RFC_LOWER.search(part))
                if not (item.gwt or item.explicit_label or item.listed or has_rfc or not any_rfc):
                    continue
            elif not _is_claim_like(part, source):
                continue
            entries.append(_make_entry(item, part, source, prefix, counters))
    return entries, code_commands


def _make_entry(item: Item, part: str, source: str, prefix: str, counters):
    counters[prefix] = counters.get(prefix, 0) + 1
    text = clean_line(part, 400)
    raw = strip_controls(part)[:400]
    claim_type = classify(raw)
    mod, rfc = modality(raw)
    # References come from the unredacted text (redaction must not hide a file or symbol name);
    # each reference is sanitized on its own before it is stored.
    raw_refs = references(raw)
    meta = reference_meta(raw, raw_refs)
    refs = _clean_refs(raw_refs)
    expected_absent = []
    rename = _RENAME.search(text)
    if rename:
        expected_absent.append(rename.group(1).rstrip("()"))
    if claim_type == "removed":
        expected_absent.extend(refs["symbols"])
    claimed = True
    reason = None
    if source in ("agent_summary", "plan"):
        if item.checked is False:
            claimed, reason = False, "unchecked checklist item"
        elif item.heading and _NONCLAIM_HEADING.search(item.heading):
            claimed, reason = False, "listed under heading '%s'" % clean_line(item.heading, 60)
        elif _NOT_CLAIMED.search(text):
            claimed, reason = False, "text states the work was not done"
    out_of_scope = bool(_OUT_OF_SCOPE.search(text)) or item.raw.strip().startswith("~~")
    subjective = subjective_terms(text, claim_type)
    entry = {
        "source": source,
        "label": item.label if item.label else "%s%d" % (prefix, counters[prefix]),
        "explicit_label": bool(item.explicit_label),
        "line": item.line,
        "text": text,
        "claim_type": claim_type,
        "matched_types": matched_types(text),
        "claimed": claimed,
        "not_claimed_reason": reason,
        "modality": mod,
        "rfc2119_keyword": bool(rfc),
        "gwt": item.gwt,
        "subjective_terms": subjective,
        "out_of_scope": out_of_scope,
        "references": refs,
        "reference_meta": {clean_line(k, 200): v for k, v in meta.items()},
        "expected_absent": sorted(set(expected_absent)),
        "numeric_bounds": numeric_bounds(text),
        "heading": clean_line(item.heading, 80) if item.heading else None,
    }
    return entry


_EXACT_VALUE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(ms|milliseconds?|seconds?|secs?|s|minutes?|mins?|hours?|days?|"
                         r"%|percent|kb|mb|gb|characters?|chars?|attempts?|retries|items?|users?|requests?)\b", re.I)


def exact_values(text: str):
    """Numbers with units that are not part of a bound (at least, at most, under, ...)."""
    bounded = {m.start(1) for m in _BOUND_UPPER.finditer(text)} | {m.start(1) for m in _BOUND_LOWER.finditer(text)}
    out = []
    for m in _EXACT_VALUE.finditer(text):
        if m.start(1) not in bounded:
            unit = m.group(2).lower().rstrip("s") or "s"
            out.append((float(m.group(1)), unit))
    return out


def _clean_refs(refs):
    out = {}
    for key, values in refs.items():
        if key == "routes":
            out[key] = [{"method": r["method"], "path": clean_line(r["path"], 200)} for r in values]
        else:
            out[key] = [clean_line(v, 200) for v in values]
    return out


def find_contradictions(criteria):
    """Pairs of criteria that contradict each other (deterministic heuristics)."""
    found = []
    prepared = []
    for c in criteria:
        if not c.get("claimed", True) or c.get("out_of_scope"):
            continue
        tokens = set(content_tokens(re.sub(r"\d+(?:\.\d+)?", " ", c["text"])))
        prepared.append((c, tokens))
    for i in range(len(prepared)):
        a, ta = prepared[i]
        for j in range(i + 1, len(prepared)):
            b, tb = prepared[j]
            if not ta or not tb:
                continue
            inter = ta & tb
            union = ta | tb
            jaccard = len(inter) / len(union) if union else 0.0
            # A plain statement in a criteria document is a requirement: treat it like "must".
            ma, mb = a.get("modality") or "must", b.get("modality") or "must"
            polar = {("must", "must_not"), ("must_not", "must"), ("should", "should_not"), ("should_not", "should"),
                     ("must", "should_not"), ("should_not", "must"), ("must_not", "should"), ("should", "must_not")}
            if (ma, mb) in polar and jaccard >= 0.7:
                found.append({"a": a["label"], "b": b["label"], "kind": "opposite_modality",
                              "shared_terms": sorted(inter)})
                continue
            va, vb = exact_values(a["text"]), exact_values(b["text"])
            if len(va) == 1 and len(vb) == 1 and va[0][1] == vb[0][1] and va[0][0] != vb[0][0] and jaccard >= 0.8 \
                    and ma == mb:
                found.append({"a": a["label"], "b": b["label"], "kind": "conflicting_values", "shared_terms": sorted(inter),
                              "detail": "%g versus %g %s" % (va[0][0], vb[0][0], va[0][1])})
                continue
            if len(inter) >= 2 and jaccard >= 0.5:
                for ba in a.get("numeric_bounds", []):
                    for bb in b.get("numeric_bounds", []):
                        if ba["unit"] != bb["unit"]:
                            continue
                        lower, upper = (ba, bb) if ba["kind"] == "lower" else (bb, ba)
                        if lower["kind"] == "lower" and upper["kind"] == "upper" and lower["value"] > upper["value"]:
                            found.append({"a": a["label"], "b": b["label"], "kind": "incompatible_bounds",
                                          "shared_terms": sorted(inter),
                                          "detail": "lower bound %g > upper bound %g %s" % (
                                              lower["value"], upper["value"], lower["unit"])})
                            break
                    else:
                        continue
                    break
    return found


def link_label_pattern(label: str):
    m = re.match(r"^([A-Za-z]+)[-_.]?(\d+(?:\.\d+)*)$", label)
    if not m:
        return re.compile(r"(?<![\w-])" + re.escape(label) + r"(?![\w-])", re.I)
    return re.compile(r"(?<![\w-])" + re.escape(m.group(1)) + r"[-_. ]?" + re.escape(m.group(2)) + r"(?![\w.-]?\d)", re.I)
