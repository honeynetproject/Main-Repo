"""Phase 13 second pass: the pure logic of the Cowrie control extension (design v3 tests T1-T13).

Imports ``cowrie/extension/cdpcontrol_core.py`` directly (no Twisted, no Cowrie). Nothing here is
evidence that Cowrie behaviour changes; that is the owner-run lab test."""
import hashlib
import json
import sys
import types
import weakref
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as C  # noqa: E402

from ai_core.rl.actions import PROFILES as REGISTRY_PROFILES, REGISTRY  # noqa: E402

TEMPLATES_DIR = ROOT / "cowrie" / "extension" / "templates" / "profile_g"
EGRESS_NAMES = {
    "cowrie.commands.wget": ["/usr/bin/wget", "wget", "/usr/bin/dget", "dget"],
    "cowrie.commands.curl": ["/usr/bin/curl", "curl"],
    "cowrie.commands.tftp": ["/usr/bin/tftp", "tftp"],
    "cowrie.commands.ftpget": ["/usr/bin/ftpget", "ftpget"],
    "cowrie.commands.nc": ["/bin/nc", "nc", "/usr/bin/nc", "netcat", "/bin/netcat"],
}


def fake_command_table(extra=None, drop=()):
    table = {}
    for module, names in EGRESS_NAMES.items():
        cls = type("Command_x", (), {"__module__": module})
        for n in names:
            if n not in drop:
                table[n] = cls
    for n in ("ls", "/bin/ls", "uname", "uptime", "/usr/bin/uptime", "w", "last", "cat"):
        table[n] = type("Command_y", (), {"__module__": "cowrie.commands.base"})
    table.update(extra or {})
    return table


class Clock:
    def __init__(self, t=0.0):
        self.t = float(t)

    def __call__(self):
        return self.t


class FakeTransport:
    def __init__(self):
        self.transport = object()        # Cowrie sets this to None in connectionLost


def registry(clock=None, **kw):
    return C.Registry(instance_id="inst-1", clock=clock or Clock(), **kw)


@pytest.fixture
def templates():
    return C.load_templates(TEMPLATES_DIR)


# ---- pinned facts ---------------------------------------------------------------------------------

def test_profiles_and_action_mapping_equal_the_phase11_registry():
    assert C.PROFILES == REGISTRY_PROFILES
    assert dict(C.ACTION_TO_PROFILE) == {a.action_id: a.target_profile for a in REGISTRY if a.target_profile}
    assert C.SUPPORTED_PROFILES == {"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"} and C.STOCK_PROFILE == "PROFILE_A"


def test_t1_deny_set_is_computed_from_the_command_table_and_matches_the_pin():
    ok, computed = C.deny_set_matches(fake_command_table())
    assert ok and computed == C.PINNED_SAFE_BASELINE_DENY and len(computed) == 15
    assert {"nc", "netcat", "/bin/netcat", "dget", "/usr/bin/dget"} <= computed


@pytest.mark.parametrize("mutation", [dict(drop=("netcat",)), dict(drop=("/usr/bin/dget",)),
                                      dict(extra={"zz": type("Command_z", (), {"__module__": "cowrie.commands.nc"})})])
def test_t2_a_changed_table_fails_closed(mutation):
    ok, computed = C.deny_set_matches(fake_command_table(**mutation))
    assert not ok and computed != C.PINNED_SAFE_BASELINE_DENY


def test_pinned_getcommand_hash_method_is_the_ast_segment(tmp_path):
    src = "class HoneyPotBaseProtocol:\n    def other(self):\n        pass\n\n    def getCommand(self, cmd, paths, cwd):\n        return None\n\n\ndef x():\n    pass\n"
    p = tmp_path / "protocol.py"
    p.write_text(src)
    seg = "    def getCommand(self, cmd, paths, cwd):\n        return None\n"
    assert C.function_source_sha256(p, "HoneyPotBaseProtocol", "getCommand") == hashlib.sha256(seg.encode()).hexdigest()
    assert C.function_source_sha256(p, "HoneyPotBaseProtocol", "missing") is None
    assert len(C.PINNED_GETCOMMAND_SHA256) == 64


# ---- resolution ------------------------------------------------------------------------------------

def test_t3_safe_baseline_denies_every_pinned_name_and_path(templates):
    r = registry()
    r.session_connected("s1")
    assert r.apply("s1", "SAFE_BASELINE", None).ok
    for name in C.PINNED_SAFE_BASELINE_DENY:
        assert r.resolve("s1", name, C.PINNED_SAFE_BASELINE_DENY, templates) is C.DENY
    for name in ("ls", "uname", "uptime", "/usr/bin/uptime", "cat"):
        assert r.resolve("s1", name, C.PINNED_SAFE_BASELINE_DENY, templates) is None


