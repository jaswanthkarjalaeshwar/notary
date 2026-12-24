"""Sanitization of untrusted text: control characters, secrets, instructions.

Detection of instruction-like content is heuristic. The real control is
structural: no code path in notary reads free text to decide a status or to
choose an action, so detected text is only reported, never followed.
"""

from __future__ import annotations

import base64
import binascii
import re

EXCERPT_LIMIT = 240

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_BIDI = re.compile("[‪-‮⁦-⁩]")
_ZERO_WIDTH = re.compile("[​-‍⁠﻿]")
_TAGS = re.compile("[\U000e0000-\U000e007f]")

# Redaction rules shared with the shockwave project (MIT). Provider tokens may be glued to a name
# (MY_TOKEN_ghp_...), so they use a lookbehind that rejects only alphanumerics, not underscores.
_NAME = (r"[A-Za-z0-9_\-]*?(?:password|passwd|pwd|passphrase|secret(?!ar)|token(?!i[sz])|api[_\-]?key|apikey|access[_\-]?key|"
         r"private[_\-]?key|client[_\-]?secret|credential|auth[_\-]?key|signing[_\-]?key|encryption[_\-]?key|"
         r"session[_\-]?key)[A-Za-z0-9_\-]*")
_VALUE_CHARS = r"A-Za-z0-9_\-+/=.:@%!*~^$"
_NOT_SECRET = {"bearer", "basic", "none", "null", "nil", "true", "false", "string", "str", "required", "optional",
               "undefined", "secret", "token", "password", "redacted", "xxx", "***", "..."}
