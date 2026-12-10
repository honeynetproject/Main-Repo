"""STIX 2.1 bundle for one closed honeypot session (D-180, D-368), standard library only.

Deterministic: every SDO identifier is a UUIDv5 of the session id, cyber-observable identifiers follow the STIX 2.1 rule
(UUIDv5 over the contributing properties), and every timestamp comes from the database rows, so the same content gives
byte-identical JSON. The bundle carries observed data only (D-368): the source address is an ``ipv4-addr`` inside
``observed-data`` and ``network-traffic``; there is no ``indicator`` (nothing claims the address is malicious), no ATT&CK
object and nothing taken from decoys, lures or simulated downloads. Project facts (classifier labels, agent decisions,
containment, provenance) are ``x_cdp_*`` properties of one ``note``; ``Harmless`` is never presented as "benign".
A missing value is omitted, never replaced by a guess. ``validate_bundle`` is the project check of the properties this
generator uses; the official validator runs in the tests once the owner approves its download.
"""
from __future__ import annotations

import ipaddress
import json
import re
import uuid
from typing import Mapping

NAMESPACE = uuid.UUID("3a3e9c8e-2f1d-5c2a-9a51-6d0c2f4b7e10")
SCO_NAMESPACE = uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7")      # fixed by STIX 2.1 section 2.9
SPEC = "2.1"
ID_RE = re.compile(r"^[a-z][a-z0-9-]+--[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
SDO = ("identity", "observed-data", "note")
SCO = ("ipv4-addr", "network-traffic")
CONTRIBUTING = {"ipv4-addr": ("value",),
                "network-traffic": ("start", "end", "src_ref", "dst_ref", "src_port", "dst_port", "protocols", "extensions")}
REQUIRED = {"identity": ("name", "identity_class"), "note": ("content", "object_refs"),
            "observed-data": ("first_observed", "last_observed", "number_observed", "object_refs"),
            "ipv4-addr": ("value",), "network-traffic": ("protocols",)}


def sid(kind: str, *parts: str) -> str:
    return f"{kind}--{uuid.uuid5(NAMESPACE, '|'.join((kind,) + parts))}"


def sco_id(kind: str, obj: Mapping) -> str:
    """STIX 2.1 deterministic SCO id: UUIDv5 of the canonical JSON of the contributing properties that are present."""
    props = {k: obj[k] for k in CONTRIBUTING[kind] if k in obj}
    return f"{kind}--{uuid.uuid5(SCO_NAMESPACE, json.dumps(props, sort_keys=True, separators=(',', ':'), ensure_ascii=False))}"


def _ts(value):
    """A STIX timestamp from a stored one (UTC, millisecond precision), or None when it is missing or malformed."""
    if not isinstance(value, str) or not value:
        return None
    value = value.replace("+00:00", "Z")
    if value.endswith("Z") and "." in value:
        head, frac = value[:-1].split(".", 1)
        value = f"{head}.{(frac + '000')[:3]}Z"
    return value if TS_RE.match(value) else None


def _present(v):
    """Drop what the platform did not record: STIX forbids null and empty values (the official validator rejects them,
    OT-27), and a missing value is omitted, never guessed."""
    blank = lambda x: x is None or (isinstance(x, (str, list, dict)) and not x)      # noqa: E731 - 0 and False are values
    if isinstance(v, dict):
        return {k: x for k, x in ((k, _present(x)) for k, x in v.items()) if not blank(x)}
    if isinstance(v, list):
        return [x for x in (_present(i) for i in v) if not blank(x)]
    return v


def _blank_paths(v, path="") -> list:
    if v is None or (isinstance(v, (str, list, dict)) and not v):
        return [path or "."]
    if isinstance(v, dict):
        return [p for k, x in v.items() for p in _blank_paths(x, f"{path}.{k}")]
    if isinstance(v, list):
        return [p for i, x in enumerate(v) for p in _blank_paths(x, f"{path}[{i}]")]
    return []


def build_bundle(content: Mapping) -> dict:
    s = content["session"]
    session_id = s["session_id"]
    made = _ts(content.get("generated_at")) or "1970-01-01T00:00:00.000Z"   # only a missing generation time falls back
    first, last = _ts(s.get("started_at")), _ts(s.get("ended_at") or s.get("last_activity_at"))
    ident = {"type": "identity", "spec_version": SPEC, "id": sid("identity", "cdp-platform"),
             "created": "2026-11-19T00:00:00.000Z", "modified": "2026-11-19T00:00:00.000Z",
             "name": "Autonomous Cyber Deception Platform (isolated research lab)", "identity_class": "system"}
    objects = [ident]
    ip = s.get("source_ip")
    try:
        ip_ok = ip is not None and ipaddress.ip_address(ip).version == 4
    except ValueError:
        ip_ok = False
    if ip_ok and first and last:
        addr = {"type": "ipv4-addr", "spec_version": SPEC, "value": ip}
        addr["id"] = sco_id("ipv4-addr", addr)
        traffic = {"type": "network-traffic", "spec_version": SPEC, "src_ref": addr["id"], "start": first, "end": last,
                   "is_active": False,
                   "protocols": ["ipv4", "tcp"] + (["ssh"] if str(s.get("protocol")).lower() == "ssh" else [])}
        if isinstance(s.get("dst_port"), int):
            traffic["dst_port"] = s["dst_port"]
        traffic["id"] = sco_id("network-traffic", traffic)
        objects += [addr, traffic, {
            "type": "observed-data", "spec_version": SPEC, "id": sid("observed-data", session_id),
            "created_by_ref": ident["id"], "created": made, "modified": made, "first_observed": first,
            "last_observed": last, "number_observed": 1, "object_refs": [addr["id"], traffic["id"]],
            "x_cdp_session_id": session_id, "x_cdp_command_count": s.get("command_count") or 0}]
    decisions = [{k: d.get(k) for k in ("decision_id", "kind", "mode", "state_id", "selected_action", "target_profile",
                                        "submitted", "result_status", "result_code", "applied_at", "effect_event_at")}
                 for d in content.get("decisions", [])]
    custom = _present({
        "x_cdp_report_version": content["report_version"], "x_cdp_data_label": content.get("data_label", "LAB"),
        "x_cdp_intent_labels": list(content.get("labels") or []), "x_cdp_classification": content.get("classification"),
        "x_cdp_decisions": decisions, "x_cdp_deception_event_counts": (content.get("deception") or {}).get("counts", {}),
        "x_cdp_containment": content.get("containment"), "x_cdp_containment_state": content.get("containment_state"),
        "x_cdp_provenance": content.get("provenance"), "x_cdp_content_sha256": content["content_sha256"]})
    objects.append({
        "type": "note", "spec_version": SPEC, "id": sid("note", session_id), "created_by_ref": ident["id"],
        "created": made, "modified": made, "abstract": f"CDP session report {session_id}",
        "content": content["summary_text"], "object_refs": [o["id"] for o in objects[1:]] or [ident["id"]], **custom})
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
            if t != "identity" and str(o.get("modified", "")) < str(o.get("created", "")):
                problems.append(f"{oid}: modified before created")
        elif t in SCO:
            if oid != sco_id(t, o):
                problems.append(f"{oid}: SCO id is not the UUIDv5 of its contributing properties")
        else:
            problems.append(f"{oid}: unexpected type {t}")        # in particular no indicator (D-368)
        for k in REQUIRED.get(t, ()):
            if k not in o:
                problems.append(f"{oid}: missing {k}")
        if t == "observed-data":
            for k in ("first_observed", "last_observed"):
                if not TS_RE.match(str(o.get(k, ""))):
                    problems.append(f"{oid}: {k}")
            if str(o.get("last_observed", "")) < str(o.get("first_observed", "")) or o.get("number_observed", 0) < 1:
                problems.append(f"{oid}: observed range")
        if t == "ipv4-addr":
            try:
                ipaddress.IPv4Address(o.get("value"))
            except ValueError:
                problems.append(f"{oid}: ipv4 value")
        problems += [f"{oid}: property name {k}" for k in o if not re.fullmatch(r"[a-z0-9_]{2,250}", k)]
        problems += [f"{oid}: null or empty value at {p}" for p in _blank_paths(o)]
        for ref_key in ("created_by_ref", "src_ref", "dst_ref"):
            if ref_key in o and o[ref_key] not in ids:
                problems.append(f"{oid}: dangling {ref_key}")
        for r in o.get("object_refs", []):
            if r not in ids:
                problems.append(f"{oid}: dangling object_ref")
    return problems
