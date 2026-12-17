"""A small JSON Schema (2020-12 subset) validator, standard library only.

Supported keywords: type, enum, const, required, properties,
additionalProperties, items, minItems, maxItems, minLength, maxLength,
pattern, minimum, maximum, anyOf, oneOf, $ref (local "#/$defs/..." only).
"""

from __future__ import annotations

import json
import os
import re

SCHEMA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "assets", "schemas")
_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
}


def load(name: str):
    with open(os.path.join(SCHEMA_DIR, name), encoding="utf-8") as handle:
        return json.load(handle)


def _type_ok(value, expected):
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    py = _TYPES.get(expected)
    if py is None:
        return True
    if expected in ("object", "array", "string", "null"):
        return isinstance(value, py)
    return isinstance(value, py)


def validate(instance, schema, root=None, path="$", errors=None, depth=0):
    if errors is None:
        errors = []
    root = root if root is not None else schema
    if depth > 64 or len(errors) > 200:
        return errors
    if isinstance(schema, bool):
        if not schema:
            errors.append("%s: not allowed" % path)
        return errors
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            errors.append("%s: unsupported $ref %s" % (path, ref))
            return errors
        target = root
        for part in ref[2:].split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        return validate(instance, target, root, path, errors, depth + 1)
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(instance, t) for t in types):
            errors.append("%s: expected %s, got %s" % (path, "|".join(types), type(instance).__name__))
            return errors
    if "enum" in schema and instance not in schema["enum"]:
        errors.append("%s: %r not in enum" % (path, instance))
    if "const" in schema and instance != schema["const"]:
        errors.append("%s: expected constant %r" % (path, schema["const"]))
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append("%s: longer than %d" % (path, schema["maxLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append("%s: does not match %s" % (path, schema["pattern"]))
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append("%s: below minimum %s" % (path, schema["minimum"]))
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append("%s: above maximum %s" % (path, schema["maximum"]))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append("%s: missing required key %r" % (path, key))
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                validate(value, props[key], root, "%s.%s" % (path, key), errors, depth + 1)
            else:
                extra = schema.get("additionalProperties", True)
                if extra is False:
                    errors.append("%s: unexpected key %r" % (path, key))
                elif isinstance(extra, dict):
                    validate(value, extra, root, "%s.%s" % (path, key), errors, depth + 1)
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append("%s: more than %d items" % (path, schema["maxItems"]))
        if "items" in schema:
            for i, item in enumerate(instance):
                validate(item, schema["items"], root, "%s[%d]" % (path, i), errors, depth + 1)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            matches = 0
            for option in schema[key]:
                if not validate(instance, option, root, path, [], depth + 1):
                    matches += 1
            if matches == 0 or (key == "oneOf" and matches > 1):
                errors.append("%s: does not satisfy %s" % (path, key))
    return errors
