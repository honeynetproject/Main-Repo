"""STIX 2.1 bundle for one closed honeypot session (D-180), standard library only.

Deterministic: every identifier is a UUIDv5 of the session id and every timestamp comes from the session record,
so regenerating a report yields byte-identical JSON. ``validate_bundle`` checks the STIX 2.1 properties this
generator relies on (common properties, identifier form, timestamps, indicator pattern, references resolve).
The intent labels are the classifier's project labels (D-010/D-011, not ATT&CK objects) in ``x_cdp_*`` custom
properties; ``Harmless`` is never presented as "benign" (it co-occurs with attack labels).
"""
from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Mapping

NAMESPACE = uuid.UUID("3a3e9c8e-2f1d-5c2a-9a51-6d0c2f4b7e10")
SPEC = "2.1"
ID_RE = re.compile(r"^[a-z][a-z0-9-]+--[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
SDO = ("identity", "indicator", "observed-data", "note")
SCO = ("ipv4-addr", "network-traffic")


def sid(kind: str, *parts: str) -> str:
    return f"{kind}--{uuid.uuid5(NAMESPACE, '|'.join((kind,) + parts))}"


def _ts(value) -> str:
    if not isinstance(value, str) or not value:
        return "1970-01-01T00:00:00.000Z"
    value = value.replace("+00:00", "Z")
    if value.endswith("Z") and "." in value:
        head, frac = value[:-1].split(".", 1)
        return f"{head}.{(frac + '000')[:3]}Z"
    return value


def build_bundle(content: Mapping) -> dict:
    s = content["session"]
    session_id = s["session_id"]
    first, last = _ts(s.get("started_at")), _ts(s.get("ended_at") or s.get("last_activity_at"))
    ident = {"type": "identity", "spec_version": SPEC, "id": sid("identity", "cdp-platform"),
             "created": "2026-11-19T00:00:00.000Z", "modified": "2026-11-19T00:00:00.000Z",
             "name": "Autonomous Cyber Deception Platform (isolated research lab)", "identity_class": "system"}
    objects = [ident]
    refs = []
    ip = s.get("source_ip")
    ip_ok = False
    try:
        ip_ok = ip is not None and ipaddress.ip_address(ip).version == 4
    except ValueError:
        ip_ok = False
    if ip_ok:
        addr = {"type": "ipv4-addr", "spec_version": SPEC, "id": sid("ipv4-addr", ip), "value": ip}
        traffic = {"type": "network-traffic", "spec_version": SPEC, "id": sid("network-traffic", session_id),
                   "src_ref": addr["id"], "dst_port": 2222, "protocols": ["ipv4", "tcp", "ssh"],
                   "start": first, "end": last, "is_active": False}
        objects += [addr, traffic]
        refs = [addr["id"], traffic["id"]]
    labels = list(content.get("labels") or [])
    if refs:
        objects.append({"type": "observed-data", "spec_version": SPEC, "id": sid("observed-data", session_id),
                        "created_by_ref": ident["id"], "created": last, "modified": last, "first_observed": first,
                        "last_observed": last, "number_observed": 1, "object_refs": refs,
                        "x_cdp_session_id": session_id, "x_cdp_command_count": s.get("command_count") or 0})
        objects.append({"type": "indicator", "spec_version": SPEC, "id": sid("indicator", session_id),
                        "created_by_ref": ident["id"], "created": last, "modified": last,
                        "name": f"Honeypot SSH session source {ip}", "indicator_types": ["anomalous-activity"],
                        "pattern": f"[ipv4-addr:value = '{ip}']", "pattern_type": "stix", "valid_from": first,
                        "labels": ["honeypot", "isolated-lab"], "x_cdp_intent_labels": labels})
    objects.append({"type": "note", "spec_version": SPEC, "id": sid("note", session_id), "created_by_ref": ident["id"],
                    "created": last, "modified": last, "abstract": f"CDP session report {session_id}",
                    "content": content["summary_text"], "object_refs": [o["id"] for o in objects[1:]] or [ident["id"]],
                    "x_cdp_intent_labels": labels, "x_cdp_classification": content.get("classification"),
                    "x_cdp_decisions": content.get("decisions", []), "x_cdp_containment": content.get("containment"),
                    "x_cdp_content_sha256": content["content_sha256"]})
    return {"type": "bundle", "id": sid("bundle", session_id, content["content_sha256"]), "objects": objects}


def validate_bundle(bundle: Mapping) -> list:
    """Problems found (empty list = valid for the properties this generator uses)."""
    problems = []
    if bundle.get("type") != "bundle" or not ID_RE.match(str(bundle.get("id", ""))):
        problems.append("bundle type/id")
    ids = {o.get("id") for o in bundle.get("objects", [])}
    for o in bundle.get("objects", []):
        t, oid = o.get("type"), str(o.get("id", ""))
        if not ID_RE.match(oid) or not oid.startswith(f"{t}--"):
            problems.append(f"{oid}: id")
        if o.get("spec_version") != SPEC:
            problems.append(f"{oid}: spec_version")
        if t in SDO:
            for k in ("created", "modified"):
                if not TS_RE.match(str(o.get(k, ""))):
                    problems.append(f"{oid}: {k}")
        elif t not in SCO:
            problems.append(f"{oid}: unexpected type {t}")
        if t == "indicator" and not (o.get("pattern_type") == "stix" and str(o.get("pattern", "")).startswith("[")
                                     and TS_RE.match(str(o.get("valid_from", "")))):
            problems.append(f"{oid}: indicator pattern/valid_from")
        for ref_key in ("created_by_ref", "src_ref"):
            if ref_key in o and o[ref_key] not in ids:
                problems.append(f"{oid}: dangling {ref_key}")
        for r in o.get("object_refs", []):
            if r not in ids:
                problems.append(f"{oid}: dangling object_ref")
    return problems
