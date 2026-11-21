"""Phase 13 v2: the deception content of extension v3 is verified, synthetic and harmless (D-234, D-237, D-238). [IMPL]

- every file is listed in content/manifest.json with its SHA-256, and the manifest equals what the builder produces;
- a tampered or missing file fails its set, and the modules that need the set become unverified (fail closed);
- addresses: documentation ranges and loopback only; lures are invented ``.internal`` names on documentation addresses;
- no real hostnames on public suffixes except the reserved example.com/.net/.org; every secret-looking value carries
  the ``cdpdecoy`` honeytoken marker; key bodies decode to a sentence that says they are not keys;
- placeholders are inert: the shell placeholder is comments plus ``exit 0``, the ELF one has no program header."""
import base64
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "cowrie" / "extension" / "content"
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as C  # noqa: E402
import cdpdeception_core as D  # noqa: E402

PUBLIC_DOMAIN = re.compile(r"(?<![\w.@-])((?:[A-Za-z0-9-]+\.)+(?:com|net|org|io|dev|cloud|info|biz|co|uk|de|ru|cn|us))"
                           r"(?![\w.-])")
SECRET_HINT = re.compile(r"(password|passwd|secret|token|key|_pw|pass)\s*[=:]\s*(\S+)", re.I)


def text_files():
    for p in sorted(CONTENT.rglob("*")):
        if p.is_file() and p.suffix != ".bin":
            yield p, p.read_text(encoding="utf-8")


def test_the_manifest_lists_every_file_with_its_hash_and_the_builder_agrees():
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/phase13v2/content_manifest.py"), "check"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "content check: OK" in r.stdout
    manifest = json.loads((CONTENT / "manifest.json").read_text())
    for spec in manifest["sets"].values():
        for rel, sha in spec["files"].items():
            assert hashlib.sha256((CONTENT / rel).read_bytes()).hexdigest() == sha, rel


def test_the_loader_accepts_the_shipped_content():
    content = D.load_content(CONTENT)
    assert {name: s["ok"] for name, s in content.health().items()} == {s: True for s in D.CONTENT_SETS}
    assert len(content.decoys) == 10 and len(content.lures) == 5 and len(content.breadcrumbs) == 4
    assert set(content.placeholders) == set(D.PLACEHOLDER_KINDS)
    assert {k for k in content.templates if k.startswith("e_")} == {"e_arp_a", "e_ip_neigh", "e_ip_addr", "e_ip_route",
                                                                     "e_ifconfig", "e_netstat_an", "e_ss_an"}
    assert content.lure_for("db-prod-01") is content.lure_for("192.0.2.21") is not None
    assert content.lure_for("203.0.113.9") is None and content.decoy_at("/root/.aws/credentials").file_id == "D-AWS"


@pytest.mark.parametrize("damage", ["tamper", "delete", "extra_template_placeholder"])
def test_a_damaged_set_fails_alone_and_its_modules_become_unverified(tmp_path, damage):
    root = tmp_path / "content"
    shutil.copytree(CONTENT, root)
    target = root / "decoys" / "aws_credentials"
    if damage == "tamper":
        target.write_text(target.read_text().replace("cdpdecoy", "realkey"))
    elif damage == "delete":
        target.unlink()
    else:
        t = root / "templates_g" / "uptime.txt"
        t.write_text(t.read_text() + "{{secret}}\n")
    content = D.load_content(root)
    broken = "decoys" if damage != "extra_template_placeholder" else "templates_g"
    assert not content.sets[broken]["ok"] and content.sets[broken]["error"]
    assert all(s["ok"] for n, s in content.sets.items() if n != broken)
    pins = {n: C.PinResult(n, v[3], v[3]) for n, v in C.PINS.items()}
    health = C.module_health(pins, content, hook_installed=True, lab_verified=C.MODULES)
    module = D.M_DECOY if broken == "decoys" else D.M_TEMPLATES
    assert not health[module].applicable and not health[module].verified
    profile = "PROFILE_D" if broken == "decoys" else "PROFILE_G"
    assert profile not in C.profiles_where(health, "applicable")
    assert "PROFILE_A" in C.profiles_where(health, "verified")


def test_a_missing_manifest_is_an_error(tmp_path):
    with pytest.raises(D.ContentError):
        D.load_content(tmp_path)


