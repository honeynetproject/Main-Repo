"""Phase 11: Q-table persistence (D-104). Standard library only; runs in .venv."""
import json
import os

import pytest

from ai_core.observations.encoder import encoding_spec
from ai_core.rl import store as S
from ai_core.rl.actions import ACTIONS, ActionRegistry, ActionSpec, REGISTRY
from ai_core.rl.agent import LearningParams, QLearningAgent, QTable
from ai_core.rl.store import QTableCorruptError, QTableIncompatibleError, QTableMissingError

P = LearningParams(alpha=0.2, gamma=0.8, epsilon=0.05)


def trained_table():
    a = QLearningAgent(P, seed=3)
    for i in range(400):
        s = i % 144
        a.update(s, (i * 7) % 9, ((i % 5) - 2) * 0.37, (s * 5 + 1) % 144, i % 11 == 0)
    return a.table


def write_raw(path, payload, *, fix_checksum=True):
    if fix_checksum:
        payload = {**payload, "sha256": S.payload_sha256(payload)}
    path.write_text(json.dumps(payload))


def saved(tmp_path):
    p = tmp_path / "state" / "qtable.json"
    table = trained_table()
    S.save_qtable(p, table, P, created_at_utc="2026-11-16T00:00:00.000000Z")
    return p, table


# ---- save and reload ------------------------------------------------------------------------------

def test_save_and_reload_is_exact(tmp_path):
    p, table = saved(tmp_path)
    loaded = S.load_qtable(p)
    assert loaded.table == table                                    # values (exact floats) and visit counts
    assert loaded.table.values_copy() == table.values_copy()
    assert loaded.params == P and loaded.created_at_utc == "2026-11-16T00:00:00.000000Z"
    assert loaded.sha256 == json.loads(p.read_text())["sha256"]
    assert S.table_sha256(loaded.table, loaded.params) == S.table_sha256(table, P)


def test_file_stores_the_mappings_with_the_values(tmp_path):
    p, _ = saved(tmp_path)
    data = json.loads(p.read_text())
    assert set(data) == S._KEYS
    assert data["format"] == "cdp-qtable" and data["format_version"] == 1
    assert data["state_encoding"] == encoding_spec()
    assert data["actions"] == REGISTRY.snapshot()
    assert [a["action_id"] for a in data["actions"]["items"]] == list(range(9))
    assert data["params"] == {"alpha": 0.2, "gamma": 0.8, "epsilon": 0.05}
    assert len(data["q_values"]) == 144 and all(len(r) == 9 for r in data["q_values"])


def test_file_holds_no_session_text_or_secrets(tmp_path):
    p, _ = saved(tmp_path)
    text = p.read_text()
    # Only the fixed top-level fields exist (checked above); none of a session record's fields appear.
    for needle in ("password", "session_id", "full_session", "command_text", "src_ip", "source_ip", "username",
                   "raw_event", "raw_line"):
        assert needle not in text


def test_reload_into_an_agent_continues_identically(tmp_path):
    p, _ = saved(tmp_path)
    a = QLearningAgent(P, seed=11, table=S.load_qtable(p).table)
    b = QLearningAgent(P, seed=11, table=S.load_qtable(p).table)
    assert [a.select_action(s).action_id for s in range(144)] == [b.select_action(s).action_id for s in range(144)]


def test_default_path_uses_state_dir():
    assert str(S.default_qtable_path({})) == os.path.join("data", "app", "state", "qtable.json")
    assert str(S.default_qtable_path({"STATE_DIR": "/app/state"})) == "/app/state/qtable.json"


# ---- missing --------------------------------------------------------------------------------------

def test_missing_file(tmp_path):
    with pytest.raises(QTableMissingError):
        S.load_qtable(tmp_path / "nope.json")
    with pytest.raises(QTableMissingError):
        S.load_qtable(tmp_path)                    # a directory is not a table


def test_load_or_create_only_creates_when_missing_and_writes_nothing(tmp_path):
    p = tmp_path / "qtable.json"
    fresh = S.load_or_create(p, P)
    assert fresh.table == QTable() and fresh.params == P and not p.exists()
    p.write_text("{broken")
    with pytest.raises(QTableCorruptError):
        S.load_or_create(p, P)                     # never silently reinitialised
    assert p.read_text() == "{broken"


# ---- corrupt --------------------------------------------------------------------------------------

def _with_checksum(payload):
    return json.dumps({**payload, "sha256": S.payload_sha256(payload)}).encode()


