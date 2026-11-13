"""REAL-DATA checks behind the sealed TEST sample (D-083 as amended by D-087) that do NOT select it.

Routine test runs never compute the 100-session sealed sample. The selection itself is tested on synthetic
sessions at the full D-087 size in tests/unit/test_sealed_test.py; on the real dataset it is derived only by the
owner-authorized `sealed_test.py prepare` and re-derived by `sealed_test.py validate`.

Here the real dataset is used for two things only: (1) the split reconstruction that `draw` depends on, and (2)
aggregate stratum availability in the post-exclusion TEST pool, so D-087's quotas are shown feasible. Every
assertion compares counts or booleans, and the fixture's repr is redacted, so a failure cannot print a session id,
row number, command text or label. No file is written. SKIPS without the dataset, the saved split labels or the
D-076 session list.
"""
from collections import Counter, defaultdict

import pytest

pytest.importorskip("numpy")
pytest.importorskip("pyarrow")

from scripts.prefix_gt import gt  # noqa: E402
from scripts.prefix_gt import sealed_test as ST  # noqa: E402

HAVE = (gt.DATA / "raw/ssh_attacks.parquet").is_file() and (gt.DATA / "processed/test_labels.npy").is_file() \
    and ST.D076_SESSIONS.is_file()
pytestmark = pytest.mark.skipif(not HAVE, reason="dataset, saved split labels or D-076 session list absent")


class _Redacted:
    """Counts only; never prints its contents (a failing test shows fixture values)."""
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __repr__(self):
        return "<real-data aggregates (redacted)>"


@pytest.fixture(scope="module")
def real():
    ctx = ST.load_context()
    ds, split = ctx["ds"], ctx["split"]
    row_of = {s: i for i, s in enumerate(ds["session_id"])}
    test_rows = [int(r) for r in split["test"]]
    test_set = set(test_rows)
    d076_test = {row_of[s["session_id"]] for s in ctx["d076"] if s["split"] == "test"}
    d076_texts = {ST.full_text(ds, row_of[s["session_id"]]) for s in ctx["d076"]}
    train_camps = {gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in split["train"]}
    # the pool draw() samples from (same exclusions), WITHOUT running the selection
    by_text = {}
    for r in test_rows:
        if r in d076_test or not gt.eligible(ds, r)[0]:
            continue
        t = ST.full_text(ds, r)
        if t not in d076_texts and t not in by_text:
            by_text[t] = r
    strata = {"other": lambda l, n, u: "Other" in l, "harmless_only": lambda l, n, u: l == {"Harmless"},
              "harmless_with_attack": lambda l, n, u: "Harmless" in l and len(l) > 1,
              "min_short_1_4": lambda l, n, u: n <= 4, "min_long_26_200": lambda l, n, u: n >= 26,
              "min_unseen_campaign": lambda l, n, u: u}
    per_camp = defaultdict(Counter)
    impact = 0
    for r in by_text.values():
        cmds = gt.split_commands(ds["raw"][r])
        camp, labs, n = gt.campaign_key(cmds), set(ds["labels"][r]), len(gt.counted_positions(cmds))
        impact += "Impact" in labs
        for name, pred in strata.items():
            if pred(labs, n, camp not in train_camps):
                per_camp[name][camp] += 1
    cap = ST.SEALED["campaign_cap"]
    # most sessions one stratum could contribute under the campaign cap
    reachable = {name: sum(min(cap, c) for c in per_camp[name].values()) for name in strata}
    return _Redacted(saved_labels_match=dict(ctx["saved_labels_match"]),
                     d076_test_in_partition=len(d076_test & test_set), d076_test=len(d076_test),
                     pool_distinct_texts=len(by_text), impact_eligible=impact, reachable=reachable,
                     n_campaigns=len({gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in by_text.values()}))


def test_split_reconstruction_matches_the_saved_labels(real):
    assert all(real.saved_labels_match.values()) and len(real.saved_labels_match) == 3


def test_the_60_d076_test_sessions_are_in_the_test_partition(real):
    assert real.d076_test == 60 and real.d076_test_in_partition == 60


def test_the_pool_can_fill_100_sessions_under_the_campaign_cap(real):
    assert real.pool_distinct_texts >= ST.SEALED["per_split"]
    assert real.n_campaigns * ST.SEALED["campaign_cap"] >= ST.SEALED["per_split"]


@pytest.mark.parametrize("stratum", ["other", "harmless_only", "harmless_with_attack", "min_unseen_campaign"])
def test_rare_strata_are_reachable_which_the_d083_exclusion_had_made_impossible(real, stratum):
    """The guarantee D-087 was approved for (and the previous real-draw test asserted): no rare stratum is empty."""
    assert real.reachable[stratum] >= 1


KNOWN_SHORTFALL = pytest.mark.xfail(strict=True, reason=(
    "accepted D-087 shortfall (project owner, chat, 2026-11-13: 'Accept the shortfall'): under campaign cap 2 the real "
    "post-exclusion pool reaches fewer sessions than the quota (the remaining Other / Harmless-only sessions sit in very "
    "few campaigns). Quotas and cap unchanged; sealed_test.py fills what it can and reports the shortfall in "
    "SAMPLING_REPORT.md. strict: this turns into a failure if the pool ever reaches the quota"))


@pytest.mark.parametrize("stratum", [pytest.param("other", marks=KNOWN_SHORTFALL),
                                     pytest.param("harmless_only", marks=KNOWN_SHORTFALL),
                                     "harmless_with_attack", "min_short_1_4", "min_long_26_200",
                                     "min_unseen_campaign"])
def test_each_d087_quota_is_reachable_in_the_real_pool(real, stratum):
    """Upper bound per stratum under the campaign cap (sum over campaigns of min(cap, distinct texts))."""
    assert real.reachable[stratum] >= ST.SEALED["quotas"][stratum]
