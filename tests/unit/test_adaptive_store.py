"""Phase 11 v2: cdp-adaptive-qtable-v1 persistence, checkpoints, rollback, cdp-adaptive-bundle-v1 and the CLI
(AC11v2-4)."""
import hashlib
import json

import pytest

from ai_core.adaptive import cli
from ai_core.adaptive import store as ST
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig, canonical_json

PROV = {"commit": "abc1234", "persona_set": "cdp-personas-v2-draft", "seeds": "1,2,3", "episodes": 10}


def agent(updates=5, seed=0):
    a = AdaptiveAgent(AgentConfig(seed=seed))
    a.update(17, 3, 1.25, 300, {0, 2, 3}, terminal=False)
    a.update(300, 0, -0.5, None, None, terminal=True)
    a.updates = updates
    return a


def rewrite(path, mutate, rehash=True):
    doc = json.loads(path.read_text())
    mutate(doc)
    if rehash:
        body = {k: v for k, v in doc.items() if k != "payload_sha256"}
        doc["payload_sha256"] = hashlib.sha256(canonical_json(body)).hexdigest()
    path.write_text(json.dumps(doc))


# ---- table ---------------------------------------------------------------------------------------------------------

def test_round_trip(tmp_path):
    a = agent()
    doc = ST.save(a, tmp_path / "qtable.json")
    b = ST.load(tmp_path / "qtable.json", expected_config_sha256=a.config.sha256())
    assert (b.q, b.n, b.updates, b.config) == (a.q, a.n, a.updates, a.config)
    assert doc["format"] == "cdp-adaptive-qtable-v1" and doc["versions"] == {
        "state": "cdp-adaptive-state-v1", "actions": "cdp-actions-v2", "reward": "cdp-adaptive-reward-v2",
        "agent": "cdp-adaptive-agent-v1"}
    assert ST.save(b, tmp_path / "again.json") == doc                      # byte-stable content


def test_checksum_mismatch_is_refused(tmp_path):
    p = tmp_path / "qtable.json"
    ST.save(agent(), p)
    rewrite(p, lambda d: d["states"]["17"]["q"].__setitem__(3, 99.0), rehash=False)
    with pytest.raises(ST.CorruptError, match="payload_sha256"):
        ST.load(p)


@pytest.mark.parametrize("field,value", [("state", "cdp-adaptive-state-v0"), ("actions", "cdp-actions-v1"),
                                         ("reward", "cdp-reward-v1"), ("agent", "cdp-adaptive-agent-v2")])
def test_version_mismatch_is_refused(tmp_path, field, value):
    p = tmp_path / "qtable.json"
    ST.save(agent(), p)
    rewrite(p, lambda d: d["versions"].__setitem__(field, value))
    with pytest.raises(ST.IncompatibleError):
        ST.load(p)


@pytest.mark.parametrize("mutate", [
    lambda d: d["states"].__setitem__("540", {"q": [0.0] * 9, "n": [0] * 9}),
    lambda d: d["states"].__setitem__("007", {"q": [0.0] * 9, "n": [0] * 9}),
    lambda d: d["states"]["17"].__setitem__("q", [0.0] * 8),
    lambda d: d["states"]["17"].__setitem__("n", [-1] + [0] * 8),
    lambda d: d["states"]["17"].__setitem__("q", ["1"] + [0.0] * 8),
    lambda d: d["config"].__setitem__("gamma", 2.0),
    lambda d: d["config"].__setitem__("extra", 1),
    lambda d: d.__setitem__("config_sha256", "0" * 64),
    lambda d: d["counters"].__setitem__("updates", -1),
    lambda d: d.__setitem__("format", "cdp-qtable-v1"),
    lambda d: d.pop("counters"),
])
def test_malformed_tables_are_refused(tmp_path, mutate):
    p = tmp_path / "qtable.json"
    ST.save(agent(), p)
    rewrite(p, mutate)
    with pytest.raises(ST.StoreError):
        ST.load(p)


def test_not_json_and_pins(tmp_path):
    p = tmp_path / "qtable.json"
    p.write_text("{not json")
    with pytest.raises(ST.CorruptError):
        ST.load(p)
    a = agent()
    ST.save(a, p)
    assert ST.load(p, expected_file_sha256=ST.file_sha256(p)).updates == 5
    with pytest.raises(ST.IncompatibleError):
        ST.load(p, expected_file_sha256="0" * 64)
    with pytest.raises(ST.IncompatibleError):
        ST.load(p, expected_config_sha256=AgentConfig(gamma=0.5).sha256())


@pytest.mark.parametrize("crash_at", ["fsync", "replace"])
def test_a_crash_while_saving_keeps_the_previous_table(tmp_path, monkeypatch, crash_at):
    p = tmp_path / "qtable.json"
    ST.save(agent(updates=1), p)
    before = p.read_bytes()

    def boom(*a, **k):
        raise OSError("simulated crash")
    monkeypatch.setattr(ST.os, crash_at, boom)
    with pytest.raises(OSError):
        ST.save(agent(updates=2), p)
    monkeypatch.undo()
    assert p.read_bytes() == before and ST.load(p).updates == 1
    assert sorted(x.name for x in tmp_path.iterdir()) == ["qtable.json"]      # no temporary file left behind


# ---- checkpoints and rollback ----------------------------------------------------------------------------------------

