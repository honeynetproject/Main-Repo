"""Phase 13 v2 stage 0: mechanism audit of Cowrie 3.1.5 for extension v3 (D-233). Standard library only.

Run it with the interpreter of a scratch venv that has cowrie==3.1.5 installed (never from the repository's venvs),
from a scratch working directory:

    <venv-cowrie>/bin/python -I scripts/phase13v2/mechanism_audit.py \
        --site <venv-cowrie>/lib/python3.X/site-packages --wheel <dir>/cowrie-3.1.5-py3-none-any.whl \
        --out docs/phases/evidence/phase13v2_mechanism_audit.json

It verifies the installed package against the wheel's RECORD hashes, computes the source hash of every Cowrie
internal the extension pins (``cdpcontrol_core.PINS``), computes the egress deny set from the live command table,
lists every module that can open a network connection, and records the frozen OI-R3 parameters and the content
hashes. ``--print-pins`` prints only the computed pins (used once to fill ``PINS``); ``--check`` exits 1 when any
pin in ``cdpcontrol_core.PINS`` differs from the source.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as core  # noqa: E402
import cdpdeception_core as dc  # noqa: E402

NETWORK_PATTERN = re.compile(r"treq|connectTCP|connectUDP|listenUDP|socket\.socket|getaddrinfo|reactor\.resolve|"
                             r"client\.Agent|ClientFactory|connectSSL")
NETWORK_EXEMPT_DIRS = ("test", "output", "ssh_proxy", "telnet_proxy", "pool_interface", "llm")

MECHANISMS = {  # module -> the Cowrie 3.1.5 code path it uses (read in the source; pinned by PINS)
    dc.M_NET_DENY: "HoneyPotBaseProtocol.getCommand wrapper; stock resolution then class check against the five "
                   "egress modules; the wrapper returns None, so the shell prints its own 'command not found' and "
                   "dispatches cowrie.command.failed (honeypot.py _run_expanded)",
    dc.M_NET_OFFLINE: "getCommand wrapper returns a project HoneyPotCommand subclass instead of the egress class; "
                      "the class writes the tool's resolver/route failure and exits; no socket, no reactor call",
    dc.M_NET_SIMULATE: "project command class; HoneyPotFilesystem.mkfile (calls _ensure_private_fs: per-session "
                       "copy-on-write tree) then the node's A_CONTENTS set to the placeholder bytes, which "
                       "file_contents serves; nothing is written to the host filesystem",
    dc.M_EXEC_SIMULATE: "getCommand wrapper resolves path executions of files tracked as simulated; Command_sh "
                        "subclass checks its script argument or piped stdin against the placeholders",
    dc.M_PKG_SIMULATE: "project command classes for apt/apt-get/yum/dnf/pip/pip3 install; other subcommands are "
                       "handed back to the stock class with HoneyPotCommand.exec_command (or Cowrie's own "
                       "command-not-found text from HoneyPotShell.command_not_found_message)",
    dc.M_DELAY: "per-call subclass of the resolved class whose start() is deferred with HoneyPotCommand.callLater "
                "(cancelled on connectionLost); EOF, typed lines and CTRL-C during the delay are held or handled; "
                "the shell stays busy (cmdstack) so input queues as usual",
    dc.M_DECOY: "HoneyPotFilesystem.mkdir/mkfile at apply time (or at the session's next command), node A_CONTENTS "
                "= decoy bytes so copies keep their content, plus generated_files[path] (checked first by "
                "file_contents) returning the bytes and emitting decoy_access",
    dc.M_BREADCRUMB: "new files as M-DECOY; /etc/hosts lines through a generated_files reader that serves the live "
                     "file plus the appended lines; Command_ssh/Command_scp subclasses observe their destination",
    dc.M_FRICTION: "project command classes; Command_tee subclass; PipeProtocol._prepare_output_file wrapper that "
                   "returns None after _emit_redirection_error for persistence targets, which _setup_redirections "
                   "treats as a failed redirection (the command does not run; no host write)",
    dc.M_TEMPLATES: "project command class returning allowlisted templates keyed by command and normalised "
                    "arguments; unknown patterns are handed back to the stock class",
}


def record_check(wheel: Path, site: Path) -> dict:
    z = zipfile.ZipFile(wheel)
    rec = next(n for n in z.namelist() if n.endswith(".dist-info/RECORD"))
    rows = list(csv.reader(io.StringIO(z.read(rec).decode())))
    ok, bad, recorded = 0, [], set()
    for path, h, _ in rows:
        recorded.add(path)
        if not h:
            continue
        algo, want = h.split("=", 1)
        if base64.urlsafe_b64encode(hashlib.new(algo, z.read(path)).digest()).rstrip(b"=").decode() != want:
            bad.append(["wheel", path])
            continue
        p = site / path
        if not p.is_file():
            bad.append(["missing", path])
            continue
        got = base64.urlsafe_b64encode(hashlib.new(algo, p.read_bytes()).digest()).rstrip(b"=").decode()
        ok, bad = (ok + 1, bad) if got == want else (ok, bad + [["installed", path]])
    extra = sorted(str(p.relative_to(site)) for p in (site / "cowrie").rglob("*.py")
                   if "__pycache__" not in p.parts and str(p.relative_to(site)) not in recorded)
    return {"wheel": wheel.name, "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(), "files_ok": ok,
            "mismatches": bad, "files_not_in_record": extra}


def compute_pins(site: Path) -> dict:
    out = {}
    for name, (rel, cls, fn, _) in core.PINS.items():
        out[name] = core.function_source_sha256(site / "cowrie" / rel, cls, fn)
    return out


def network_scan(site: Path) -> list:
    hits = []
    for p in sorted((site / "cowrie").rglob("*.py")):
        rel = p.relative_to(site / "cowrie")
        if rel.parts[0] in NETWORK_EXEMPT_DIRS:
            continue
        if NETWORK_PATTERN.search(p.read_text(encoding="utf-8", errors="replace")):
            hits.append(str(rel))
    return hits


def live_facts() -> dict:
    """Facts that need the imported package (run under the cowrie venv)."""
    from cowrie.shell.protocol import HoneyPotBaseProtocol
    table = HoneyPotBaseProtocol.commands
    ok, computed = core.deny_set_matches(table)
    families = sorted({n for n in dc.FRICTION_COMMANDS + dc.G_TEMPLATE_COMMANDS + dc.E_TEMPLATE_COMMANDS +
                       dc.PKG_MANAGERS + ("ssh", "scp", "ping", "cp", "mv", "sh", "bash")})
    return {"deny_set_matches_pin": ok, "deny_set": sorted(computed), "command_names": len(table),
            "family_commands_in_stock_table": {n: (getattr(table.get(n), "__module__", None)) for n in families}}


def frozen_parameters() -> dict:
    return {"delay": core.delay_bounds(), "placeholder_max_bytes": dc.PLACEHOLDER_MAX_BYTES,
            "consistency_window": dc.CONSISTENCY_WINDOW, "max_simulated_files": dc.MAX_SIMULATED_FILES,
            "event_cap_per_id": dc.EVENT_CAP_PER_ID, "event_cap_total": dc.EVENT_CAP_TOTAL,
            "url_max": dc.URL_MAX, "host_max": dc.HOST_MAX, "pkg_name_max": dc.PKG_NAME_MAX, "pkg_max": dc.PKG_MAX,
            "delay_exempt_modules": sorted(dc.DELAY_EXEMPT_MODULES), "friction_commands": list(dc.FRICTION_COMMANDS),
            "friction_paths": [list(x) for x in dc.FRICTION_PATHS], "g_template_commands": list(dc.G_TEMPLATE_COMMANDS),
            "e_template_commands": list(dc.E_TEMPLATE_COMMANDS), "pkg_managers": list(dc.PKG_MANAGERS),
            "allowed_content_networks": [str(n) for n in dc.ALLOWED_CONTENT_NETS],
            "simulated_dns_network": str(dc.FAKE_RESOLVE_NET), "placeholder_kinds": list(dc.PLACEHOLDER_KINDS)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--site", required=True, type=Path, help="site-packages of a cowrie==3.1.5 scratch venv")
    ap.add_argument("--wheel", type=Path, help="the cowrie-3.1.5 wheel, to verify RECORD hashes")
    ap.add_argument("--out", type=Path, help="evidence JSON to write")
    ap.add_argument("--print-pins", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    pins = compute_pins(args.site)
    if args.print_pins:
        for name, sha in pins.items():
            print(f"{name} {sha}")
        return 0
    mismatched = {n: {"pinned": core.PINS[n][3], "source": pins[n]} for n in pins if pins[n] != core.PINS[n][3]}
    if args.check:
        for n, v in mismatched.items():
            print(f"MISMATCH {n}: pinned {v['pinned']} source {v['source']}")
        print("pins:", "OK" if not mismatched else f"{len(mismatched)} mismatch(es)")
        return 1 if mismatched else 0
    content = dc.load_content(ROOT / "cowrie" / "extension" / "content")
    evidence = {
        "schema": "cdp-phase13v2-mechanism-audit-v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "decision": "D-233 (mechanism and pins), D-234 (OI-R3 freeze)",
        "label": "[IMPL] read against the cowrie==3.1.5 source; runtime re-check happens in the plugin and the "
                 "trial suites",
        "cowrie_version": "3.1.5", "base_image_digest": core.BASE_IMAGE_DIGEST,
        "record_check": record_check(args.wheel, args.site) if args.wheel else None,
        "pins": {n: {"file": core.PINS[n][0], "class": core.PINS[n][1], "function": core.PINS[n][2],
                     "sha256": pins[n], "matches_code": pins[n] == core.PINS[n][3]} for n in pins},
        "module_pins": {m: list(p) for m, p in core.MODULE_PINS.items()},
        "mechanisms": MECHANISMS,
        "network_capable_modules": network_scan(args.site),
        "network_capable_expected": sorted(["commands/wget.py", "commands/curl.py", "commands/tftp.py",
                                            "commands/ftpget.py", "commands/nc.py", "core/download.py",
                                            "core/network.py", "shell/protocol.py"]),
        "network_notes": {
            "core/utils.py": "not matched by the scan: listening endpoints only (create_endpoint_services)",
            "shell/protocol.py": "connectionMade: a UDP connect() to learn the local address unless "
                                 "[honeypot] internet_facing_ip is set; a connected UDP socket sends no packet; not "
                                 "part of any deception profile",
            "ssh/forwarding.py": "direct-tcpip forwarding is a FakeForwardingChannel (log only) unless "
                                 "forward_redirect or forward_tunnel is enabled (both false by default)",
            "commands/ssh.py, scp.py, ping.py, apt.py, yum.py, python.py, perl.py": "pure emulation; ssh uses "
                                 "socket.inet_aton (a parser) only"},
        "write_hook": {"exists": True, "mechanism": MECHANISMS[dc.M_FRICTION],
                       "covers": "shell redirections (>, >>) to new or existing targets, tee, cp, mv, touch, chmod",
                       "not_covered": "sed -i, tar -x, unzip, scp -t uploads and SFTP writes into persistence "
                                      "paths (documented tells)"},
        "frozen_parameters": frozen_parameters(),
        "content": content.health(),
        "live": None,
        "pins_mismatching_code": mismatched,
    }
    try:
        evidence["live"] = live_facts()
    except Exception as e:  # noqa: BLE001 - recorded, the file facts above stand on their own
        evidence["live"] = {"error": f"{type(e).__name__}: {e}"}
    text = json.dumps(evidence, indent=1, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text, encoding="ascii")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0 if not mismatched else 1


if __name__ == "__main__":
    raise SystemExit(main())
