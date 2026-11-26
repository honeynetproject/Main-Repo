"""Agent v2 (D-339): the table file cdp-adaptive-qtable-v2 — round trip, refusal in both directions between v1 and
v2, integrity and the exactly-once fields of Revision 3 §7.4."""
import hashlib
import json

import pytest

from ai_core.adaptive import agent as G
from ai_core.adaptive import agent_mc as M
from ai_core.adaptive import store
from ai_core.adaptive import store_mc as SM


def trained():
    a = M.AdaptiveAgentMC(M.AgentConfigMC(seed=4))
    a.apply_episode([(5, 3, 1.25), (9, 0, -0.5), (5, 3, 2.0)])
    return a


def rehash(doc):
    body = {k: v for k, v in doc.items() if k != "payload_sha256"}
    doc["payload_sha256"] = hashlib.sha256(G.canonical_json(body)).hexdigest()
    return doc


def test_round_trip_is_exact(tmp_path):
    a = trained()
    eids = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(3)]
    doc = SM.save(a, tmp_path / "t.json", eids, 7)
    b, applied, seq = SM.load(tmp_path / "t.json", expected_config_sha256=a.config.sha256(),
                             expected_file_sha256=store.file_sha256(tmp_path / "t.json"))
    assert (b.q, b.n, b.updates, b.config) == (a.q, a.n, a.updates, a.config)
    assert applied == eids and seq == 7 and doc["versions"]["agent"] == "cdp-adaptive-agent-v2"
    assert doc["format"] == "cdp-adaptive-qtable-v2" and "gamma" not in doc["config"]


def test_the_applied_tail_keeps_the_newest_4096():
    eids = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(5000)]
    doc = SM.to_document(trained(), eids)
    assert doc["applied_episodes"] == eids[-4096:]


def test_v1_and_v2_tables_refuse_each_other(tmp_path):
    with pytest.raises(store.CorruptError):
        store.from_document(SM.to_document(trained()))
    with pytest.raises(store.CorruptError):
        SM.from_document(store.to_document(G.AdaptiveAgent()))
    d = SM.to_document(trained())
    d["versions"] = {**d["versions"], "agent": G.AGENT_VERSION}
    with pytest.raises(store.IncompatibleError):
        SM.from_document(rehash(d))


@pytest.mark.parametrize("mutate,err", [
    (lambda d: d["states"]["5"]["q"].__setitem__(0, 9.0), store.CorruptError),          # checksum
    (lambda d: rehash({**d, "applied_episodes": ["xyz"]}), store.CorruptError),
    (lambda d: rehash({**d, "applied_episodes": ["a" * 64, "a" * 64]}), store.CorruptError),
    (lambda d: rehash({**d, "journal_seq": -1}), store.CorruptError),
    (lambda d: rehash({**d, "config": {**d["config"], "gamma": 0.9}}), store.CorruptError),
    (lambda d: rehash({**d, "config": {**d["config"], "seed": 99}}), store.CorruptError),   # config_sha256 mismatch
])
def test_malformed_documents_are_refused(mutate, err):
    d = SM.to_document(trained())
    d2 = mutate(d) or d
    with pytest.raises(err):
        SM.from_document(d2)


def test_a_pin_or_configuration_mismatch_is_refused(tmp_path):
    p = tmp_path / "t.json"
    SM.save(trained(), p)
    with pytest.raises(store.IncompatibleError):
        SM.load(p, expected_file_sha256="0" * 64)
    with pytest.raises(store.IncompatibleError):
        SM.load(p, expected_config_sha256=M.AgentConfigMC().sha256())
    assert json.loads(p.read_text())["journal_seq"] == 0