def test_t4_relative_paths_and_other_sessions_are_never_matched(templates):
    r = registry()
    r.session_connected("s1")
    r.session_connected("s2")
    r.apply("s1", "SAFE_BASELINE", None)
    for name in ("./wget", "../bin/nc", "wget2", "WGET"):
        assert r.resolve("s1", name, C.PINNED_SAFE_BASELINE_DENY, templates) is None
    assert r.resolve("s2", "wget", C.PINNED_SAFE_BASELINE_DENY, templates) is None
    assert r.resolve(None, "wget", C.PINNED_SAFE_BASELINE_DENY, templates) is None
    assert r.resolve("never-seen", "wget", C.PINNED_SAFE_BASELINE_DENY, templates) is None


def test_t5_profile_g_answers_the_six_names_and_paths_only(templates):
    r = registry()
    r.session_connected("s1")
    assert r.apply("s1", "PROFILE_G", "11111111-2222-4333-8444-555555555555").ok
    for name, aliases in C.PROFILE_G_TEMPLATES.items():
        for alias in aliases:
            assert r.resolve("s1", alias, C.PINNED_SAFE_BASELINE_DENY, templates) == templates[name]
    for name in ("ls", "wget", "nc", "./uptime", "uptime --help", "/bin/uptime"):
        assert r.resolve("s1", name, C.PINNED_SAFE_BASELINE_DENY, templates) is None
    assert r.get("s1").to_dict() == {"session_id": "s1", "active_profile": "PROFILE_G", "source": "applied",
                                     "decision_id": "11111111-2222-4333-8444-555555555555", "live": True}


def test_profile_a_and_no_entry_are_stock(templates):
    r = registry()
    r.session_connected("s1")
    assert r.get("s1").source == "stock" and r.get("s1").active_profile == "PROFILE_A"
    r.apply("s1", "PROFILE_G", None)
    res = r.apply("s1", "PROFILE_A", None)
    assert res.ok and res.previous_profile == "PROFILE_G" and res.previous_source == "applied"
    assert r.get("s1").source == "applied" and r.get("s1").active_profile == "PROFILE_A"
    assert all(r.resolve("s1", n, C.PINNED_SAFE_BASELINE_DENY, templates) is None
               for n in list(C.PINNED_SAFE_BASELINE_DENY) + ["uptime", "dmesg"])


def test_t6_t7_apply_needs_a_live_session_and_a_supported_profile():
    r = registry()
    res = r.apply("ghost", "PROFILE_G", None)
    assert (res.ok, res.code) == (False, "session_not_found") and r.get("ghost") is None
    r.session_connected("s1")
    for p in ("PROFILE_B", "PROFILE_F", "NOPE", ""):
        assert r.apply("s1", p, None).code == "unsupported_profile"
    assert r.stats()["applied_total"] == 0


def test_t8_purge_on_close_and_fail_closed_resolution(templates):
    r = registry()
    r.session_connected("s1")
    r.apply("s1", "SAFE_BASELINE", None)
    r.session_closed("s1")
    assert r.get("s1") is None and r.resolve("s1", "wget", C.PINNED_SAFE_BASELINE_DENY, templates) is None

    class Broken(C.Registry):
        def resolve(self, *a, **k):
            raise RuntimeError("registry corrupted")
    b = Broken(instance_id="x", clock=Clock())
    decision, err = C.safe_resolve(b, "s1", "wget", C.PINNED_SAFE_BASELINE_DENY, templates)
    assert decision is C.DENY and err == "RuntimeError"
    decision, err = C.safe_resolve(b, "s1", "ls", C.PINNED_SAFE_BASELINE_DENY, templates)
    assert decision is None and err == "RuntimeError"
    assert C.safe_resolve(r, "s1", "wget", C.PINNED_SAFE_BASELINE_DENY, templates) == (None, None)