def test_checkpoints_and_rollback(tmp_path):
    adir = tmp_path / "adaptive"
    cp = ST.checkpoint(agent(updates=3), adir)
    assert cp.parent == adir / "checkpoints" and cp.name.endswith(".json") and len(cp.stem.split("-")[1]) == 12
    ST.save(agent(updates=9), adir / "qtable.json")
    listed = ST.list_checkpoints(adir)
    assert [(c["name"], c["ok"], c["updates"]) for c in listed] == [(cp.name, True, 3)]
    rec = ST.rollback(adir, cp.name)
    assert ST.load(adir / "qtable.json").updates == 3 and rec["checkpoint"] == cp.name
    log = [json.loads(l) for l in (adir / "rollback.log").read_text().splitlines()]
    assert log == [rec] and rec["previous_file_sha256"] != rec["checkpoint_file_sha256"]


def test_rollback_refuses_while_the_writer_lock_is_held(tmp_path):
    adir = tmp_path / "adaptive"
    cp = ST.checkpoint(agent(updates=3), adir)
    ST.save(agent(updates=9), adir / "qtable.json")
    with ST.WriterLock(adir):
        with pytest.raises(ST.StoreError, match="writer lock"):
            ST.rollback(adir, cp.name)
    assert ST.load(adir / "qtable.json").updates == 9


def test_rollback_refuses_bad_names_and_corrupt_checkpoints(tmp_path):
    adir = tmp_path / "adaptive"
    ST.save(agent(updates=9), adir / "qtable.json")
    for bad in ("../qtable.json", "/etc/passwd", "x.txt"):
        with pytest.raises(ST.StoreError):
            ST.rollback(adir, bad)
    cp = ST.checkpoint(agent(updates=3), adir)
    rewrite(cp, lambda d: d["states"]["17"]["q"].__setitem__(0, 5.0), rehash=False)
    with pytest.raises(ST.CorruptError):
        ST.rollback(adir, cp.name)
    assert ST.load(adir / "qtable.json").updates == 9 and not (adir / "rollback.log").exists()
    assert ST.list_checkpoints(adir)[0]["ok"] is False


def test_checkpoint_cadence():
    a = AdaptiveAgent()
    assert not ST.checkpoint_due(a)
    a.updates = 200
    assert ST.checkpoint_due(a)
    a.updates = 201
    assert not ST.checkpoint_due(a)


# ---- bundles -------------------------------------------------------------------------------------------------------

def test_bundle_export_and_validate(tmp_path):
    ST.save(agent(), tmp_path / "qtable.json")
    m = ST.export_bundle(tmp_path / "qtable.json", tmp_path / "b", PROV)
    a, m2 = ST.validate_bundle(tmp_path / "b")
    assert m2 == m and m["format"] == "cdp-adaptive-bundle-v1" and m["provenance"] == PROV and a.updates == 5


@pytest.mark.parametrize("damage", ["table", "manifest_version", "manifest_sum", "provenance", "config"])
def test_bundle_validation_refuses_damage(tmp_path, damage):
    ST.save(agent(), tmp_path / "qtable.json")
    b = tmp_path / "b"
    ST.export_bundle(tmp_path / "qtable.json", b, PROV)
    m = json.loads((b / "manifest.json").read_text())
    if damage == "table":
        ST.save(agent(updates=6), b / "qtable.json")
    elif damage == "manifest_version":
        m["versions"]["state"] = "cdp-adaptive-state-v2"
    elif damage == "manifest_sum":
        m["sha256sums"]["qtable.json"] = "0" * 64
    elif damage == "provenance":
        del m["provenance"]["seeds"]
    else:
        m["configuration"]["gamma"] = 0.5
    (b / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ST.StoreError):
        ST.validate_bundle(b)


def test_bundle_export_refuses_a_non_empty_target_and_partial_provenance(tmp_path):
    ST.save(agent(), tmp_path / "qtable.json")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "x").write_text("x")
    with pytest.raises(ST.StoreError):
        ST.export_bundle(tmp_path / "qtable.json", tmp_path / "b", PROV)
    with pytest.raises(ST.StoreError):
        ST.export_bundle(tmp_path / "qtable.json", tmp_path / "c", {"commit": "x"})


# ---- CLI -----------------------------------------------------------------------------------------------------------

def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_cli_end_to_end(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    adir = tmp_path / "adaptive"
    code, out = run(capsys, "status")
    assert code == 0 and out["exists"] is False
    ST.save(agent(updates=9), adir / "qtable.json")
    cp = ST.checkpoint(agent(updates=3), adir)
    code, out = run(capsys, "status")
    assert code == 0 and out["updates"] == 9 and out["states_reached"] == 2 and out["visits"] == 2
    code, out = run(capsys, "checkpoints")
    assert [c["name"] for c in out["checkpoints"]] == [cp.name]
    code, out = run(capsys, "export", "--out", str(tmp_path / "bundle"), "--from", cp.name, "--commit", "abc",
                    "--persona-set", "p", "--seeds", "1", "--episodes", "4")
    assert code == 0 and out["exported"]["updates"] == 3
    code, out = run(capsys, "validate-bundle", str(tmp_path / "bundle"))
    assert code == 0 and out["valid"] is True
    code, out = run(capsys, "--state-dir", str(tmp_path), "rollback", "--to", cp.name)
    assert code == 0 and ST.load(adir / "qtable.json").updates == 3
    code, out = run(capsys, "rollback", "--to", "missing.json")
    assert code == 1 and out["ok"] is False
