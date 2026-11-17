"""Phase 13 evidence: the Cowrie mechanism audit, controller lifecycle examples, production configuration.

    python scripts/phase13/run_phase13.py audit        # Cowrie 3.1.5 runtime-mechanism audit + deployment facts
    python scripts/phase13/run_phase13.py lifecycle    # every action x outcome through the controller (fake adapter)
    python scripts/phase13/run_phase13.py production   # the default RLController() (no adapter argument: UnverifiedCowrieAdapter)
    python scripts/phase13/run_phase13.py all

Aggregates go to docs/phases/evidence/phase13_*.json. Nothing here touches Cowrie, the container
runtime, the network, the live database or the model files; the "fake" adapter is an in-memory
double, so the lifecycle evidence shows the controller's mechanics only, never a Cowrie behaviour
change. Run from the repository root; either venv works. Cowrie behaviour in the deployment is evidenced
only by the owner-run lab tests (scripts/phase13/cowrie_lab_test.py -> phase13_cowrie_lab.json).
"""
from __future__ import annotations

import argparse
import configparser
import json
import os
import platform
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import controller as C  # noqa: E402
from ai_core.rl.actions import PROFILES, REGISTRY  # noqa: E402
from ai_core.rl.controller_port import ActionRequest  # noqa: E402
from controller.adapter import AdapterOutcome  # noqa: E402

EVIDENCE = ROOT / "docs" / "phases" / "evidence"
NOTE = ("Offline evidence of the Phase 13 controller mechanics with an in-memory adapter double; "
        "not evidence that any profile changes Cowrie behaviour (that is shown only by the owner-run lab tests, "
        "docs/phases/evidence/phase13_cowrie_lab.json).")
NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)
SID = "307491d7cd54"

# Verified by reading the Cowrie source at tag v3.1.5 (github.com/cowrie/cowrie) on 2026-11-16 and the
# repository's deployment files. The container image digest in compose.yaml could not be re-inspected in
# this session (the container runtime needs an interactive sudo), so the tag-to-digest link rests on the
# compose.yaml comment recorded in Phase 5. The "deployment" block records the deployment as audited on
# 2026-11-16; the current repository state is read from the files in cmd_audit ("repository_checks").
# CW-9 was added on 2026-11-17 from the same v3.1.5 source and Twisted 26.10.0 (D-135).
HONEYPOT_CFG_KEYS = ("auth_class", "idle_timeout", "interactive_timeout", "authentication_timeout")
COWRIE_AUDIT = {
    "cowrie_source": "https://github.com/cowrie/cowrie/tree/v3.1.5",
    "audited_on": "2026-11-16",
    "deployment": {
        "image": ("cowrie/cowrie:3.1.5 pinned by digest (compose.yaml) when audited on 2026-11-16; since D-129 "
                  "compose.yaml builds the project image autonomous-deception/cowrie:3.1.5-cdp1 FROM that digest "
                  "(see repository_checks)"),
        "volumes": {"./data/cowrie/var": "/cowrie/cowrie-git/var (rw)", "./data/cowrie/etc": "/cowrie/cowrie-git/etc (ro)"},
        "operator_config": ("data/cowrie/etc/cowrie.cfg set only [honeypot] auth_class = UserDB when audited on "
                            "2026-11-16; on 2026-11-17 the owner added idle_timeout = 180 and interactive_timeout = 1200 "
                            "(D-135). The current values are in repository_checks.operator_cfg_honeypot"),
        "txtcmds_path": "txtcmds (bundled default, relative to /cowrie/cowrie-git; not a mounted volume)",
        "contents_path": "unset (all file contents come from the bundled fs.pickle)",
        "image_user": "999:999 (distroless runtime; no shell)",
        "exposed_ports": "2222 (SSH) and 2223 (Telnet, disabled by default); no administrative API",
    },
    "findings": [
        {"id": "CW-1", "file": "src/cowrie/core/config.py", "fact": "CowrieConfig is built once at import (readConfigFile(get_config_path())); environment overrides are read from the process environment; there is no reload, signal or API",
         "consequence": "a cowrie.cfg change takes effect only after a restart"},
        {"id": "CW-2", "file": "src/cowrie/shell/protocol.py getCommand", "fact": "implemented commands win; otherwise, if the path exists in the pickle filesystem, an operator file under txtcmds_path is read at each lookup, then the bundled txtcmds",
         "consequence": "operator txtcmds files take effect at the next command without a restart, but globally for every session, and only for commands Cowrie does not implement in Python"},
        {"id": "CW-3", "file": "src/cowrie/shell/server.py CowrieServer.__init__", "fact": "hostname and arch are read from CowrieConfig when a server is created",
         "consequence": "the persona hostname is static per process; no per-session persona"},
        {"id": "CW-4", "file": "src/cowrie/shell/fs.py HoneyPotFilesystem.__init__", "fact": "the pickle is loaded per session; contents_path (unset here) is read from CowrieConfig and walked at session start",
         "consequence": "decoy file contents need contents_path set (config change + restart) and the paths must already exist in the pickle"},
        {"id": "CW-5", "file": "src/cowrie/ssh/factory.py startFactory", "fact": "the SSH version banner is read from CowrieConfig when the factory starts",
         "consequence": "the banner is static per process"},
        {"id": "CW-6", "file": "src/cowrie/shell/*.py", "fact": "no response-delay option exists (callLater is used only by self-pacing commands such as ping or sleep)",
         "consequence": "Profile C has no mechanism without a Cowrie code change"},
        {"id": "CW-7", "file": "docker/Dockerfile", "fact": "runtime image is distroless python3, user 999:999, volumes var and etc only, no control endpoint",
         "consequence": "nothing outside the container can address one session; a per-session adapter needs a custom extension in the image (phase0_contracts/contracts/openapi.yaml marks /internal/v1/sessions/{id}/actions as not supplied by stock Cowrie)"},
        {"id": "CW-8", "file": "src/cowrie/core/auth.py UserDB", "fact": "etc/userdb.txt is read per authentication attempt",
         "consequence": "credential behaviour could change at runtime, but credentials are out of scope for every profile (specification section 3.3)"},
        {"id": "CW-9", "file": "src/cowrie/ssh/transport.py setService; src/cowrie/shell/protocol.py; twisted/protocols/policies.py TimeoutMixin",
         "fact": "the SSH transport arms interactive_timeout (code fallback 300 s; not in cowrie.cfg.dist) when the ssh-connection service starts after authentication, and neither Cowrie's SSH transport nor TimeoutMixin resets it; the shell's idle_timeout (bundled default 180 s) is reset by every received character",
         "consequence": "interactive_timeout is a hard limit on SSH connection age regardless of activity; with D-135 (1200 s) every SSH session ends at most 20 minutes after authentication (added 2026-11-17)"},
    ],
    "conclusion": ("(First-pass conclusion, 2026-11-16; superseded by D-129 and D-130 on 2026-11-17, when a project image "
                   "with a verified per-session extension bound SAFE_BASELINE, PROFILE_A and PROFILE_G; see "
                   "docs/COWRIE_EXTENSION.md and phase13_cowrie_lab.json.) "
                   "The pinned deployment offers no supported runtime mechanism that changes one session's deception "
                   "behaviour, and the repository defines no concrete Cowrie settings for SAFE_BASELINE or profiles A-G. "
                   "Phase 13 therefore ships the controller with an adapter that verifies no profile; profile actions are "
                   "rejected as unsupported, never reported applied."),
}