def corrupt_bytes(name, good_text):
    """The file contents for one corruption case. Most keep a valid checksum, so the check that
    rejects them is the one named, not the checksum."""
    good = json.loads(good_text)
    q = [list(r) for r in good["q_values"]]
    first = json.dumps(q[0][0])
    return {
        "truncated": good_text[: len(good_text) // 2].encode(),
        "not json": b"this is not json",
        "empty": b"",
        "not an object": b"[1, 2, 3]",
        "non-ascii bytes": b"\xff\xfe{}",
        "wrong format": _with_checksum({**good, "format": "other"}),
        "checksum mismatch": json.dumps({**good, "q_values": [[9.0] * 9] + q[1:]}).encode(),
        "bad checksum type": json.dumps({**good, "sha256": 5}).encode(),
        "missing field": json.dumps({k: v for k, v in good.items() if k != "visit_counts"}).encode(),
        "extra field": _with_checksum({**good, "note": "x"}),
        "143 rows": _with_checksum({**good, "q_values": q[:143]}),
        "8 columns": _with_checksum({**good, "q_values": [r[:8] for r in q]}),
        "bool value": _with_checksum({**good, "q_values": [[True] + r[1:] for r in q]}),
        "string value": _with_checksum({**good, "q_values": [["0.1"] + r[1:] for r in q]}),
        "overflowing literal": good_text.replace(first, "1e400", 1).encode(),
        "NaN literal": good_text.replace(first, "NaN", 1).encode(),
        "negative visits": _with_checksum({**good, "visit_counts": [[-1] * 9] * 144}),
        "bad params": _with_checksum({**good, "params": {"alpha": 5, "gamma": 0.9, "epsilon": 0.1}}),
        "extra param": _with_checksum({**good, "params": {**good["params"], "lr": 1}}),
        "no created time": _with_checksum({**good, "created_at_utc": ""}),
    }[name]


CORRUPT = ["truncated", "not json", "empty", "not an object", "non-ascii bytes", "wrong format", "checksum mismatch",
           "bad checksum type", "missing field", "extra field", "143 rows", "8 columns", "bool value", "string value",
           "overflowing literal", "NaN literal", "negative visits", "bad params", "extra param", "no created time"]


@pytest.mark.parametrize("name", CORRUPT)
def test_corrupted_files_are_rejected_and_left_untouched(tmp_path, name):
    p, _ = saved(tmp_path)
    p.write_bytes(corrupt_bytes(name, p.read_text()))
    before = p.read_bytes()
    with pytest.raises(QTableCorruptError):
        S.load_qtable(p)
    assert p.read_bytes() == before


def test_oversized_file_is_rejected(tmp_path, monkeypatch):
    p, _ = saved(tmp_path)
    monkeypatch.setattr(S, "MAX_FILE_BYTES", 100)
    with pytest.raises(QTableCorruptError, match="too large"):
        S.load_qtable(p)


# ---- incompatible ---------------------------------------------------------------------------------

def test_incompatible_versions_and_mappings(tmp_path):
    p, _ = saved(tmp_path)
    good = json.loads(p.read_text())
    spec = encoding_spec()
    cases = {
        "format v2": {**good, "format_version": 2},
        "format v0": {**good, "format_version": 0},
        "encoding version": {**good, "state_encoding": {**spec, "version": "cdp-state-v2"}},
        "encoding order": {**good, "state_encoding": {**spec, "features": list(reversed(spec["features"]))}},
        "actions changed": {**good, "actions": {**good["actions"], "items": good["actions"]["items"][::-1]}},
        "registry version": {**good, "actions": {**good["actions"], "version": "cdp-actions-v0"}},
    }
    for name, payload in cases.items():
        write_raw(p, payload)
        with pytest.raises(QTableIncompatibleError):
            S.load_qtable(p)
        assert json.loads(p.read_text()) == {**payload, "sha256": S.payload_sha256(payload)}, name


def test_a_different_registry_is_incompatible(tmp_path):
    p, _ = saved(tmp_path)
    renamed = ActionRegistry(ACTIONS[:8] + (ActionSpec(8, "RENAMED", "x", "x", "set_profile", "PROFILE_G", "x"),))
    with pytest.raises(QTableIncompatibleError):
        S.load_qtable(p, registry=renamed)


# ---- safe writes ----------------------------------------------------------------------------------

def test_failed_replace_keeps_the_previous_file_and_leaves_no_temp(tmp_path, monkeypatch):
    p, table = saved(tmp_path)
    before = p.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(S.os, "replace", boom)
    with pytest.raises(OSError):
        S.save_qtable(p, QTable(), P)
    assert p.read_bytes() == before
    assert sorted(x.name for x in p.parent.iterdir()) == ["qtable.json"]
    assert S.load_qtable(p).table == table


def test_failed_write_keeps_the_previous_file(tmp_path, monkeypatch):
    p, _ = saved(tmp_path)
    before = p.read_bytes()

    def boom(fd):
        raise OSError("io error")
    monkeypatch.setattr(S.os, "fsync", boom)
    with pytest.raises(OSError):
        S.save_qtable(p, QTable(), P)
    assert p.read_bytes() == before and sorted(x.name for x in p.parent.iterdir()) == ["qtable.json"]


def test_invalid_data_is_never_written(tmp_path):
    p, _ = saved(tmp_path)
    before = p.read_bytes()
    t = QTable()
    t._values[0][0] = float("nan")             # bypass validation to simulate a bug upstream
    with pytest.raises(ValueError):
        S.save_qtable(p, t, P)
    with pytest.raises(TypeError):
        S.save_qtable(p, "not a table", P)
    assert p.read_bytes() == before


def test_overwrite_replaces_atomically_and_keeps_created_time_when_given(tmp_path):
    p, _ = saved(tmp_path)
    created = S.load_qtable(p).created_at_utc
    S.save_qtable(p, QTable(), P, created_at_utc=created)
    loaded = S.load_qtable(p)
    assert loaded.table == QTable() and loaded.created_at_utc == created