def test_addresses_are_documentation_ranges_or_loopback_only():
    for p, text in text_files():
        assert D.address_violations(text) == [], p
    assert D.address_violations("8.8.8.8 10.0.0.1 192.168.1.1") == ["8.8.8.8", "10.0.0.1", "192.168.1.1"]
    assert D.address_violations("192.0.2.1 198.51.100.2 203.0.113.3 127.0.0.1 255.255.255.0") == []


def test_lures_are_invented_internal_names_on_documentation_addresses(tmp_path):
    content = D.load_content(CONTENT)
    for lure in content.lures:
        assert lure.ip.startswith(("192.0.2.", "198.51.100.")), lure
        assert all(n.endswith(".internal") or "." not in n for n in lure.names), lure
    root = tmp_path / "c"
    shutil.copytree(CONTENT, root)
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["sets"]["breadcrumbs"]["lures"][0]["ip"] = "8.8.8.8"
    (root / "manifest.json").write_text(json.dumps(manifest))
    assert not D.load_content(root).sets["breadcrumbs"]["ok"]


def test_no_real_public_hostnames():
    allowed = ("example.com", "example.net", "example.org")
    for p, text in text_files():
        for m in PUBLIC_DOMAIN.finditer(text):
            assert m.group(1).lower().endswith(allowed), (p, m.group(1))


def test_every_secret_looking_value_is_a_marked_synthetic_decoy():
    content = D.load_content(CONTENT)
    for d in content.decoys:
        text = d.data.decode()
        if d.file_id in ("D-SSHKEY", "D-SSHPUB"):                     # the marker sits inside the base64 body
            body = text.splitlines()[1:-1] if d.file_id == "D-SSHKEY" else [text.split()[1]]
            assert b"cdpdecoy-SSH" in base64.b64decode("".join(body)), d.file_id
            continue
        assert "cdpdecoy" in text, d.file_id
        for m in SECRET_HINT.finditer(text):
            value = m.group(2)
            if value in ("app", "root", "backup", "noreply@example.com", "127.0.0.1", "eu-central-1"):
                continue
            assert "cdpdecoy" in value.lower() or "CDPDECOY" in value or value.startswith("base64:"), (d.file_id, value)
    key = content.decoy_at("/root/.ssh/id_rsa").data.decode().splitlines()
    assert key[0] == "-----BEGIN OPENSSH PRIVATE KEY-----" and key[-1] == "-----END OPENSSH PRIVATE KEY-----"
    assert b"not a private key" in base64.b64decode("".join(key[1:-1]))
    for line in (CONTENT / "breadcrumbs" / "known_hosts").read_text().splitlines():
        assert b"not-a-key" in base64.b64decode(line.split()[2])


def test_placeholders_are_inert():
    content = D.load_content(CONTENT)
    sh = content.placeholders["sh"].decode().splitlines()
    assert all(line.startswith("#") or line == "exit 0" for line in sh)
    elf = content.placeholders["elf"]
    assert elf[:4] == b"\x7fELF" and struct.unpack_from("<H", elf, 56)[0] == 0          # e_phnum = 0: not executable
    assert b"non-functional" in elf and len(elf) <= D.PLACEHOLDER_MAX_BYTES
    assert all(b"cdp-placeholder" in data or kind in ("tgz", "zip") for kind, data in content.placeholders.items())


def test_templates_use_only_allowlisted_placeholders_and_render_without_leftovers():
    content = D.load_content(CONTENT)
    values = {k: "v" for k in D.TEMPLATE_VALUES}
    for tid, text in content.templates.items():
        assert set(D.PLACEHOLDER_RE.findall(text)) <= D.TEMPLATE_VALUES, tid
        assert "{{" not in D.render_template(text, values), tid
    assert set(content.template_exact) and all(t in content.templates for m in content.template_exact.values()
                                               for t in m.values())
    assert all(f"g_systemctl_status_{v}" in content.templates for v in content.services.values())
    assert all(t not in D.TEMPLATE_BUILTIN for t in content.templates)


def test_content_set_hashes_cover_metadata(tmp_path):
    root = tmp_path / "c"
    shutil.copytree(CONTENT, root)
    before = D.load_content(root).set_sha256("decoys")
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["sets"]["decoys"]["items"][0]["path"] = "/root/.aws/other"
    (root / "manifest.json").write_text(json.dumps(manifest))
    assert D.load_content(root).set_sha256("decoys") != before