def test_t9_an_active_session_keeps_its_profile_beyond_any_time_threshold(templates):
    clock = Clock(0.0)
    r = registry(clock)
    r.session_connected("s1")
    t1 = FakeTransport()
    r.apply("s1", "PROFILE_G", None)
    r.touch("s1", weakref.ref(t1))
    for t in (100, 500, 900, 2000, 20000, 90000):          # far beyond 2 x idle_timeout (360 s) and 24 h
        clock.t = float(t)
        r.event("s1")
        assert r.sweep() == [] and r.get("s1").active_profile == "PROFILE_G"
    clock.t = 200000.0
    assert r.sweep() == [] and r.get("s1").active_profile == "PROFILE_G"     # a live reference is never aged out
    t1.transport = None                                                   # Cowrie's connectionLost
    assert r.sweep() == ["s1"] and r.get("s1") is None
    r.session_connected("s2")
    t2 = FakeTransport()
    r.apply("s2", "SAFE_BASELINE", None)
    r.touch("s2", weakref.ref(t2))
    del t2
    assert r.sweep() == ["s2"]                                            # dead reference purges


def test_t9b_orphan_bound_never_fires_while_events_exist():
    clock = Clock(0.0)
    r = registry(clock)
    r.session_connected("s1")
    r.apply("s1", "PROFILE_G", None)                                      # no transport reference yet
    for t in (3600, 7200, 86000):
        clock.t = float(t)
        r.event("s1")
        assert r.sweep() == []
    clock.t = 86000 + 86400 + 1
    assert r.sweep() == ["s1"]                                            # 24 h without any event or reference


def test_t10_cap_refuses_new_entries_without_evicting():
    r = registry(cap=2)
    for s in ("a", "b", "c"):
        r.session_connected(s)
    assert r.apply("a", "PROFILE_G", None).ok and r.apply("b", "PROFILE_G", None).ok
    res = r.apply("c", "PROFILE_G", None)
    assert (res.ok, res.code) == (False, "registry_full") and r.get("a").active_profile == "PROFILE_G"
    assert r.apply("a", "SAFE_BASELINE", None).ok                          # re-applying an existing entry is fine


def good_body(**kw):
    d = {"decision_id": "12345678-1234-4123-8123-123456789abc", "action_id": 8, "parameters": {}, "profile": "PROFILE_G"}
    d.update(kw)
    return json.dumps(d).encode()


@pytest.mark.parametrize("body,code", [
    (b"not json", "invalid_request"), (b"[]", "invalid_request"), (b"x" * 5000, "invalid_request"),
    (good_body(action_id=0), "invalid_request"), (good_body(action_id=9), "invalid_request"),
    (good_body(action_id=True), "invalid_request"), (good_body(action_id="8"), "invalid_request"),
    (good_body(parameters={"command": "id"}), "invalid_request"), (good_body(profile="PROFILE_A"), "invalid_request"),
    (good_body(profile="PROFILE_X"), "invalid_request"), (good_body(decision_id="nope"), "invalid_request"),
    (good_body(extra=1), "invalid_request"), (good_body(previous="PROFILE_Z"), "invalid_request"),
    (good_body(action_id=3, profile="PROFILE_B"), "unsupported_profile"),
])
def test_t11_request_validation(body, code):
    with pytest.raises(C.RequestError) as e:
        C.parse_apply_request(body)
    assert e.value.code == code


def test_t11b_valid_requests_parse():
    assert C.parse_apply_request(good_body()) == {"decision_id": "12345678-1234-4123-8123-123456789abc", "action_id": 8,
                                                  "profile": "PROFILE_G", "previous": None}
    assert C.parse_apply_request(good_body(action_id=1, profile="SAFE_BASELINE", previous="PROFILE_A"))["previous"] == "PROFILE_A"
    assert C.valid_session_id("307491d7cd54") and not C.valid_session_id("bad id") and not C.valid_session_id("")


def test_t12_templates_are_ascii_newline_terminated_and_bounded(tmp_path, templates):
    assert set(templates) == set(C.PROFILE_G_TEMPLATES)
    for name, data in templates.items():
        assert data.endswith(b"\n") and data.decode("ascii") and len(data) <= C.MAX_TEMPLATE_BYTES
    assert templates["nproc"] == b"8\n" and b"8" in templates["lscpu"]
    assert all(h == hashlib.sha256(templates[n]).hexdigest() for n, h in C.template_hashes(templates).items())
    d = tmp_path / "t"
    d.mkdir()
    for name in C.PROFILE_G_TEMPLATES:
        (d / f"{name}.txt").write_bytes(b"ok\n")
    assert len(C.load_templates(d)) == 6
    (d / "uptime.txt").write_bytes(b"no newline")
    with pytest.raises(C.TemplateError):
        C.load_templates(d)
    (d / "uptime.txt").write_bytes("café\n".encode("utf-8"))
    with pytest.raises(C.TemplateError, match="ASCII"):
        C.load_templates(d)
    (d / "uptime.txt").write_bytes(b"ok\n")
    (d / "extra.txt").write_bytes(b"x\n")
    with pytest.raises(C.TemplateError, match="unexpected"):
        C.load_templates(d)
    (d / "extra.txt").unlink()
    (d / "nproc.txt").unlink()
    with pytest.raises(C.TemplateError, match="missing"):
        C.load_templates(d)