class ExampleAdapter:
    """In-memory double (same shape as tests/controller_fakes.FakeCowrieAdapter)."""
    name, version, cowrie_version, mechanism = "cowrie-example-double", "evidence", None, "in-memory"

    def __init__(self):
        self.next = None
        self.calls = []

    def supported_profiles(self):
        return frozenset(PROFILES)

    def apply_profile(self, session_id, profile, *, previous, deadline_s, decision_id=None):
        self.calls.append([session_id, profile, previous])
        b, self.next = self.next, None
        if isinstance(b, BaseException):
            raise b
        return b if b is not None else AdapterOutcome(True, "profile_applied", observed_profile=profile)


def write(name: str, data: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / name
    path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")
    return path


def env_info() -> dict:
    return {"python": platform.python_version(), "executable": os.path.relpath(sys.executable, ROOT)}


def request(action_id, session_id=SID, at=NOW, decision_id=None, key=None):
    did = decision_id or str(uuid.uuid4())
    return ActionRequest(decision_id=did, idempotency_key=key or ("cdp-dec-" + did), session_id=session_id, state_id=5,
                         action_id=action_id, requested_at=at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), reason_codes=("evidence",))


def cmd_audit(_args) -> dict:
    compose = (ROOT / "compose.yaml").read_text()
    cfg = (ROOT / "data/cowrie/etc/cowrie.cfg").read_text() if (ROOT / "data/cowrie/etc/cowrie.cfg").exists() else ""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(cfg)
    honeypot = {k: parser.get("honeypot", k) for k in HONEYPOT_CFG_KEYS if parser.has_option("honeypot", k)}
    image = re.search(r"^\s*image:\s*(\S*cowrie\S*)", compose, re.M)
    dockerfile = ROOT / "cowrie" / "Dockerfile"
    base = re.search(r"^FROM\s+(\S+)", dockerfile.read_text(), re.M) if dockerfile.exists() else None
    data = dict(COWRIE_AUDIT)
    data["repository_checks"] = {
        "compose_image": image.group(1) if image else None,
        "project_image_base": base.group(1) if base else None,
        "compose_mounts_etc_read_only": "/cowrie/cowrie-git/etc:ro" in compose,
        "compose_mounts_txtcmds_or_honeyfs": any(k in compose for k in ("txtcmds", "honeyfs", "contents")),
        "operator_cfg_sections": re.findall(r"^\[(\w+)\]", cfg, re.M),
        "operator_cfg_sets_txtcmds_or_contents_path": any(k in cfg for k in ("txtcmds_path", "contents_path")),
        "operator_cfg_honeypot": honeypot,
    }
    return {"generated_at": NOW.isoformat(), "environment": env_info(), "note": NOTE, "cowrie_audit": data}


