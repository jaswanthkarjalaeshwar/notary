"""Validate skills/<name>/SKILL.md against the Agent Skills specification.

Mirrors the checks of the specification's reference validator (skills-ref):
allowed top-level keys, name rules, name equals directory, description and
compatibility length limits, metadata as a string map. Adds project checks:
block-style YAML only, every relative path mentioned in SKILL.md exists,
body length targets.

Usage: python tools/validate_skill.py [skills/notary]
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_frontmatter(text):
    """Parse the simple block-style YAML subset used by SKILL.md files."""
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with YAML frontmatter (---)")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter not properly closed with ---")
    block, body = parts[1], parts[2]
    data, current = {}, None
    for number, raw in enumerate(block.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if re.search(r":\s*[\[{]", raw) or raw.strip().startswith(("[", "{", "&", "*", "!")):
            raise ValueError("line %d: flow style, anchors and tags are not allowed" % number)
        indent = len(raw) - len(raw.lstrip(" "))
        key, sep, value = raw.strip().partition(":")
        if not sep:
            raise ValueError("line %d: expected key: value" % number)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if indent == 0:
            if key in data:
                raise ValueError("duplicate key %r" % key)
            data[key] = value if value else {}
            current = key if not value else None
        elif current is not None:
            data[current][key] = value
        else:
            raise ValueError("line %d: unexpected indentation" % number)
    return data, body


def validate(skill_dir):
    errors, warnings = [], []
    path = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(path):
        return ["Missing required file: SKILL.md"], warnings
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    try:
        data, body = parse_frontmatter(text)
    except ValueError as exc:
        return [str(exc)], warnings
    extra = set(data) - ALLOWED
    if extra:
        errors.append("Unexpected fields in frontmatter: %s" % ", ".join(sorted(extra)))
    if "allowed-tools" in data:
        warnings.append("allowed-tools is experimental and honored only by some agents")
    for key in ("name", "description"):
        if not isinstance(data.get(key), str) or not data.get(key).strip():
            errors.append("Field '%s' must be a non-empty string" % key)
    name = unicodedata.normalize("NFKC", data.get("name", "") if isinstance(data.get("name"), str) else "")
    if name:
        if len(name) > 64:
            errors.append("Skill name exceeds 64 characters")
        if not NAME_RE.match(name):
            errors.append("Skill name %r must be lowercase ASCII letters, digits and single hyphens" % name)
        if os.path.basename(os.path.abspath(skill_dir)) != name:
            errors.append("Directory name must match skill name %r" % name)
    desc = data.get("description", "")
    if isinstance(desc, str) and len(desc) > 1024:
        errors.append("Description exceeds 1024 character limit (%d chars)" % len(desc))
    comp = data.get("compatibility")
    if comp is not None and (not isinstance(comp, str) or len(comp) > 500):
        errors.append("Field 'compatibility' must be a string of at most 500 characters")
    meta = data.get("metadata")
    if meta is not None and not (isinstance(meta, dict) and all(isinstance(v, str) for v in meta.values())):
        errors.append("metadata must be a map of strings")
    lines = body.strip().splitlines()
    if len(lines) > 500:
        errors.append("SKILL.md body has %d lines (limit 500)" % len(lines))
    elif len(lines) > 200:
        warnings.append("SKILL.md body has %d lines (target 200)" % len(lines))
    words = len(body.split())
    if words > 1800:
        warnings.append("SKILL.md body has about %d words (target about 1500)" % words)
    for ref in sorted(set(re.findall(r"(?<![\w/<.-])((?:scripts|references|assets)/[\w./-]+\w)", body))):
        if not os.path.exists(os.path.join(skill_dir, *ref.split("/"))):
            errors.append("Referenced path does not exist: %s" % ref)
    for word in ("${CLAUDE_SKILL_DIR}", "Bash tool", "PowerShell tool"):
        if word in body:
            warnings.append("platform-specific wording in body: %s" % word)
    return errors, warnings


def main(argv):
    targets = argv or [os.path.join(ROOT, "skills", "notary")]
    status = 0
    for target in targets:
        errors, warnings = validate(target)
        for warning in warnings:
            print("warning: %s: %s" % (target, warning))
        for error in errors:
            print("error: %s: %s" % (target, error))
        print("%s: %s" % (target, "valid" if not errors else "INVALID"))
        status = status or (1 if errors else 0)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
