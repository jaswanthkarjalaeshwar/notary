"""Evidence and finding records with deterministic ids."""

from __future__ import annotations

from .common import stable_id
from .sanitize import sanitize

EVIDENCE_KINDS = (
    "runtime_observation", "independent_test_execution", "reproduced_failure", "static_implementation",
    "existing_test_artifact", "documentation", "agent_assertion", "user_assertion",
)
EVIDENCE_RANK = {kind: len(EVIDENCE_KINDS) - i for i, kind in enumerate(EVIDENCE_KINDS)}


class EvidenceStore:
    def __init__(self):
        self.items = {}

    def add(self, kind, summary, path=None, lines=None, excerpt=None, provenance="observed", method="static_analysis",
            event=None, sha256=None, details=None, url=None):
        if kind not in EVIDENCE_KINDS:
            raise ValueError("unknown evidence kind %r" % kind)
        key_lines = tuple(lines) if lines else None
        eid = stable_id("E", kind, path, key_lines, event, summary)
        if eid in self.items:
            return eid
        source = {}
        if path is not None:
            source["path"] = path
        if url is not None:
            source["url"] = url
        if event is not None:
            source["event"] = event
        item = {
            "id": eid,
            "kind": kind,
            "source": source,
            "lines": list(lines) if lines else None,
            "excerpt": sanitize(excerpt) if excerpt is not None else None,
            "sha256": sha256,
            "provenance": provenance,
            "method": method,
            "summary": sanitize(summary, 300)["text"],
        }
        if details:
            item["details"] = details
        self.items[eid] = item
        return eid

    def get(self, eid):
        return self.items.get(eid)

    def as_list(self):
        return [self.items[k] for k in sorted(self.items)]


class FindingStore:
    def __init__(self):
        self.items = {}

    def add(self, category, kind, title, severity, evidence, confidence, confidence_basis, method="static_analysis",
            basis="derived", details=None, key=None):
        fid = stable_id("F", category, kind, key if key is not None else title)
        if fid in self.items:
            existing = self.items[fid]
            for e in evidence or []:
                if e not in existing["evidence"]:
                    existing["evidence"].append(e)
            return fid
        self.items[fid] = {
            "id": fid,
            "category": category,
            "kind": kind,
            "title": sanitize(title, 200)["text"],
            "severity": severity,
            "basis": basis,
            "method": method,
            "confidence": {"level": confidence, "basis": confidence_basis},
            "evidence": list(evidence or []),
            "details": details or {},
        }
        return fid

    def as_list(self):
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
        return sorted(self.items.values(), key=lambda f: (order.get(f["severity"], 9), f["category"], f["kind"], f["id"]))


def line_excerpt(text, start, end=None, max_lines=3):
    if not text:
        return None
    lines = text.splitlines()
    if not lines or start is None or start < 1:
        return None
    end = start + max_lines - 1 if end is None else min(end, start + max_lines - 1)
    return "\n".join(lines[start - 1:end])
