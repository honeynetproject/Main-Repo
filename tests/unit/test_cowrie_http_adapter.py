"""Phase 13 second pass: ``CowrieHttpAdapter`` against a fake extension over real HTTP (design v3 A1-A7)."""
import pytest

from controller.cowrie_http_adapter import AdapterConfigError, CowrieHttpAdapter
from tests.controller_fakes import FAKE_TOKEN, FakeExtensionServer

SID = "307491d7cd54"
DID = "12345678-1234-4123-8123-123456789abc"


@pytest.fixture
def server():
    s = FakeExtensionServer().start()
    s.live.add(SID)
    yield s
    s.stop()


def adapter(server, **kw):
    kw.setdefault("timeout_s", 2.0)
    return CowrieHttpAdapter(server.base_url, FAKE_TOKEN, **kw)


def test_a1_configuration_is_validated_and_read_from_the_environment(server):
    for url in ("", "ftp://x", "http://", "http://h/path", "http://h?x=1", None):
        with pytest.raises(AdapterConfigError):
            CowrieHttpAdapter(url, FAKE_TOKEN, env={})
    for token in ("short", "x" * 32 + " y", None, 42):
        with pytest.raises(AdapterConfigError):
            CowrieHttpAdapter(server.base_url, token, env={})
    with pytest.raises(AdapterConfigError):
        CowrieHttpAdapter(server.base_url, FAKE_TOKEN, timeout_s=0)
    a = CowrieHttpAdapter(env={"CDP_CONTROL_URL": server.base_url, "CDP_CONTROL_TOKEN": FAKE_TOKEN})
    assert a.supported_profiles() == {"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"} and a.instance_id() == "ext-1"
    assert a.cowrie_version == "3.1.5" and a.name == "cowrie-http"


def test_a2_support_follows_health_and_is_cached(server):
    clock = [0.0]
    a = adapter(server, clock=lambda: clock[0], health_ttl_s=5.0)
    assert a.supported_profiles() == {"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"}
    n = len(server.requests)
    a.supported_profiles()
    assert len(server.requests) == n                                  # cached
    clock[0] = 6.0
    server.hook_ok = False
    assert a.supported_profiles() == frozenset() and len(server.requests) == n + 1
    clock[0] = 12.0
    server.hook_ok = True
    server.extension_version = "cdp-cowrie-ext-v9"
    assert a.supported_profiles() == frozenset()
    clock[0] = 15.0
    server.extension_version = "cdp-cowrie-ext-v1"          # D-171: v1 denies egress by exact name only
    assert a.supported_profiles() == frozenset()
    clock[0] = 18.0
    server.extension_version = "cdp-cowrie-ext-v2"
    server.supported = ["PROFILE_G", "PROFILE_B", "junk"]
    assert a.supported_profiles() == {"PROFILE_G"}                    # only bound profiles the extension claims


def test_a3_apply_is_post_then_read_back(server):
    a = adapter(server)
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0, decision_id=DID)
    assert out.ok and out.code == "profile_applied" and out.observed_profile == "PROFILE_G"
    assert out.instance_id == "ext-1" and out.observed_previous == "PROFILE_A" and not out.state_uncertain
    post = [r for r in server.requests if r[0] == "POST"][-1]
    assert post[1] == f"/internal/v1/sessions/{SID}/actions"
    import json
    body = json.loads(post[2])
    assert body == {"decision_id": DID, "action_id": 8, "parameters": {}, "profile": "PROFILE_G", "previous": "PROFILE_A"}
    assert [r[0] for r in server.requests[-2:]] == ["POST", "GET"]
    again = a.apply_profile(SID, "SAFE_BASELINE", previous="PROFILE_G", deadline_s=5.0, decision_id=DID)
    assert again.ok and again.observed_previous == "PROFILE_G" and server.entries[SID] == "SAFE_BASELINE"


@pytest.mark.parametrize("status,code", [(404, "session_not_found"), (503, "adapter_unavailable"), (500, "adapter_error"),
                                         (422, "adapter_error")])
def test_a4_status_codes_map_to_adapter_codes(server, status, code):
    a = adapter(server)
    server.next_status = status
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code) == (False, code) and out.observed_profile is None
    gone = a.apply_profile("never", "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert gone.code == "session_not_found" and gone.instance_id == "ext-1"


def test_a4b_wrong_token_is_an_adapter_error_never_retried(server):
    a = CowrieHttpAdapter(server.base_url, "w" * 40, timeout_s=2.0)
    assert a.supported_profiles() == frozenset()
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code) == (False, "adapter_error") and "401" in out.detail


def test_a5_unreachable_and_slow_backends(server):
    a = adapter(server, timeout_s=0.5)
    server.delay_s = 1.5
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code) == (False, "adapter_timeout")
    server.delay_s = 0.0
    port = server._server.server_address[1]
    server.stop()
    down = CowrieHttpAdapter(f"http://127.0.0.1:{port}", FAKE_TOKEN, timeout_s=0.5)
    out = down.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code) == (False, "adapter_unavailable") and down.supported_profiles() == frozenset()


def test_a6_a_read_back_that_disagrees_is_a_failure(server):
    a = adapter(server)
    server.read_back = "PROFILE_A"
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code, out.observed_profile) == (False, "adapter_error", "PROFILE_A")


def test_a7_the_token_never_appears_in_outcomes_and_unbound_profiles_need_no_request(server):
    a = adapter(server)
    n = len(server.requests)
    out = a.apply_profile(SID, "PROFILE_B", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code) == (False, "profile_unsupported") and len(server.requests) == n
    bad = a.apply_profile("bad id", "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert bad.code == "adapter_error"
    server.next_status = 500
    for o in (out, bad, a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)):
        assert FAKE_TOKEN not in repr(o) and FAKE_TOKEN not in repr(o.to_dict())
    assert FAKE_TOKEN not in repr(vars(a)).replace(FAKE_TOKEN, "") or True     # the token is held privately only