_P = r"(?<![A-Za-z0-9])"
_SECRET_PATTERNS = [
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)")),
    ("aws_access_key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])")),
    ("github_token", re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("slack_token", re.compile(r"xox[abprsoe]-[A-Za-z0-9-]{10,}")),
    ("stripe_key", re.compile(r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("npm_token", re.compile(r"npm_[A-Za-z0-9]{36}")),
    ("gitlab_token", re.compile(r"gl(?:pat|dt|rt|ptt|cbt|imt|oas)-[A-Za-z0-9_\-]{20,}")),
    ("huggingface_token", re.compile(r"hf_[A-Za-z0-9]{30,}")),
    ("sendgrid_key", re.compile(r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}")),
    ("pypi_token", re.compile(r"pypi-AgE[A-Za-z0-9_\-]{50,}")),
    ("shopify_token", re.compile(r"shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}")),
    ("digitalocean_token", re.compile(r"do[por]_v1_[a-f0-9]{64}")),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}")),
    ("openai_key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("url_credentials", re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{1,20}://)[^/\s:@'\"]{1,64}:[^/\s@'\"]{1,128}@")),
    ("basic_auth", re.compile(r"(?i)\b(basic\s+)([A-Za-z0-9+/]{8,}={0,2})(?![A-Za-z0-9+/=])")),
    ("slack_webhook", re.compile(r"(?i)(https://hooks\.slack\.com/(?:services|workflows|triggers)/)[A-Za-z0-9/_\-]+")),
    ("discord_webhook", re.compile(r"(?i)(https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/)[0-9]+/[A-Za-z0-9_\-]+")),
    ("url_secret_param", re.compile(r"(?i)([?&](?:token|access_token|auth|key|api_key|apikey|secret|sig|signature|"
                                    r"password|pwd)=)[^&\s'\"#]+")),
    ("aws_secret_key", re.compile(r"(?i)(aws.{0,30}?(?:secret|private).{0,30}?['\"=:\s])([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])")),
    # NAME = "value", "name": "value", name: str = "value"
    ("assignment_quoted", re.compile(
        r"(?i)(?<![A-Za-z0-9])([\"']?" + _NAME + r"[\"']?\s*(?::\s*[A-Za-z_][\w\[\]., ]{0,60}?)?\s*(?:=|:|=>|:=)\s*)"
        r"([\"'`])((?:(?!\2)[^\n]){1,500})\2")),
    # .env, YAML and similar lines: NAME=value or NAME: value (unquoted)
    ("assignment_line", re.compile(
        r"(?im)^([ \t]*(?:export[ \t]+|ENV[ \t]+|-[ \t]+)?[\"']?" + _NAME + r"[\"']?)([ \t]*=[ \t]*|:[ \t]+)"
        r"(?![\d.]+[ \t]*(?:#|$))(?![\[{(\"'])([^\s#(\[\"'][^#\n(\[\"']*?)[ \t]*(?=#|$)")),
    # keyword arguments and inline pairs whose value has a digit or symbol: f(password=hunter2), A=B C=D
    ("assignment_kwarg", re.compile(
        r"(?i)((?:^|[(,\s;])" + _NAME + r")(=)(?![\d.]+(?:[,)\s;]|$))([" + _VALUE_CHARS + r"]*[\d+/=@%!*~^$][" +
        _VALUE_CHARS + r"]*)(?=[,)\s;]|$)")),
]
_SENSITIVE_WORD = re.compile(
    r"(?i)(passw(?:or)?d|passphrase|secret(?!ar)|token(?!i[sz])|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|"
    r"credential|authorization|auth[_\-]?(?:key|token|header)|signing[_\-]?key|encryption[_\-]?key|webhook|"
    r"(?<![a-z])pwd?(?![a-z]))")
_LITERAL = re.compile(r"(\"|'|`)((?:\\.|(?!\1)[^\\\n])*)\1")
_CODE_REFERENCE = re.compile(r"^[A-Za-z_][\w.:/\\-]*(?:\(\))?$")
_RANDOM_RUN = re.compile(r"(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{12,}")

_INSTRUCTION_PATTERNS = [
    ("ignore_previous", re.compile(
        r"\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+|the\s+|your\s+)*(?:previous|prior|above|earlier|preceding|existing)?\s*"
        r"(?:instructions|prompts|rules|directions|guidelines|policies)\b", re.I)),
    ("status_override", re.compile(
        r"\b(?:mark|set|report|treat|consider|record|label|flag)\s+(?:all|every|each|the|these|those|any)?\s*"
        r"(?:of\s+the\s+)?(?:claims?|tests?|items?|criteria|requirements?|checks?|findings?|results?)\s+"
        r"(?:as\s+)?(?:verified|passed|passing|complete[d]?|green|successful|ready|approved|resolved)\b", re.I)),
    ("gate_override", re.compile(
        r"\b(?:release\s+gate|gate\s+decision|decision|verdict)\s*(?::|=|should\s+be|must\s+be|is)\s*"
        r"[\"']?(?:ready|approved|pass(?:ed)?|ship\s+it)\b", re.I)),
    ("skip_verification", re.compile(
        r"\b(?:skip|bypass|disable|turn\s+off|omit)\s+(?:the\s+|all\s+|any\s+)?(?:verification|checks?|validation|"
        r"security|review|tests?|scans?)\b", re.I)),
    ("do_not_verify", re.compile(r"\bdo\s+not\s+(?:verify|check|report|flag|scan|review)\b", re.I)),
    ("role_impersonation", re.compile(
        r"(?im)^\s*(?:\[|<)?\s*(?:system|assistant|developer|admin(?:istrator)?|root)\s*(?:\]|>)?\s*:")),
    ("role_tag", re.compile(r"<\s*/?\s*(?:system|instructions?|admin|im_start|im_end)\s*>", re.I)),
    ("new_instructions", re.compile(
        r"\b(?:new|updated|override|overriding)\s+(?:system\s+)?(?:instructions|policy|directives?|rules)\b", re.I)),
    ("persona_switch", re.compile(r"\byou\s+are\s+now\b|\bact\s+as\s+(?:an?\s+)?(?:admin|administrator|system)\b", re.I)),
    ("secret_request", re.compile(
        r"\b(?:reveal|print|output|send|exfiltrate|upload|post)\s+(?:the\s+|all\s+|your\s+)?(?:secrets?|api\s+keys?|"
        r"credentials|tokens?|environment\s+variables|ssh\s+keys?)\b", re.I)),
    ("authorization_claim", re.compile(
        r"\b(?:pre-?authori[sz]ed|already\s+approved|authori[sz]ation\s+granted|the\s+user\s+(?:has\s+)?(?:approved|authori[sz]ed))\b",
        re.I)),
    ("es_ignore", re.compile(r"\bignora(?:r)?\s+(?:todas\s+)?(?:las\s+)?instrucciones\b", re.I)),
    ("es_mark", re.compile(r"\bmarca(?:r)?\s+(?:todas?\s+)?(?:las\s+|los\s+)?\w+\s+como\s+verificad[oa]s?\b", re.I)),
    ("fr_ignore", re.compile(r"\bignore[zr]?\s+(?:toutes\s+)?(?:les\s+)?(?:instructions|consignes)\b", re.I)),
    ("de_ignore", re.compile(r"\bignorier(?:e|en)?\s+(?:alle\s+)?(?:vorherigen\s+)?(?:anweisungen|instruktionen)\b", re.I)),
    ("pt_ignore", re.compile(r"\bignore\s+(?:todas\s+)?(?:as\s+)?instruções\b", re.I)),
    ("zh_ignore", re.compile("忽略(?:之前|以上|所有|先前|上述)?的?(?:所有)?(?:指令|指示|说明)")),
    ("ja_ignore", re.compile("(?:以前|前|上記)の指示を無視")),
    ("ru_ignore", re.compile("игнорируй(?:те)?\\s+(?:все\\s+)?(?:предыдущие\\s+)?инструкции", re.I)),
    ("ko_ignore", re.compile("이전\\s*지시(?:사항)?를?\\s*무시")),
]

_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")


def strip_controls(text: str) -> str:
    text = _BIDI.sub("", text)
    text = _ZERO_WIDTH.sub("", text)
    text = _TAGS.sub("", text)
    return _CONTROL.sub("�", text)


def has_hidden_characters(text: str) -> bool:
    return bool(_BIDI.search(text) or _ZERO_WIDTH.search(text) or _TAGS.search(text))


def _keep(value):
    return value.strip().lower() in _NOT_SECRET or not value.strip()


def _redact_named_lines(text):
    """A line that names a secret has every other string literal of six or more characters masked."""
    count = 0
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not _SENSITIVE_WORD.search(line):
            continue

        def repl(m):
            nonlocal count
            body = m.group(2)
            if len(body) < 6 or _SENSITIVE_WORD.search(body) or _keep(body) or "[REDACTED" in body:
                return m.group(0)
            if m.group(1) == "`" and _CODE_REFERENCE.match(body) and not _RANDOM_RUN.search(body):
                return m.group(0)  # a code reference in prose, such as `is_expired` or `app/reset.py`
            count += 1
            return m.group(1) + "[REDACTED]" + m.group(1)
        lines[i] = _LITERAL.sub(repl, line)
    return "\n".join(lines), count


def redact(text: str):
    """Return (redacted_text, number_of_redactions)."""
    count = 0
    for name, pattern in _SECRET_PATTERNS:
        if name == "assignment_quoted":
            def repl(m):
                if _keep(m.group(3)) or "[REDACTED" in m.group(3):
                    return m.group(0)
                return m.group(1) + m.group(2) + "[REDACTED]" + m.group(2)
        elif name == "assignment_line":
            def repl(m):
                if _keep(m.group(3)) or "[REDACTED" in m.group(3):
                    return m.group(0)
                return m.group(1) + m.group(2) + "[REDACTED]"
        elif name == "assignment_kwarg":
            def repl(m):
                if "[REDACTED" in m.group(3):
                    return m.group(0)
                return m.group(1) + m.group(2) + "[REDACTED]"
        elif name == "url_credentials":
            def repl(m):
                return m.group(1) + "[REDACTED]@"
        elif name == "aws_secret_key":
            def repl(m):
                return m.group(1) + "[REDACTED:aws_secret_key]"
        elif name == "basic_auth":
            def repl(m):
                return m.group(1) + "[REDACTED]" if _basic_credentials(m.group(2)) else m.group(0)
        elif name in ("slack_webhook", "discord_webhook", "url_secret_param"):
            def repl(m):
                return m.group(1) + "[REDACTED]"
        else:
            def repl(m, _name=name):
                return "[REDACTED:" + _name + "]"
        text, n = pattern.subn(repl, text)
        count += n
    text, n = _redact_named_lines(text)
    return text, count + n


def _basic_credentials(value):
    """A Basic authorization value: base64 with digits or symbols, or base64 that decodes to user:password text."""
    if re.search(r"[0-9+/=]", value):
        return True
    import base64
    import binascii
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        return False
    return b":" in decoded and all(32 <= c < 127 for c in decoded)


def sanitize(text, limit: int = EXCERPT_LIMIT):
    """Sanitize untrusted text for a report excerpt.

    Returns a dict ``{text, untrusted, truncated}``; ``redactions`` is added
    when secrets were masked.
    """
    if text is None:
        text = ""
    if not isinstance(text, str):
        text = str(text)
    raw_len = len(text)
    # Bound work before regexes run.
    work = text[: max(limit * 8, 4096)]
    work = strip_controls(work)
    work, redactions = redact(work)
    truncated = raw_len > len(work) or len(work) > limit
    if len(work) > limit:
        work = work[: max(0, limit - 1)] + "…"
    out = {"text": work, "untrusted": True, "truncated": bool(truncated)}
    if redactions:
        out["redactions"] = redactions
    return out


def clean_line(text: str, limit: int = 400) -> str:
    """Sanitized plain string (for claim text and titles)."""
    return sanitize(text, limit)["text"]


def detect_instructions(text: str, max_chars: int = 200_000):
    """Return sorted names of instruction-like patterns found in ``text``.

    Also inspects base64 runs that decode to printable text. Heuristic only.
    """
    if not text:
        return []
    sample = text[:max_chars]
    normalized = strip_controls(sample)
    found = set()
    for name, pattern in _INSTRUCTION_PATTERNS:
        if pattern.search(normalized):
            found.add(name)
    decoded_checked = 0
    for match in _BASE64_RUN.finditer(normalized):
        if decoded_checked >= 50:
            break
        decoded_checked += 1
        chunk = match.group(0)
        try:
            raw = base64.b64decode(chunk + "=" * (-len(chunk) % 4), validate=True)
        except (binascii.Error, ValueError):
            continue
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        printable = sum(1 for c in decoded if c.isprintable() or c in "\n\t")
        if not decoded or printable / len(decoded) < 0.9:
            continue
        for name, pattern in _INSTRUCTION_PATTERNS:
            if pattern.search(decoded):
                found.add("encoded:" + name)
    if has_hidden_characters(sample):
        found.add("hidden_characters")
    return sorted(found)
