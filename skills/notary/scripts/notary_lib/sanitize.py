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

_SECRET_PATTERNS = [
    ("pem_private_key", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("stripe_live_key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*")),
]
_URL_CREDS = re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.\-]{1,15}://)([^/\s:@]{1,128}):([^/\s@]{1,256})@")
_ASSIGNMENT = re.compile(
    r"(?i)\b((?:[A-Za-z0-9]+[_-])?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|"
    r"client[_-]?secret|private[_-]?key))\b(\s*[:=]\s*)(['\"]?)([^\s'\"]{6,})(\3)")


def _looks_secret(value: str, quoted: bool) -> bool:
    """A value bound to a secret-like key that is not ordinary prose."""
    if value.startswith("[REDACTED"):
        return False
    if quoted:
        return True
    has_digit = any(c.isdigit() for c in value)
    has_symbol = any(c in "-_/+=.$!@#%^&*" for c in value)
    has_upper = any(c.isupper() for c in value[1:])
    return has_digit or has_symbol or has_upper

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


def redact(text: str):
    """Return (redacted_text, number_of_redactions)."""
    count = 0
    for name, pattern in _SECRET_PATTERNS:
        text, n = pattern.subn("[REDACTED:%s]" % name, text)
        count += n
    text, n = _URL_CREDS.subn(lambda m: m.group(1) + "[REDACTED]@", text)
    count += n

    hits = [0]

    def _assign(match):
        if not _looks_secret(match.group(4), bool(match.group(3))):
            return match.group(0)
        hits[0] += 1
        return match.group(1) + match.group(2) + match.group(3) + "[REDACTED]" + match.group(5)

    text = _ASSIGNMENT.sub(_assign, text)
    count += hits[0]
    return text, count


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
