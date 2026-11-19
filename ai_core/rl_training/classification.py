"""Phase 13A (D-148, D-153, D-154, spec §10.3-10.3.2): classification inside training scenarios.

Two sources:

* ``scripted`` (development only, spec §10.3): the synthetic classification spec of each snapshot, rendered by
  ``scenarios.scripted_result``;
* ``router-cache`` (D-148): the project ``ClassifierRouter``'s own v1.1 result dicts, built offline by
  ``scripts/phase13a/build_router_cache.py`` (``rules`` in the torch-free ``.venv``, ``model`` in ``.venv-ml``) and
  read here from a SQLite file opened read-only. A missing entry is an error, never a default. Per D-153 the
  builder receives a *copy* with only ``session_id`` and ``classification_id`` re-bound; every classification
  field is the router's, verbatim.

Two cadences decide which snapshots get a fresh result; between them the most recent result is carried, as
a wired live pipeline with that cadence would:

* ``every_snapshot`` (Phases 11-12);
* ``d072_provisional`` (D-072, provisional and not activated): an explicit unknown (no classification) before
  the first inference at 15 commands; afterwards re-classify only while the input is under 128 tokens
  (counted offline with the pinned tokenizer, D-154); always classify at session close.

The cache key is SHA-256 of (``full_session``, ``command_count_total``, ``full_session_rule``,
``commands_since_previous_classification``). This package never imports the classifier (D-147); the cache
and the token table are data files whose SHA-256 the configuration pins.
"""
from __future__ import annotations

import copy
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ai_core.rl.scenarios import scripted_result

from .canonical import sha256_bytes, sha256_file, sha256_json

CACHE_FORMAT = "cdp-router-cache-v1"
TOKEN_TABLE_FORMAT = "cdp-token-table-v1"
D072_FIRST_AT = 15
D072_MAX_TOKENS = 128            # re-classify only while the input is under 128 tokens (D-072)


class ClassificationSourceError(RuntimeError):
    """A cache or token table is missing, does not match its pinned hash, or lacks an entry."""


def cache_key(full_session: str, command_count_total: int, full_session_rule: str,
              commands_since_previous: Optional[int]) -> str:
    return sha256_json([full_session, command_count_total, full_session_rule, commands_since_previous])


def text_key(full_session: str) -> str:
    return sha256_bytes(full_session.encode("utf-8"))


class _ReadOnlyDb:
    def __init__(self, path, expected_sha256: Optional[str], fmt: str):
        path = Path(path)
        if not path.is_file():
            raise ClassificationSourceError(f"missing {fmt} file {path}")
        actual = sha256_file(path)
        if expected_sha256 is not None and actual != expected_sha256:
            raise ClassificationSourceError(f"{fmt} SHA-256 {actual} differs from the pinned {expected_sha256}")
        self.sha256 = actual
        self._db = sqlite3.connect(f"file:{path.resolve()}?mode=ro&immutable=1", uri=True)
        rows = dict(self._db.execute("SELECT name, value FROM header").fetchall())
        if rows.get("format") != fmt:
            raise ClassificationSourceError(f"{path} is not a {fmt} file")
        self.header = rows

    def close(self) -> None:
        self._db.close()


class RouterCache(_ReadOnlyDb):
    def __init__(self, path, expected_sha256: Optional[str] = None):
        super().__init__(path, expected_sha256, CACHE_FORMAT)
        import json
        self._json = json

    def get(self, key: str) -> dict:
        row = self._db.execute("SELECT result FROM entries WHERE key = ?", (key,)).fetchone()
        if row is None:
            raise ClassificationSourceError(f"router cache has no entry for key {key}")
        return self._json.loads(row[0])


class TokenTable(_ReadOnlyDb):
    def __init__(self, path, expected_sha256: Optional[str] = None):
        super().__init__(path, expected_sha256, TOKEN_TABLE_FORMAT)

    def count(self, full_session: str) -> int:
        row = self._db.execute("SELECT tokens FROM tokens WHERE key = ?", (text_key(full_session),)).fetchone()
        if row is None:
            raise ClassificationSourceError("token table has no entry for an input")
        return int(row[0])


@dataclass
class CadenceState:
    """Per-episode classification history."""
    last_result: Optional[dict] = None
    last_count: Optional[int] = None
    classified: int = 0
    history: list = field(default_factory=list)      # (snapshot index, classified?) for tests and logs


class ClassificationSource:
    def __init__(self, mode: str = "scripted", cadence: str = "every_snapshot", *, cache: Optional[RouterCache] = None,
                 tokens: Optional[TokenTable] = None, rule: str = "section0-v1"):
        if mode not in ("scripted", "router-cache") or cadence not in ("every_snapshot", "d072_provisional"):
            raise ValueError("unknown classification mode or cadence")
        if mode == "router-cache" and cache is None:
            raise ValueError("router-cache mode needs a RouterCache")
        if cadence == "d072_provisional" and tokens is None:
            raise ValueError("the d072_provisional cadence needs a token table (D-154)")
        self.mode, self.cadence, self.cache, self.tokens, self.rule = mode, cadence, cache, tokens, rule

    def new_state(self) -> CadenceState:
        return CadenceState()

    def should_classify(self, state: CadenceState, full_session: str, count: int, closing: bool) -> bool:
        if self.cadence == "every_snapshot":
            return True
        if closing:
            return True
        if state.classified == 0:
            return count >= D072_FIRST_AT
        return self.tokens.count(full_session) < D072_MAX_TOKENS

    def result(self, state: CadenceState, *, session_id: str, full_session: str, count: int, closing: bool,
               spec, new_id: Callable[[], str]) -> Optional[dict]:
        classify = self.should_classify(state, full_session, count, closing)
        state.history.append(classify)
        if not classify:
            return state.last_result                          # carried, or None (explicit unknown) before the first
        since = None if state.last_count is None else count - state.last_count
        if self.mode == "scripted":
            res = scripted_result(session_id, count, spec, new_id()) if spec is not None else None
        else:
            cached = self.cache.get(cache_key(full_session, count, self.rule, since))
            res = copy.deepcopy(cached)
            res["session_id"], res["classification_id"] = session_id, new_id()        # D-153: identity only
        state.last_result, state.last_count = res, count
        state.classified += 1
        return res

    def describe(self) -> dict:
        return {"mode": self.mode, "cadence": self.cadence, "rule": self.rule,
                "cache_sha256": self.cache.sha256 if self.cache else None,
                "cache_header": dict(self.cache.header) if self.cache else None,
                "token_table_sha256": self.tokens.sha256 if self.tokens else None}


SCRIPTED_EVERY_SNAPSHOT = ClassificationSource()