def cmd_lifecycle(_args) -> dict:
    adapter = ExampleAdapter()
    status = C.StaticSessionStatus({SID: "active", "closed-session": "closed"})
    clock = [NOW]
    ctrl = C.RLController(adapter, session_status=status, clock=lambda: clock[0])
    examples = []
    counter = [0]

    def submit(action_id, label, **kw):
        counter[0] += 1
        kw.setdefault("decision_id", str(uuid.UUID(int=counter[0], version=4)))
        r = ctrl.submit(request(action_id, **kw))
        examples.append({"example": label, "result": r.to_dict(), "profile_state": ctrl.profile_state(r.session_id or SID).to_dict()})
        return r

    for a in range(9):
        submit(a, f"action {a} applied on an active session")
    submit(0, "No-op keeps PROFILE_G")
    submit(8, "re-selecting the active profile is idempotent")
    submit(1, "Return-to-safe-profile selects SAFE_BASELINE")
    dup = request(3, decision_id=str(uuid.UUID(int=99, version=4)))
    first, second = ctrl.submit(dup), ctrl.submit(dup)
    examples.append({"example": "duplicate idempotency key returns the stored result", "result": second.to_dict(),
                     "same_object": first is second, "adapter_calls_for_decision": sum(1 for c in adapter.calls if c[1] == "PROFILE_B")})
    submit(3, "same decision_id with another key", key="another-key-0001", decision_id=str(uuid.UUID(int=99, version=4)))
    submit(4, "request older than the maximum age", at=NOW - timedelta(seconds=120))
    submit(4, "request dated in the future", at=NOW + timedelta(seconds=30))
    submit(5, "closed session", session_id="closed-session")
    submit(5, "unknown session", session_id="never-seen")
    adapter.next = AdapterOutcome(False, "adapter_unavailable", "adapter reports it cannot apply")
    submit(6, "adapter failure keeps the last valid profile")
    adapter.next = RuntimeError("adapter crashed half-way")
    submit(7, "adapter exception: failed, restore of the last valid profile")
    adapter.next = AdapterOutcome(False, "adapter_error", "half applied", state_uncertain=True)
    adapter_calls_before = len(adapter.calls)
    r = submit(2, "partial failure with successful restore")
    examples[-1]["restore_call"] = adapter.calls[adapter_calls_before:][-1]
    malformed = ctrl.submit(dict(request(3, decision_id=str(uuid.UUID(int=777, version=4))).to_dict(),
                                 parameters={"command": "uname -a"}))
    examples.append({"example": "parameters carrying a command string", "result": malformed.to_dict()})
    counts = {}
    for r in ctrl.results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {"generated_at": NOW.isoformat(), "environment": env_info(), "note": NOTE,
            "controller": ctrl.describe(), "status_counts": counts,
            "result_codes": sorted({r.result_code for r in ctrl.results}),
            "audit_record_kinds": sorted({rec["record"] for rec in ctrl.audit.records}),
            "adapter_calls": adapter.calls, "examples": examples}


def cmd_production(_args) -> dict:
    ctrl = C.RLController(session_status=C.StaticSessionStatus({SID: "active"}), clock=lambda: NOW)
    rows = []
    for a in range(9):
        r = ctrl.submit(request(a, decision_id=str(uuid.UUID(int=500 + a, version=4))))
        rows.append({"action_id": a, "action_code": REGISTRY.get(a).code, "status": r.status,
                     "result_code": r.result_code, "adapter_invoked": r.adapter_invoked,
                     "profile_applied": r.profile_applied, "active_profile": r.active_profile})
    return {"generated_at": NOW.isoformat(), "environment": env_info(), "note": NOTE, "controller": ctrl.describe(),
            "results": rows, "profile_state": ctrl.profile_state(SID).to_dict(),
            "summary": ("Default RLController() with no adapter argument (UnverifiedCowrieAdapter): No-op applied; every "
                        "profile action rejected as profile_unsupported; nothing reported applied. CowrieHttpAdapter is "
                        "chosen explicitly by the caller")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["audit", "lifecycle", "production", "all"])
    args = ap.parse_args(argv)
    runs = {"audit": ("phase13_cowrie_audit.json", cmd_audit), "lifecycle": ("phase13_controller_lifecycle.json", cmd_lifecycle),
            "production": ("phase13_controller_production.json", cmd_production)}
    for name in (runs if args.command == "all" else [args.command]):
        file_name, fn = runs[name]
        write(file_name, fn(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
