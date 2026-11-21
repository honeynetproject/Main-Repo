"""Phase 13 v2: build and verify the deception content set of extension v3 (D-234, D-238). Standard library only.

    python3 scripts/phase13v2/content_manifest.py generate   # (re)write the generated files deterministically
    python3 scripts/phase13v2/content_manifest.py build      # write cowrie/extension/content/manifest.json
    python3 scripts/phase13v2/content_manifest.py check      # verify every hash and the loader (exit 1 on any error)

The hand-written files (decoys, breadcrumbs, templates, text placeholders) are reviewed as text in the repository.
The generated ones (binary placeholders, key-shaped decoys, known_hosts) are produced here from fixed inputs, so
re-running ``generate`` reproduces them byte for byte. Every value is synthetic: key bodies are base64 of an
ASCII sentence that says it is not a key, and every secret carries a ``cdpdecoy`` marker.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import struct
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "cowrie" / "extension" / "content"
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpdeception_core as core  # noqa: E402

DECOYS = [  # id, virtual path, file, mode, uid, gid, age in days (D-234)
    ("D-AWS", "/root/.aws/credentials", "decoys/aws_credentials", "0600", 0, 0, 143),
    ("D-SSHKEY", "/root/.ssh/id_rsa", "decoys/id_rsa", "0600", 0, 0, 388),
    ("D-SSHPUB", "/root/.ssh/id_rsa.pub", "decoys/id_rsa.pub", "0644", 0, 0, 388),
    ("D-DBDUMP", "/var/backups/db_dump.sql", "decoys/db_dump.sql", "0640", 0, 0, 2),
    ("D-PASSWD", "/home/phil/passwords.txt", "decoys/passwords.txt", "0600", 1000, 1000, 61),
    ("D-APPCFG", "/etc/app/config.yml", "decoys/app_config.yml", "0640", 0, 0, 97),
    ("D-MYCNF", "/root/.my.cnf", "decoys/my.cnf", "0600", 0, 0, 210),
    ("D-PGPASS", "/root/.pgpass", "decoys/pgpass", "0600", 0, 0, 175),
    ("D-GITCRED", "/root/.git-credentials", "decoys/git_credentials", "0600", 0, 0, 52),
    ("D-ENV", "/opt/app/.env", "decoys/env", "0640", 0, 0, 97),
]
BREADCRUMBS = [  # id, virtual path, file, mode, uid, gid, age, append
    ("B-HOSTS", "/etc/hosts", "breadcrumbs/hosts_append", "0644", 0, 0, 0, True),
    ("B-KNOWN", "/root/.ssh/known_hosts", "breadcrumbs/known_hosts", "0644", 0, 0, 33, False),
    ("B-SSHCFG", "/root/.ssh/config", "breadcrumbs/ssh_config", "0600", 0, 0, 120, False),
    ("B-HIST", "/root/.bash_history", "breadcrumbs/bash_history", "0600", 0, 0, 1, False),
]
LURES = [  # documentation addresses and invented .internal names only (D-237)
    ("L-DB01", ["db-prod-01.corp.internal", "db-prod-01"], "192.0.2.21"),
    ("L-NAS", ["backup-nas.corp.internal", "backup-nas"], "192.0.2.35"),
    ("L-GIT", ["git.corp.internal"], "192.0.2.40"),
    ("L-JUMP", ["jump01.corp.internal", "jump01"], "198.51.100.10"),
    ("L-MON", ["monitor.corp.internal", "monitor"], "198.51.100.25"),
]
TEMPLATES_G = ["ps_aux", "ps_ef", "top_batch", "netstat_listen", "netstat_listen_p", "netstat_all", "netstat_all_p",
               "ss_listen", "ss_listen_p", "ss_all", "ss_all_p", "systemctl_list_units", "systemctl_status_ssh",
               "systemctl_status_cron", "systemctl_status_nginx", "systemctl_status_mariadb", "systemctl_status_docker",
               "systemctl_status_redis", "systemctl_status_rsyslog", "systemctl_unknown", "systemctl_active",
               "systemctl_inactive", "crontab_l", "docker_ps", "docker_ps_a", "docker_images", "uptime", "w", "last",
               "dmesg", "df", "df_h", "mount"]
TEMPLATES_E = ["arp_a", "ip_neigh", "ip_addr", "ip_route", "ifconfig", "netstat_an", "ss_an"]
# Profile G commands answered only for an exact argument list, and the systemd units it knows (data, not code).
TEMPLATES_G_EXACT = {"docker": {"ps": "g_docker_ps", "ps -a": "g_docker_ps_a", "ps --all": "g_docker_ps_a",
                                "images": "g_docker_images", "image ls": "g_docker_images"}}
TEMPLATES_G_SERVICES = {"ssh": "ssh", "sshd": "ssh", "cron": "cron", "crond": "cron", "nginx": "nginx",
                        "mariadb": "mariadb", "mysql": "mariadb", "mysqld": "mariadb", "docker": "docker",
                        "dockerd": "docker", "redis": "redis", "redis-server": "redis", "rsyslog": "rsyslog"}
PLACEHOLDERS = {"sh": "placeholders/sh.txt", "py": "placeholders/py.txt", "pl": "placeholders/pl.txt",
                "php": "placeholders/php.txt", "text": "placeholders/text.txt", "elf": "placeholders/elf.bin",
                "tgz": "placeholders/tgz.bin", "zip": "placeholders/zip.bin"}
SET_VERSIONS = {"decoys": "cdp-decoys-v1", "breadcrumbs": "cdp-breadcrumbs-v1", "templates_g": "cdp-g-templates-v2",
                "templates_e": "cdp-e-templates-v1", "placeholders": "cdp-placeholders-v1"}

TEXT_PLACEHOLDERS = {
    "placeholders/sh.txt": "#!/bin/sh\n# installer stub (cdp-placeholder sh v1)\nexit 0\n",
    "placeholders/py.txt": "#!/usr/bin/env python3\n# cdp-placeholder py v1\nimport sys\nsys.exit(0)\n",
    "placeholders/pl.txt": "#!/usr/bin/perl\n# cdp-placeholder pl v1\nexit 0;\n",
    "placeholders/php.txt": "<?php\n// cdp-placeholder php v1\nexit(0);\n",
    "placeholders/text.txt": "# cdp-placeholder text v1\n",
}
MARKER = b"cdp-placeholder elf v1: synthetic, non-functional research honeypot placeholder; it executes nothing.\n"


def _wrap(b64: str, width: int = 70) -> str:
    return "\n".join(b64[i:i + width] for i in range(0, len(b64), width))


def elf_placeholder() -> bytes:
    """An ELF64 header with no program headers (it cannot be executed) followed by the marker and zero padding."""
    ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8)
    header = ident + struct.pack("<HHIQQQIHHHHHH", 2, 0x3E, 1, 0x401000, 0, 0, 0, 64, 56, 0, 64, 0, 0)
    body = header + MARKER
    return body + bytes(1024 - len(body))


def tgz_placeholder() -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        data = b"cdp-placeholder tgz v1: synthetic research honeypot placeholder archive.\n"
        info = tarfile.TarInfo("README")
        info.size, info.mtime, info.mode, info.uname, info.gname = len(data), 1700000000, 0o644, "root", "root"
        tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def zip_placeholder() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("README", date_time=(2023, 11, 14, 22, 13, 20))
        zf.writestr(info, "cdp-placeholder zip v1: synthetic research honeypot placeholder archive.\n")
    return out.getvalue()


def ssh_private_key() -> str:
    sentence = b"cdpdecoy-SSHKEY synthetic research honeypot decoy; this is not a private key. "
    return ("-----BEGIN OPENSSH PRIVATE KEY-----\n" + _wrap(base64.b64encode(sentence * 18).decode()) +
            "\n-----END OPENSSH PRIVATE KEY-----\n")


def ssh_public_key(tag: bytes, comment: str, kind: bytes = b"ssh-rsa") -> str:
    blob = struct.pack(">I", len(kind)) + kind + b"cdpdecoy-" + tag + b"-not-a-key-" * 6
    return f"{kind.decode()} {base64.b64encode(blob).decode()} {comment}"


def known_hosts() -> str:
    lines = []
    for lure_id, names, ip in LURES:
        lines.append(f"{names[0]},{ip} " + ssh_public_key(lure_id.encode(), "", b"ssh-ed25519").rstrip())
    return "\n".join(lines) + "\n"


def generate() -> None:
    files = {"placeholders/elf.bin": elf_placeholder(), "placeholders/tgz.bin": tgz_placeholder(),
             "placeholders/zip.bin": zip_placeholder(), "decoys/id_rsa": ssh_private_key().encode(),
             "decoys/id_rsa.pub": (ssh_public_key(b"SSHPUB", "deploy@build01") + "\n").encode(),
             "breadcrumbs/known_hosts": known_hosts().encode()}
    files.update({k: v.encode() for k, v in TEXT_PLACEHOLDERS.items()})
    for rel, data in files.items():
        path = CONTENT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(f"wrote {rel} ({len(data)} bytes)")


def sha(rel: str) -> str:
    return hashlib.sha256((CONTENT / rel).read_bytes()).hexdigest()


def manifest() -> dict:
    sets = {
        "decoys": {"items": [{"id": i, "path": p, "file": f, "mode": m, "uid": u, "gid": g, "age_days": a}
                             for i, p, f, m, u, g, a in DECOYS]},
        "breadcrumbs": {"items": [{"id": i, "path": p, "file": f, "mode": m, "uid": u, "gid": g, "age_days": a,
                                   "append": ap} for i, p, f, m, u, g, a, ap in BREADCRUMBS],
                        "lures": [{"id": i, "names": n, "ip": ip} for i, n, ip in LURES]},
        "templates_g": {"templates": {f"g_{t}": f"templates_g/{t}.txt" for t in TEMPLATES_G},
                        "exact": TEMPLATES_G_EXACT, "services": TEMPLATES_G_SERVICES},
        "templates_e": {"templates": {f"e_{t}": f"templates_e/{t}.txt" for t in TEMPLATES_E}},
        "placeholders": {"kinds": dict(PLACEHOLDERS)},
    }
    for name, spec in sets.items():
        rels = ([x["file"] for x in spec.get("items", [])] + list(spec.get("templates", {}).values()) +
                list(spec.get("kinds", {}).values()))
        spec["version"] = SET_VERSIONS[name]
        spec["files"] = {rel: sha(rel) for rel in sorted(rels)}
    return {"version": core.CONTENT_VERSION, "comment": "D-234/D-238: synthetic content only; regenerate with "
            "scripts/phase13v2/content_manifest.py build", "sets": sets}


def build() -> None:
    text = json.dumps(manifest(), indent=1, sort_keys=True) + "\n"
    (CONTENT / "manifest.json").write_text(text, encoding="ascii")
    print("wrote manifest.json")


def check() -> int:
    errors = []
    on_disk = json.loads((CONTENT / "manifest.json").read_text(encoding="ascii"))
    if on_disk != manifest():
        errors.append("manifest.json differs from the files or the metadata (run build)")
    content = core.load_content(CONTENT)
    for name, s in content.sets.items():
        if not s["ok"]:
            errors.append(f"set {name}: {s['error']}")
    listed = {rel for s in on_disk["sets"].values() for rel in s["files"]}
    present = {str(p.relative_to(CONTENT)) for p in CONTENT.rglob("*") if p.is_file() and p.name != "manifest.json"}
    if present - listed:
        errors.append(f"unlisted content files: {sorted(present - listed)}")
    for e in errors:
        print("ERROR", e)
    print("content check:", "OK" if not errors else f"{len(errors)} error(s)")
    for name, s in sorted(content.health().items()):
        print(f"  {name:<13} {s['version']:<22} {s['sha256']}")
    return 1 if errors else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("generate", "build", "check"))
    args = ap.parse_args(argv)
    if args.action == "generate":
        generate()
        return 0
    if args.action == "build":
        build()
        return 0
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
