"""Build a deterministic zip of skills/notary (sorted entries, fixed timestamps).

Usage: python tools/package_skill.py [--out dist/notary-skill.zip]
Two builds of the same tree produce the same sha256.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "notary")
FIXED = (2026, 1, 1, 0, 0, 0)


def build(out):
    entries = []
    for dirpath, dirnames, files in os.walk(SKILL):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = os.path.join(dirpath, name)
            entries.append((os.path.join("notary", os.path.relpath(path, SKILL)).replace("\\", "/"), path))
    entries.sort()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for arcname, path in entries:
            info = zipfile.ZipInfo(arcname, date_time=FIXED)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as handle:
                data = handle.read().replace(b"\r\n", b"\n") if not path.endswith(".zip") else handle.read()
            archive.writestr(info, data)
    with open(out, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest(), len(entries)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=os.path.join(ROOT, "dist", "notary-skill.zip"))
    args = parser.parse_args(argv)
    digest, count = build(args.out)
    print("%s  %s (%d files)" % (digest, os.path.relpath(args.out, ROOT).replace("\\", "/"), count))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