def test_t13_token_and_global_limiter():
    with pytest.raises(C.ExtensionError):
        C.check_token_config("short")
    with pytest.raises(C.ExtensionError):
        C.check_token_config("x" * 40 + " y")
    tok = C.check_token_config("a" * 40)
    assert C.token_ok("Bearer " + tok, tok) and C.token_ok(b"Bearer " + tok.encode(), tok)
    assert not C.token_ok("Bearer " + "a" * 39 + "b", tok) and not C.token_ok(None, tok) and not C.token_ok("", tok)
    assert not C.token_ok(b"\xff\xfe", tok)
    clock = Clock(0.0)
    lim = C.UnauthLimiter(clock=clock, window_s=10, max_failures=3, hold_s=60)
    for _ in range(2):
        lim.record_failure()
    assert not lim.throttled()
    lim.record_failure()
    assert lim.throttled() and lim.failures_total == 3
    clock.t = 59.0
    assert lim.throttled()
    clock.t = 60.5
    assert not lim.throttled()
    assert json.loads(C.encode_json(lim.to_dict())) == {"failures_total": 3, "throttled": False}


# ---- T14: Cowrie version extraction and the static /health metadata (HTTP 500 regression) ----------
# Byte-exact copy of src/cowrie/_version.py inside cowrie/cowrie:3.1.5@sha256:797d45ca… (generated at the
# image build by setuptools-scm; not in the source archive). Cowrie's package __init__ binds
# ``cowrie.__version__`` to this module, which is what put a module object into /health.
PINNED_VERSION_PY = '''# file generated by vcs-versioning
# don't change, don't track in version control
from __future__ import annotations

__all__ = [
    "__version__",
    "__version_tuple__",
    "version",
    "version_tuple",
    "__commit_id__",
    "commit_id",
]

version: str
__version__: str
__version_tuple__: tuple[int | str, ...]
version_tuple: tuple[int | str, ...]
commit_id: str | None
__commit_id__: str | None

__version__ = version = '3.1.5'
__version_tuple__ = version_tuple = (3, 1, 5)

__commit_id__ = commit_id = 'gfc2bde055'
'''
PINNED_VERSION_PY_SHA256 = "53e850591013dc15a2b43487293b3109f86663851c11d3a6c9852720945fd0dc"
STARTED_AT = "2026-11-17T00:00:00.000000Z"


def cowrie_modules(version_source=PINNED_VERSION_PY, package_binds_module=True):
    """The 3.1.5 layout: ``cowrie._version`` executed from the generated file, and the package
    attribute bound exactly as ``cowrie/__init__.py`` binds it (``__version__ = cowrie_version``)."""
    version_module = types.ModuleType("cowrie._version")
    exec(compile(version_source, "cowrie/_version.py", "exec"), version_module.__dict__)
    package = types.ModuleType("cowrie")
    package._version = version_module
    if package_binds_module:
        package.__version__ = version_module
    return {"cowrie": package, "cowrie._version": version_module}


def importer(modules, error=None):
    def import_module(name):
        if error is not None:
            raise error
        if name not in modules:
            raise ModuleNotFoundError(f"No module named {name!r}")
        return modules[name]
    return import_module


def version_module_with(value):
    module = types.ModuleType("cowrie._version")
    module.__version__ = value
    return module


def module_whose_attribute_lookup_raises():
    module = types.ModuleType("cowrie._version")

    def __getattr__(name):                                                  # PEP 562 hook; getattr's default
        raise RuntimeError(f"lookup of {name} failed")                      # only absorbs AttributeError
    module.__getattr__ = __getattr__
    return module


def test_t14_fixture_is_the_pinned_generated_version_module():
    assert len(PINNED_VERSION_PY.encode()) == 528
    assert hashlib.sha256(PINNED_VERSION_PY.encode()).hexdigest() == PINNED_VERSION_PY_SHA256


