"""Phase 13 v2: the lab gate (D-233, D-244). [IMPL]

The image's ``lab_verified_modules`` (cowrie/config/cowrie.cfg) decides which profiles the extension reports as
supported, the only ones the controller binds. A module may be listed only while the owner-run lab evidence
(docs/phases/evidence/phase13v2_lab.json, OT-09) is complete and passing on one recorded extension build, and every
profile the list makes supported passed its own lab checks there. The run-1 evidence stays as history."""
import configparser
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as C  # noqa: E402
import cdpdeception_core as dc  # noqa: E402

CFG = ROOT / "cowrie" / "config" / "cowrie.cfg"
EVIDENCE = ROOT / "docs" / "phases" / "evidence" / "phase13v2_lab.json"
RUN1 = ROOT / "docs" / "phases" / "evidence" / "phase13v2_lab_run1.json"


def listed():
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(CFG, encoding="utf-8")
    raw = cp.get("output_cdpcontrol", "lab_verified_modules", fallback="")
    return raw, C.parse_module_list(raw)


def supported_by(modules):
    return {p for p, mods in dc.PROFILE_MODULES.items() if set(mods) <= set(modules)}


def test_every_listed_name_is_a_known_module_listed_once():
    raw, modules = listed()
    names = [w for w in re.split(r"[\s,]+", raw.strip()) if w]
    assert len(names) == len(set(names))
    assert set(names) == set(modules)          # parse_module_list ignores unknown names: a typo must fail here


def test_listed_modules_are_backed_by_complete_passing_lab_evidence_from_one_build():
    _, modules = listed()
    if not modules:
        return
    ev = json.loads(EVIDENCE.read_text())
    assert ev["schema"] == "cdp-phase13v2-lab-v1" and ev["label"] == "[LAB]"
    assert ev["overall"] == {"complete": True, "pass": True}
    for section in ("vm-actions", "isolation", "kali", "egress"):
        assert ev[section]["pass"] is True and ev[section]["passed"] == ev[section]["total"]
    build = ev["vm-actions"]["extension_commit"]
    assert re.fullmatch(r"[0-9a-f]{12}", build) and ev["isolation"]["extension_commit"] == build
    assert build in CFG.read_text()            # the cfg names the build the evidence came from
    for profile in supported_by(modules):
        result = ev["profiles"][profile]
        assert result["pass"] is True and result["passed"] == result["total"] > 0, profile
    for module in modules:                     # each listed module was exercised by a passing profile
        assert any(module in dc.PROFILE_MODULES[p] and ev["profiles"][p]["pass"] for p in dc.PROFILES), module


def test_d244_verifies_every_module_so_every_profile_is_supported():
    _, modules = listed()
    assert modules == set(dc.MODULES)
    assert supported_by(modules) == set(dc.PROFILES)
    # as the plugin computes it: with every pin and content set healthy, all eight profiles are verified
    content = dc.load_content(ROOT / "cowrie" / "extension" / "content")
    pins = {n: C.PinResult(n, v[3], v[3]) for n, v in C.PINS.items()}
    health = C.module_health(pins, content, hook_installed=True, lab_verified=modules)
    assert C.profiles_where(health, "verified") == frozenset(dc.PROFILES)


def test_the_failed_run_1_is_kept_as_history_and_never_counts():
    run1 = json.loads(RUN1.read_text())
    assert run1["overall"] == {"complete": True, "pass": False}
    assert run1["profiles"]["PROFILE_C"]["pass"] is False
    assert run1["vm-actions"]["extension_commit"] != json.loads(EVIDENCE.read_text())["vm-actions"]["extension_commit"]