def test_t14_version_string_is_read_from_the_pinned_version_module():
    modules = cowrie_modules()
    assert isinstance(modules["cowrie"].__version__, types.ModuleType)   # the 3.1.5 binding behind the 500
    version = C.cowrie_version(importer(modules))
    assert type(version) is str
    assert version == modules["cowrie._version"].__version__ == modules["cowrie._version"].version


def test_t14_package_attribute_is_used_only_when_it_is_a_version_string():
    package = types.ModuleType("cowrie")
    package.__version__ = "3.2.0"
    assert C.cowrie_version(importer({"cowrie": package})) == "3.2.0"
    # the version module wins when both are readable
    modules = {"cowrie": package, "cowrie._version": version_module_with("3.1.5")}
    assert C.cowrie_version(importer(modules)) == "3.1.5"


@pytest.mark.parametrize("value", [types.ModuleType("cowrie._version"), (3, 1, 5), 315, 3.15, b"3.1.5", "", " 3.1.5",
                                   "3.1.5\n", "3.1.5; rm", "x" * 65, None, object(), ["3.1.5"]])
def test_t14_unexpected_version_values_give_none_never_an_object(value):
    package = types.ModuleType("cowrie")
    package.__version__ = types.ModuleType("cowrie._version")              # 3.1.5 binding: never usable
    modules = {"cowrie": package, "cowrie._version": version_module_with(value)}
    assert C.cowrie_version(importer(modules)) is None


@pytest.mark.parametrize("modules,error", [
    ({}, None),                                                             # Cowrie not importable
    ({"cowrie": cowrie_modules()["cowrie"]}, None),                         # _version missing; package holds a module
    ({"cowrie": types.ModuleType("cowrie")}, None),                         # no attribute at all
    ({"cowrie._version": types.ModuleType("cowrie._version")}, None),       # module without __version__
    (cowrie_modules(), RuntimeError("import failed")),                      # import raises
    ({"cowrie._version": module_whose_attribute_lookup_raises()}, None),    # attribute lookup raises
])
def test_t14_unavailable_version_gives_none(modules, error):
    assert C.cowrie_version(importer(modules, error)) is None


@pytest.mark.parametrize("modules,expected", [(cowrie_modules(), "3.1.5"), ({}, None),
                                              ({"cowrie": cowrie_modules()["cowrie"]}, None)])
def test_t14_health_info_is_json_serialisable_and_keeps_every_field(modules, expected):
    info = C.health_info(started_at=STARTED_AT, environ={}, import_module=importer(modules))
    assert tuple(info) == C.HEALTH_INFO_KEYS == (
        "extension_version", "template_set", "extension_commit", "base_image_digest", "cowrie_version",
        "started_at", "pinned_getcommand_sha256")
    assert all(v is None or type(v) is str for v in info.values())
    assert json.loads(C.encode_json(info)) == info
    assert info["cowrie_version"] == expected
    assert info == {"extension_version": "cdp-cowrie-ext-v2", "template_set": C.TEMPLATE_SET_VERSION,
                    "extension_commit": None, "base_image_digest": C.BASE_IMAGE_DIGEST, "cowrie_version": expected,
                    "started_at": STARTED_AT, "pinned_getcommand_sha256": C.PINNED_GETCOMMAND_SHA256}


def test_t14_health_info_reads_the_build_metadata_from_the_environment():
    env = {"CDP_EXTENSION_COMMIT": "abc1234", "CDP_BASE_IMAGE_DIGEST": "sha256:" + "0" * 64}
    info = C.health_info(started_at=STARTED_AT, environ=env, import_module=importer(cowrie_modules()))
    assert (info["extension_commit"], info["base_image_digest"], info["cowrie_version"]) == (
        "abc1234", "sha256:" + "0" * 64, "3.1.5")


def test_t14_plugin_start_builds_its_metadata_with_health_info():
    """The plugin needs Twisted and Cowrie, so here only its source is checked; the in-image trial test
    RealPluginHealthTests starts the real plugin and reads /health over HTTP."""
    import ast
    src = (ROOT / "cowrie" / "extension" / "cdpcontrol.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    start = next(fn for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == "Output"
                 for fn in cls.body if isinstance(fn, ast.FunctionDef) and fn.name == "start")
    calls = [ast.unparse(n.func) for n in ast.walk(start) if isinstance(n, ast.Call)]
    assert "core.health_info" in calls
    assert "__version__" not in src and "__import__" not in src
    state_call = next(n for n in ast.walk(start) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("ControlState"))
    info_kw = next(k for k in state_call.keywords if k.arg == "info")
    assert ast.unparse(info_kw.value) == "info"
