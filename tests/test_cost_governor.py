"""tests/test_cost_governor.py — tier decision logic (N-08).

Pure unit tests of the projection→tier policy: the projection may escalate at
most ONE tier above what ACTUAL month-to-date spend justifies (none at all in
the early-month window). No AWS calls.
"""

from __future__ import annotations

import importlib
from datetime import date, datetime, timezone

import pytest


@pytest.fixture(scope="module")
def gov():
    return importlib.import_module("operational.cost_governor_lambda")


@pytest.fixture(autouse=True)
def _pin_normal_thresholds(gov, monkeypatch):
    """Pin the production tier boundaries regardless of any temporary, calendar-
    based headroom (e.g. the June-2026 override in _active_thresholds, #169) so
    these tests validate the boundary POLICY deterministically year-round — not
    whichever month the suite happens to run in. The override itself is config,
    exercised live; here we lock the mapping the assertions below are written for.
    Without this the whole module false-fails during the override window and
    silently passes again afterward — exactly the kind of date-flaky test the
    black gate was masking until 2026-06-24.
    """
    monkeypatch.setattr(gov, "_active_thresholds", lambda: gov._TIER_THRESHOLDS)


@pytest.fixture(autouse=True)
def _pin_base_ceilings(gov, monkeypatch):
    """Same treatment for the calendar-scoped CEILING override
    (_TEMP_CEILING_WINDOW, October 2026). The assertions in this module are written
    against the $215/$252 base pair; without this pin every ceiling test in here
    false-fails for the duration of any raise window and silently passes again
    once it lapses. The window's own behaviour is tested explicitly below, with
    the clock injected rather than ambient.
    """
    # Stash the real implementation first — the window tests below need to call
    # the thing this fixture is pinning away.
    monkeypatch.setattr(gov, "_REAL_ACTIVE_CEILINGS", gov._active_ceilings, raising=False)
    monkeypatch.setattr(gov, "_active_ceilings", lambda: (gov.MONTHLY_CEILING, gov.SURGE_CEILING_USD))


# ── _tier_for: threshold mapping ─────────────────────────────────────────────
# The dollar thresholds (55/65/73) are calibrated against the ORIGINAL $75
# reference ceiling (_THRESHOLD_REFERENCE_CEILING) and scale as fixed fractions
# (≈73%/87%/97%) of whatever ceiling is in effect. These boundary tests pin the
# reference mapping (explicit ceiling=75.0); the $215-base default (ADR-133
# amendment 2026-08-28, #2801) is pinned separately below.


@pytest.mark.parametrize(
    "projected,expected",
    [
        (0, 0),
        (54.99, 0),
        (55, 1),
        (64.99, 1),
        (65, 2),
        (72.99, 2),
        (73, 3),
        (500, 3),
    ],
)
def test_tier_thresholds_at_reference_ceiling(gov, projected, expected):
    assert gov._tier_for(projected, ceiling=75.0) == expected


@pytest.mark.parametrize(
    "projected,expected",
    [
        (0, 0),
        (157.66, 0),  # under 55 × 215/75 = 157.67
        (157.67, 1),
        (186.33, 1),  # under 65 × 215/75 = 186.33
        (186.34, 2),
        (209.26, 2),  # under 73 × 215/75 = 209.27
        (209.27, 3),
        (500, 3),
    ],
)
def test_tier_thresholds_at_215_base_default(gov, projected, expected):
    """The current $215 base (ADR-133 amendment 2026-08-28, #2801) is the
    DEFAULT ceiling — the bands re-derive proportionally: boundaries
    $157.67 / $186.33 / $209.27."""
    assert gov.MONTHLY_CEILING == 215.0
    assert gov._tier_for(projected) == expected


# ── _decide_tier: actual-spend cap ───────────────────────────────────────────
# The incident tests below document $75-era events, so they pin the POLICY at
# the ceiling they happened under (explicit ceiling=75.0); the policy itself
# is ceiling-independent.


def test_n08_regression_projection_overshoot_capped_to_tier1(gov):
    """The 2026-06-05/06 incident: $28.86 actual, $157 projected, day 6.
    Old behavior: tier 3 (all AI off). New: tier 1 (heaviest spender paused)."""
    assert gov._decide_tier(projected=157.0, mtd=28.86, elapsed_days=5.8, ceiling=75.0) == 1


def test_early_month_projection_fully_ignored(gov):
    """Day 2, front-loaded fixed charges: $15 actual → $233 projected.
    Inside EARLY_MONTH_DAYS the projection gets no benefit of the doubt."""
    assert gov._decide_tier(projected=233.0, mtd=15.56, elapsed_days=1.5, ceiling=75.0) == 0


def test_genuine_runaway_unlocks_higher_tiers(gov):
    """Real dollars unlock the harsh tiers: actual already past tier 2 ($65),
    projection past tier 3 → escalate the full way."""
    assert gov._decide_tier(projected=120.0, mtd=66.0, elapsed_days=20.0, ceiling=75.0) == 3


def test_actual_at_ceiling_is_tier3_regardless_of_projection(gov):
    assert gov._decide_tier(projected=74.0, mtd=74.0, elapsed_days=28.0, ceiling=75.0) == 3


def test_projection_below_actual_never_inflated_by_cap(gov):
    """min(), not max(): a calm projection with high-ish actual stays at the
    projection tier (late month, spend tapering)."""
    assert gov._decide_tier(projected=54.0, mtd=56.0, elapsed_days=29.0, ceiling=75.0) == 0


def test_post_pause_stuck_projection_de_escalates(gov):
    """Failure mode 2: AI paused, projection frozen high for weeks. Tier must
    track actual spend (+1), not the stale projection — so it recovers."""
    # mid-month, actual well under tier 1, projection still screaming tier 3
    assert gov._decide_tier(projected=150.0, mtd=40.0, elapsed_days=12.0, ceiling=75.0) == 1


def test_all_quiet_is_tier0(gov):
    assert gov._decide_tier(projected=30.0, mtd=10.0, elapsed_days=10.0) == 0


def test_2026_07_08_incident_still_tier1_at_85_base(gov):
    """The incident that motivated the $85 base raise (ADR-133 amendment):
    $79.27 projected from internal spend creep, low actual mtd, day 8. HONEST
    expectation: the raise did NOT clear tier 1 — $79.27 still exceeded the
    tier-2 boundary ($73.67 at $85), capped to 1 by actual spend. The bands
    degrade BEFORE the ceiling by design; the tier clears when the trailing
    burn rate decays, not when the ceiling moves.

    Pinned with an EXPLICIT ceiling=85.0: this is a historical record of a
    2026-07-08 incident, not a claim about today's ceiling. The base moved to
    $150 on 2026-08-18 (#2836) and the same projection is tier 0 there — which
    is the point of the second assertion, not an accident of the default."""
    assert gov._decide_tier(projected=79.27, mtd=25.0, elapsed_days=7.6, ceiling=85.0) == 1
    # It would have taken a projection under $62.33 (73% of $85) to reach tier 0.
    assert gov._decide_tier(projected=62.0, mtd=25.0, elapsed_days=7.6, ceiling=85.0) == 0
    # At today's $150 base the same incident projection sits below the $110
    # tier-1 band entirely.
    assert gov._decide_tier(projected=79.27, mtd=25.0, elapsed_days=7.6) == 0


# ── _project_month_end: BOTH AI + non-AI run-rates use a TRAILING window ────────


def test_projection_tracks_trailing_rate_not_lumpy_mtd(gov):
    """2026-06-15 incident: early-month one-time AI (reset + podcast) inflated the
    MTD total, but the trailing-7d AI rate is low. The projection must track the
    recent rate — the old MTD active-day average produced ~$115 and a needless
    tier-2 website-AI pause against a real ~$60 run-rate."""
    # mtd $57, trailing 7d: non_ai $7.5 + ai $6.72 → ~$2.03/day.
    projected = gov._project_month_end(mtd=57.0, elapsed_days=15.0, days_in_month=30, non_ai_recent=7.5, ai_recent=6.72, trailing_days=7.0)
    # ~$2.03/day × 15 remaining → ~$87 (honest), not ~$115.
    assert 80 < projected < 95


def test_projection_nonai_lump_not_extrapolated(gov):
    """Day-1 monthly fixed charges (Secrets/Route53/KMS) inflate MTD non-AI but
    are already banked in mtd. The trailing window has cleared the lump, so the
    new projection must come in BELOW what the old MTD-linear non-AI method gave."""
    # Mid-month: mtd $40 (non-AI MTD $25, lump-inflated → $1.67/day; the real
    # variable rate is ~$0.8/day = $5.6 over 7d). AI ~$1/day ($7 over 7d).
    new = gov._project_month_end(mtd=40.0, elapsed_days=15.0, days_in_month=30, non_ai_recent=5.6, ai_recent=7.0, trailing_days=7.0)
    # Old method: non-AI extrapolated from the lump-inflated MTD average.
    old = 40.0 + (25.0 / 15.0 + 7.0 / 7.0) * 15.0  # ≈ $80
    assert new < old - 10  # ~$67 vs ~$80 — the lump no longer re-projects


def test_projection_zero_remaining_equals_mtd(gov):
    """Last day of the month: nothing remaining → projection == already-spent."""
    assert (
        gov._project_month_end(mtd=62.0, elapsed_days=30.0, days_in_month=30, non_ai_recent=4.0, ai_recent=7.0, trailing_days=7.0) == 62.0
    )


def test_projection_short_trailing_window_is_finite(gov):
    """Early month the trailing window is sub-7d; the 0.5d floor must prevent a
    divide-by-tiny blow-up."""
    p = gov._project_month_end(mtd=10.0, elapsed_days=1.5, days_in_month=30, non_ai_recent=8.0, ai_recent=2.0, trailing_days=1.5)
    assert 0 < p < 1000


# ── _non_ai_daily_series: Bedrock must NOT leak into the non-AI total ─────────
# Regression for the 2026-06-17 double-count: Bedrock is billed under per-model
# service names ("Claude Haiku 4.5 (Amazon Bedrock Edition)"), so the old
# Not==["Amazon Bedrock"] filter matched nothing and Bedrock got counted twice
# (once in non-AI from CE, once in the token-based AI estimate).


class _FakeCE:
    def __init__(self, payload):
        self._payload = payload
        self.last_kwargs = None

    def get_cost_and_usage(self, **kwargs):
        self.last_kwargs = kwargs
        return self._payload


def test_non_ai_series_excludes_bedrock_edition_services(gov, monkeypatch):
    payload = {
        "ResultsByTime": [
            {
                "TimePeriod": {"Start": "2026-06-10", "End": "2026-06-11"},
                "Groups": [
                    {"Keys": ["Claude Haiku 4.5 (Amazon Bedrock Edition)"], "Metrics": {"UnblendedCost": {"Amount": "14.50"}}},
                    {"Keys": ["Claude Sonnet 4.6 (Amazon Bedrock Edition)"], "Metrics": {"UnblendedCost": {"Amount": "10.11"}}},
                    {"Keys": ["AmazonCloudWatch"], "Metrics": {"UnblendedCost": {"Amount": "5.68"}}},
                ],
            }
        ]
    }
    fake = _FakeCE(payload)
    monkeypatch.setattr(gov, "_ce", fake)
    series = gov._non_ai_daily_series(datetime(2026, 6, 1, tzinfo=timezone.utc), datetime(2026, 6, 18, tzinfo=timezone.utc))
    # Only the non-Bedrock service counts → 5.68, NOT 30.29 (which double-counts AI).
    assert series == [("2026-06-10", 5.68)]
    # No brittle exact-name CE filter anymore; we group by SERVICE and drop Bedrock in code.
    assert "Filter" not in fake.last_kwargs
    assert fake.last_kwargs.get("GroupBy")


# ── ADR-133 (#739): surge-mode ceiling — rule + isolation from spend creep ────
# The base ceiling floats to the surge ceiling when trailing 7-day unique visitors
# (traffic_digest_lambda's UniqueVisitors7d CloudWatch metric) cross the engage bar.
# Surge is a pure function of reader traffic — it must never be triggerable by spend
# alone. #3510: the bar is no longer the SURGE_UNIQUES_THRESHOLD constant; that is now
# only a FLOOR, and the live bar is derived per-run from the trailing weekly baseline.

# The real recorded weekly UniqueVisitors7d series, 2026-07-01 → 2026-09-05, as written
# into the ADR-133 2026-09-06 amendment. These are ground truth for the derivation tests
# below: the derived bar must sit ABOVE every one of them, which is the property the
# 900 constant lost when the baseline grew 3-4x and nothing carried the revisit.
DOCUMENTED_WEEKLY_UNIQUES = [972, 728, 803, 892, 973, 773, 838, 1011]


@pytest.mark.parametrize(
    "recent_uniques,expected_ceiling,expected_surge",
    [
        (0, 215.0, False),
        (899, 215.0, False),  # boundary: one under the floor
        (900, 252.0, True),  # boundary: exactly at the floor — crosses when no baseline is supplied
        (901, 252.0, True),
        (5000, 252.0, True),  # a genuine viral spike
        (None, 215.0, False),  # no signal yet (metric never emitted) → fails closed to the BASE
    ],
)
def test_effective_ceiling_rule(gov, recent_uniques, expected_ceiling, expected_surge):
    """With no derived bar passed, the floor is the bar — the pre-#3510 behaviour, kept
    so a baseline read failure degrades to the documented constant rather than to zero."""
    ceiling, surge_active = gov._effective_ceiling(recent_uniques)
    assert ceiling == expected_ceiling
    assert surge_active is expected_surge


def test_derived_threshold_exceeds_every_documented_baseline_reading(gov):
    """ADR-133's "revisit the threshold as the baseline traffic grows" clause, CARRIED.

    This assertion is the carrier the clause never had. If the weekly baseline grows
    again, the derived bar grows with it; if someone re-pins the bar to a constant, this
    test reds against the series the ADR itself records.
    """
    threshold, rule = gov.surge_threshold_from_baseline(DOCUMENTED_WEEKLY_UNIQUES)
    assert threshold > max(DOCUMENTED_WEEKLY_UNIQUES), (
        f"derived bar {threshold} is not above the highest recorded weekly reading "
        f"{max(DOCUMENTED_WEEKLY_UNIQUES)} — surge would still flip on the baseline's own noise"
    )
    # And specifically above the MEAN, which is where the retired constant sat.
    assert threshold > sum(DOCUMENTED_WEEKLY_UNIQUES) / len(DOCUMENTED_WEEKLY_UNIQUES)
    assert threshold >= gov.SURGE_UNIQUES_THRESHOLD, "the documented 900 is a floor, never a ceiling"
    # The derivation travels with the number — n, mean and SD in the rule string.
    for token in ("mean", "SD", "n=8", "floor 900"):
        assert token in rule, f"{token!r} missing from the rule string {rule!r}"


def test_the_retired_900_constant_would_have_flipped_on_the_real_series(gov):
    """The defect, stated as an assertion: five of the eight recorded weeks sit within
    ±15% of 900, and three of them are ABOVE it — which is how the SSM history got five
    edges in seven weeks. The derived bar classifies every one of them as normal."""
    threshold, _ = gov.surge_threshold_from_baseline(DOCUMENTED_WEEKLY_UNIQUES)
    over_old = [v for v in DOCUMENTED_WEEKLY_UNIQUES if v >= gov.SURGE_UNIQUES_THRESHOLD]
    assert len(over_old) >= 3, "the recorded series no longer straddles 900 — re-derive this test's premise"
    assert not [v for v in DOCUMENTED_WEEKLY_UNIQUES if v >= threshold], "a baseline week still engages surge"


def test_derived_threshold_falls_back_to_the_floor_when_the_baseline_is_too_thin(gov):
    """Two readings are not an SD. The floor stands and the rule SAYS which it used —
    a silently-derived bar from n=2 would be the same unstated number 900 became."""
    threshold, rule = gov.surge_threshold_from_baseline([100, 200])
    assert threshold == gov.SURGE_UNIQUES_THRESHOLD
    assert "floor" in rule and "n=2" in rule
    threshold, rule = gov.surge_threshold_from_baseline([])
    assert threshold == gov.SURGE_UNIQUES_THRESHOLD
    assert "n=0" in rule


def test_a_widening_baseline_raises_the_bar_with_it(gov):
    """The negative control for "is this actually derived": same mean, more spread."""
    tight, _ = gov.surge_threshold_from_baseline([1000, 1000, 1000, 1000, 1000, 1000])
    wide, _ = gov.surge_threshold_from_baseline([700, 1300, 700, 1300, 700, 1300])
    assert wide > tight, "the bar ignores the baseline's spread — it is not derived from variance"
    assert tight == max(gov.SURGE_UNIQUES_THRESHOLD, 1000), "a zero-variance baseline should sit at the mean (floored)"


@pytest.mark.parametrize(
    "recent,prev_surge,expected_surge",
    [
        (1187, False, False),  # one under the bar — no engage
        (1188, False, True),  # exactly at the bar — engage
        (1000, True, True),  # already surging, inside the 0.8x hold band — HOLD
        (951, True, True),  # just above 0.8 * 1188 = 950.4 — HOLD
        (950, True, False),  # below the hold band — disengage
        (1000, False, False),  # the same 1000 does NOT engage from the off state
    ],
)
def test_hysteresis_holds_through_the_noise_band(gov, recent, prev_surge, expected_surge):
    """Without hysteresis a series oscillating on the bar mints an unbounded run of
    edges — five in seven weeks, each an owner email and a 17% ceiling swing."""
    _, surge_active = gov._effective_ceiling(recent, 1188, prev_surge)
    assert surge_active is expected_surge


def test_hysteresis_cannot_engage_below_the_bar(gov):
    """The band is a HOLD, never an entry: the disengage ratio must not become a second,
    lower engage threshold when the previous state was off."""
    for recent in (960, 1000, 1100, 1187):
        _, surge_active = gov._effective_ceiling(recent, 1188, False)
        assert surge_active is False, f"{recent} engaged surge below the {1188} bar"


def test_surge_engages_only_on_traffic_never_on_spend(gov):
    """Constraint #3 (#739 scope): the ceiling stays at the $215 base when
    uniques are below threshold REGARDLESS of projection. A heavy, over-budget
    spend projection with organic (sub-threshold) traffic must not float it.

    #3510 retired the old `288 = "real recent baseline"` fixture used here: 288 was the
    2026-07-06 reading and the baseline has since tripled, so pinning it as ground truth
    was the same stale-number defect this issue is about. The figure below is the MEAN of
    the documented series, which is a fact about today's traffic.
    """
    organic = round(sum(DOCUMENTED_WEEKLY_UNIQUES) / len(DOCUMENTED_WEEKLY_UNIQUES))
    threshold, _ = gov.surge_threshold_from_baseline(DOCUMENTED_WEEKLY_UNIQUES)
    ceiling, surge_active = gov._effective_ceiling(organic, threshold, False)
    assert ceiling == 215.0
    assert surge_active is False
    # Feed that ceiling into _decide_tier with a way-over-budget projection —
    # the tier still escalates (spend enforcement is untouched), but the
    # CEILING itself never moved off the base because of the projection.
    tier = gov._decide_tier(projected=500.0, mtd=200.0, elapsed_days=20.0, ceiling=ceiling)
    assert tier == 3  # spend enforcement still works — this isn't a bypass
    assert ceiling == 215.0  # the ceiling that produced it was never surged


def test_tier_for_scales_proportionally_with_surge_ceiling(gov):
    """The tier BANDS (≈73%/87%/97% of ceiling) stay proportionally identical
    under the surge ceiling — only the dollar amounts that trip them move.
    Thresholds scale from the $75 REFERENCE calibration, not from the base."""
    ratio = 252.0 / 75.0  # ceiling / _THRESHOLD_REFERENCE_CEILING
    assert gov._tier_for(55 * ratio - 0.01, ceiling=252.0) == 0
    assert gov._tier_for(55 * ratio, ceiling=252.0) == 1
    assert gov._tier_for(65 * ratio, ceiling=252.0) == 2
    assert gov._tier_for(73 * ratio, ceiling=252.0) == 3
    # A projection over the hard-stop line at the $215 base gets ROOM once surge
    # mode is active — this is the entire point of the story: reader-driven AI
    # spend that would have hard-stopped now degrades gently instead.
    assert gov._tier_for(210.0) == 3  # $215 base: $210 is past the $209.27 hard stop
    assert gov._tier_for(210.0, ceiling=252.0) == 1  # $252 surge: same $210 is tier 1


# ── temporary raise window (_TEMP_CEILING_WINDOW) ────────────────────────────
# October 2026 is raised to $300/$352 for one month (#5135) and reverts on its own date (August 2026
# used the same window at $200/$235, #2381/#2734). These tests inject the date instead of reading the
# clock, so they assert the same thing in November 2026 as they did the day they were written.


def _clock_at(day):
    """Minimal datetime stand-in — _active_ceilings only calls .now(tz).date()."""

    class _Clock:
        @staticmethod
        def now(_tz=None):
            class _Now:
                @staticmethod
                def date():
                    return day

            return _Now()

    return _Clock


@pytest.mark.parametrize(
    "today,expected",
    [
        (date(2026, 9, 30), (215.0, 252.0)),  # day before the window opens — the permanent base pair
        (date(2026, 10, 1), (300.0, 352.0)),  # inclusive start
        (date(2026, 10, 18), (300.0, 352.0)),  # the day the October raise was decided (#5135)
        (date(2026, 10, 31), (300.0, 352.0)),  # last day inside
        (date(2026, 11, 1), (215.0, 252.0)),  # EXCLUSIVE end — reverts unattended to the $215 base
        (date(2027, 10, 15), (215.0, 252.0)),  # does not recur next October
    ],
)
def test_temp_ceiling_window_opens_and_self_reverts(gov, monkeypatch, today, expected):
    """The whole point of a dated window is that nobody has to remember it.
    November must revert with no deploy, no SSM flip, and no human in the loop."""
    monkeypatch.setattr(gov, "datetime", _clock_at(today))
    assert gov._REAL_ACTIVE_CEILINGS() == expected


def test_env_override_defeats_the_window(gov, monkeypatch):
    """An operator who explicitly sets MONTHLY_CEILING_USD takes full control.
    Without this, setting the env var mid-window would silently do nothing."""
    monkeypatch.setattr(gov, "_CEILING_ENV_OVERRIDE", True)
    monkeypatch.setattr(gov, "datetime", _clock_at(date(2026, 10, 18)))
    assert gov._REAL_ACTIVE_CEILINGS() == (gov.MONTHLY_CEILING, gov.SURGE_CEILING_USD)


def test_surge_never_lowers_the_ceiling(gov, monkeypatch):
    """Regression guard for the inversion found 2026-07-21: _effective_ceiling
    returned the surge ceiling unconditionally, so a base above SURGE_CEILING_USD
    made reader arrival TIGHTEN the guard — the exact opposite of what surge is
    for. Latent at any base over $100; would have gone live during the July
    window had the surge value not moved with the base."""
    monkeypatch.setattr(gov, "_active_ceilings", lambda: (115.0, 100.0))  # deliberately incoherent pair
    surged, active = gov._effective_ceiling(recent_uniques=5000)
    assert active is True
    assert surged == 115.0, "surge floored at the base — it may loosen the guard, never tighten it"
    base, active = gov._effective_ceiling(recent_uniques=0)
    assert (base, active) == (115.0, False)


def test_july_window_actually_reaches_tier_1(gov, monkeypatch):
    """The reason $115 and not $110: bands are fractions of the ceiling, so the
    live 2026-07-21 projection ($96.09) had to land under 86.7% to un-pause
    reader narratives. $110 leaves it at 87.4% — still tier 2, no change bought."""
    assert gov._tier_for(96.09, ceiling=110.0) == 2  # the number that would have done nothing
    assert gov._tier_for(96.09, ceiling=115.0) == 1  # the number chosen
    assert gov._tier_for(96.09, ceiling=85.0) == 3  # where it stood before


def test_decide_tier_default_ceiling_is_the_base(gov):
    """The runtime-resolved default (`ceiling=None` → MONTHLY_CEILING) makes
    every pre-existing 3-arg call site behave exactly like an explicit call at
    today's base.

    This assertion used to hardcode `ceiling=85.0` — the base at the time it was
    written — and then kept passing through the $150 amendment by COINCIDENCE
    (the same projection happened to land on tier 1 under both ceilings). It
    stopped agreeing at $215, which is how the staleness surfaced. It now
    derives the comparison ceiling from the constant it is actually claiming,
    and pins a DISCRIMINATING case so it cannot pass vacuously: a ceiling that
    differs must produce a different tier for this projection, or the `ceiling`
    argument is not being read at all."""
    args = dict(projected=157.0, mtd=28.86, elapsed_days=5.8)
    assert gov._decide_tier(**args) == gov._decide_tier(**args, ceiling=gov.MONTHLY_CEILING)
    # must-fail arm: $157 is tier 0 at the $215 base (band $157.67) and tier 1
    # at $150 (band $110, capped by actual mtd). If these ever agree, the
    # sentinel is not resolving and the test above is vacuous.
    assert gov._decide_tier(**args) != gov._decide_tier(**args, ceiling=150.0)


# ── _tier_crossing_forecast: the #2381 crossing-date visibility ──────────────


def test_tier_crossing_forecast_the_2381_fixture(gov):
    """The live 2026-08-09 read that produced the August amendment: mtd $32.51,
    projected $121.79, ~$3.9/day at the $85 base. The projection pins tier 3,
    so every band is actual-mtd-bound: tier 1 today (the +1 cap always allows
    it), tier 2 when actual crosses the tier-1 band, tier 3 a band later —
    the verifier's own derivation, now published instead of re-derived."""
    now = datetime(2026, 8, 9, 12, tzinfo=timezone.utc)
    f = gov._tier_crossing_forecast(32.51, 121.79, 3.9, now, ceiling=85.0)
    assert f["1"] == "2026-08-09"
    assert f["2"] == "2026-08-17"  # (62.33 - 32.51) / 3.9 → first closed-over day
    assert f["3"] == "2026-08-20"  # (73.67 - 32.51) / 3.9


def test_tier_crossing_forecast_projection_blocks_a_tier(gov):
    """A projection under a band Nones that tier outright — the projection arm
    of _decide_tier's min() would never let it engage this month."""
    now = datetime(2026, 8, 9, 12, tzinfo=timezone.utc)
    f = gov._tier_crossing_forecast(10.0, 64.0, 2.0, now, ceiling=85.0)  # projected tier 1 only
    assert f["1"] == "2026-08-09"
    assert f["2"] is None and f["3"] is None


def test_tier_crossing_forecast_month_end_bounds_it(gov):
    """A crossing past the month's last day is None: the month (and the whole
    month-to-date estimate) rolls over before it happens."""
    now = datetime(2026, 8, 28, 12, tzinfo=timezone.utc)
    f = gov._tier_crossing_forecast(30.0, 90.0, 1.0, now, ceiling=85.0)
    assert f["1"] == "2026-08-28"
    assert f["2"] is None and f["3"] is None  # 30+ days out at $1/day — August ends first


def test_tier_crossing_forecast_is_total(gov):
    """Display-only payload: zero burn forecasts nothing it can't know, and
    garbage input returns the all-None shape rather than raising into the
    breakdown write."""
    now = datetime(2026, 8, 9, 12, tzinfo=timezone.utc)
    assert gov._tier_crossing_forecast(10.0, 121.0, 0.0, now, ceiling=85.0) == {
        "1": "2026-08-09",
        "2": None,
        "3": None,
    }
    assert gov._tier_crossing_forecast(None, None, None, None) == {"1": None, "2": None, "3": None}


# ── _surge_reading_and_baseline: reads the traffic digest's CloudWatch metric ────


class _FakeCW:
    def __init__(self, datapoints):
        self._datapoints = datapoints

    def get_metric_statistics(self, **kwargs):
        assert kwargs["Namespace"] == "LifePlatform/Traffic"
        assert kwargs["MetricName"] == "UniqueVisitors7d"
        return {"Datapoints": self._datapoints}


def test_surge_reading_is_the_latest_datapoint(gov, monkeypatch):
    points = [
        {"Timestamp": datetime(2026, 6, 29, tzinfo=timezone.utc), "Maximum": 165},
        {"Timestamp": datetime(2026, 7, 6, tzinfo=timezone.utc), "Maximum": 288},
    ]
    monkeypatch.setattr(gov, "_cw", _FakeCW(points))
    # #5936: the older point is the baseline; the reading under test is not in it.
    assert gov._surge_reading_and_baseline(datetime(2026, 7, 8, tzinfo=timezone.utc)) == (288, [165])


def test_surge_reading_no_datapoints_returns_none(gov, monkeypatch):
    monkeypatch.setattr(gov, "_cw", _FakeCW([]))
    assert gov._surge_reading_and_baseline(datetime(2026, 7, 8, tzinfo=timezone.utc)) == (None, [])


def test_surge_reading_read_failure_returns_none(gov, monkeypatch):
    class _BrokenCW:
        def get_metric_statistics(self, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(gov, "_cw", _BrokenCW())
    assert gov._surge_reading_and_baseline(datetime(2026, 7, 8, tzinfo=timezone.utc)) == (None, [])


# ── #1998: _alert_surge must format from the ACTIVE ceiling pair ────────────
# _alert_surge predates _TEMP_CEILING_WINDOW and formatted every dollar figure
# from the bare MONTHLY_CEILING/SURGE_CEILING_USD module constants — correct
# out-of-window, wrong for the duration of any dated temp-ceiling raise (the
# handler's real enforcement math goes through _active_ceilings()/
# _effective_ceiling(), so a surge during a raised window would email "$85 ->
# $100" while the guard was actually enforcing $115 -> $135). This freezes the
# clock inside the July-2026 window and checks the emailed pair directly —
# the test_budget_guard_ladder lockstep pattern, applied to the surge alert.


class _FakeSNS:
    def __init__(self):
        self.calls = []

    def publish(self, **kwargs):
        self.calls.append(kwargs)


def test_alert_surge_engage_uses_active_ceilings_in_temp_window(gov, monkeypatch):
    # The autouse _pin_base_ceilings fixture pins _active_ceilings to the base
    # pair for every OTHER test in this module; undo that here so _alert_surge
    # sees the real, date-scoped resolution this test is about.
    monkeypatch.setattr(gov, "_active_ceilings", gov._REAL_ACTIVE_CEILINGS)
    monkeypatch.setattr(gov, "datetime", _clock_at(date(2026, 10, 18)))  # inside the $300/$352 window
    fake_sns = _FakeSNS()
    monkeypatch.setattr(gov, "_sns", fake_sns)

    gov._alert_surge(active=True, recent_uniques=950, mtd=90.0, projected=120.0)

    assert len(fake_sns.calls) == 1
    subj = fake_sns.calls[0]["Subject"]
    body = fake_sns.calls[0]["Message"]
    assert "$300" in subj and "$352" in subj, f"subject must carry the ACTIVE pair, not the base constants: {subj!r}"
    assert "$300" in body and "$352" in body, f"body must carry the ACTIVE pair, not the base constants: {body!r}"
    assert "$215" not in subj and "$252" not in subj, f"subject must not fall back to the out-of-window base pair: {subj!r}"


def test_alert_surge_disengage_uses_active_ceilings_in_temp_window(gov, monkeypatch):
    monkeypatch.setattr(gov, "_active_ceilings", gov._REAL_ACTIVE_CEILINGS)
    monkeypatch.setattr(gov, "datetime", _clock_at(date(2026, 10, 18)))
    fake_sns = _FakeSNS()
    monkeypatch.setattr(gov, "_sns", fake_sns)

    gov._alert_surge(active=False, recent_uniques=850, mtd=90.0, projected=100.0)

    assert len(fake_sns.calls) == 1
    subj = fake_sns.calls[0]["Subject"]
    body = fake_sns.calls[0]["Message"]
    assert "$300" in subj, f"subject must revert to the ACTIVE base ($300 in this window), not $215: {subj!r}"
    assert "$352" in body and "$300" in body, f"body must name the ACTIVE pair reverted from/to: {body!r}"


def test_alert_surge_out_of_window_still_uses_the_default_base(gov, monkeypatch):
    """Outside any temp window, _active_ceilings() resolves to the bare
    MONTHLY_CEILING/SURGE_CEILING_USD constants anyway, so the alert copy is
    unchanged there — this pins that the fix didn't just hardcode the window."""
    monkeypatch.setattr(gov, "_active_ceilings", gov._REAL_ACTIVE_CEILINGS)
    monkeypatch.setattr(gov, "datetime", _clock_at(date(2026, 9, 1)))  # well outside the window
    fake_sns = _FakeSNS()
    monkeypatch.setattr(gov, "_sns", fake_sns)

    gov._alert_surge(active=True, recent_uniques=950, mtd=50.0, projected=80.0)

    subj = fake_sns.calls[0]["Subject"]
    assert "$215" in subj and "$252" in subj, f"outside any window the alert should use the base pair: {subj!r}"


# ── #2116: the TokenAlarmGenesisWindowActive gauge ───────────────────────────
# `_emit_token_alarm_window_gauge` is the "periodic gauge metric... from
# existing machinery, no new cron" the story's acceptance criteria call for —
# it rides cost_governor's existing 8h cron. `cdk/stacks/monitoring_stack.py`'s
# composite alarm reads this gauge to decide whether a platform-total token
# breach routes urgent or digest; these tests pin the PUBLISHER side only
# (pure — no CDK/AWS involved) since the composite-alarm wiring itself is
# covered by tests/test_urgent_alarm_routing.py + a local `cdk synth`.


class _RecordingCW:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kwargs):
        self.calls.append(kwargs)


def test_emit_token_alarm_window_gauge_publishes_1_inside_window(gov, monkeypatch):
    monkeypatch.setattr(gov, "is_within_token_alarm_window", lambda check_date=None: True)
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)

    gov._emit_token_alarm_window_gauge()

    assert len(fake_cw.calls) == 1
    call = fake_cw.calls[0]
    assert call["Namespace"] == "LifePlatform/AI"
    assert call["MetricData"] == [{"MetricName": "TokenAlarmGenesisWindowActive", "Value": 1, "Unit": "None"}]


def test_emit_token_alarm_window_gauge_publishes_0_outside_window(gov, monkeypatch):
    monkeypatch.setattr(gov, "is_within_token_alarm_window", lambda check_date=None: False)
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)

    gov._emit_token_alarm_window_gauge()

    assert fake_cw.calls[0]["MetricData"] == [{"MetricName": "TokenAlarmGenesisWindowActive", "Value": 0, "Unit": "None"}]


def test_emit_token_alarm_window_gauge_never_raises_on_put_failure(gov, monkeypatch):
    """A CloudWatch outage must not fail the governor's real job (budget-tier
    enforcement) — mirrors _emit_metrics' own try/except."""

    class _BrokenCW:
        def put_metric_data(self, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(gov, "is_within_token_alarm_window", lambda check_date=None: True)
    monkeypatch.setattr(gov, "_cw", _BrokenCW())

    gov._emit_token_alarm_window_gauge()  # must not raise


# ── #2883 box 2: CostMetricDriftRatio scope fix ──────────────────────────────
# The published 2.44x drift ratio was `mtd / self_reported_mtd` where
# `mtd = non_ai + ai` (the WHOLE AWS bill, with `ai` carrying the deliberate
# _AI_SAFETY_BUFFER pad) but `self_reported_mtd` is AI-only and unbuffered.
# docs/audits/AI_COST_DRIFT_ATTRIBUTION_2026-08-18.md decomposed the live
# $65.49 gap: $39.62 (60.5%) was the non_ai scope mismatch, $9.29 (14.2%) was
# the buffer, and only ~$11-17 (25.3%) was genuine self-report undercount —
# the real ratio is ~1.3-1.4x, not 2.44x. This test pins the live sample's
# numbers from the audit doc (non_ai=$39.62 ai=$71.19 self_reported=$45.32)
# and asserts the published ratio reflects AI-only-vs-AI-only, unbuffered on
# both sides — it fails against the old `mtd / self_reported_mtd` form (which
# would publish ~2.445) and passes against the fixed form (~1.366).


def test_cost_metric_drift_ratio_compares_ai_only_not_whole_bill_2883(gov, monkeypatch):
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)
    # The sample is dated 2026-08-18, when the buffer was 1.15 over LIST price. #6409 moved
    # the 10% profile premium into the price and restated the buffer as the margin alone, so
    # the sample is replayed under the buffer it was taken with.
    monkeypatch.setattr(gov, "_AI_SAFETY_BUFFER", gov._AI_BUFFER_OVER_LIST_PRICE)

    non_ai = 39.62
    ai = 71.19  # buffered (as returned by _ai_cost — already × _AI_SAFETY_BUFFER)
    mtd = non_ai + ai  # 110.81, the whole-bill figure AuthoritativeCostMTD publishes
    self_reported_mtd = 45.32

    gov._emit_metrics(mtd, projected=120.0, tier=1, self_reported_mtd=self_reported_mtd, ai=ai)

    published = {d["MetricName"]: d["Value"] for d in fake_cw.calls[0]["MetricData"]}

    # AuthoritativeCostMTD keeps meaning the whole padded bill — box 2 changes
    # only what the ratio divides, not this metric's scope.
    assert published["AuthoritativeCostMTD"] == mtd

    # The old scope-mismatched ratio (mtd / self_reported_mtd) would be ~2.445 —
    # assert the published ratio is NOT that number, and IS the AI-only,
    # unbuffered comparison the audit calls for (~1.366).
    old_scope_mismatched_ratio = mtd / self_reported_mtd
    assert old_scope_mismatched_ratio == pytest.approx(2.445, abs=0.01)  # sanity: matches the audit doc's headline
    assert published["CostMetricDriftRatio"] != pytest.approx(old_scope_mismatched_ratio, abs=0.01)

    expected_ratio = (ai / gov._AI_SAFETY_BUFFER) / self_reported_mtd
    assert published["CostMetricDriftRatio"] == pytest.approx(expected_ratio, abs=1e-9)
    assert published["CostMetricDriftRatio"] == pytest.approx(1.366, abs=0.01)


def test_cost_metric_drift_ratio_skipped_when_no_self_reported_data(gov, monkeypatch):
    """Unchanged behavior: with no self-reported datapoints at all, no ratio is
    published (avoids a division by zero / a misleading infinite drift)."""
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)

    gov._emit_metrics(110.81, projected=120.0, tier=1, self_reported_mtd=0.0, ai=71.19)

    names = {d["MetricName"] for d in fake_cw.calls[0]["MetricData"]}
    assert "CostMetricDriftRatio" not in names


# ── #2883 box 3: the governor's own log warns at the SAME bar the alarm uses ──
# The old log threshold was 1.5 — above the 1.15 acceptance bar — so the
# governor's log stayed quiet through a breaching 1.37 while the CloudWatch
# alarm (cost-metric-drift-sustained, monitoring_stack.py) would have been
# counting toward ALARM. One bar, everywhere: DRIFT_RATIO_BAR.


class _RecordingLogger:
    def __init__(self):
        self.warnings = []

    def warning(self, msg, *a, **k):
        self.warnings.append(msg)

    def info(self, msg, *a, **k):
        pass

    def debug(self, msg, *a, **k):
        pass


def test_drift_warning_fires_at_the_acceptance_bar_not_at_1_5(gov, monkeypatch):
    """A ratio of ~1.37 (the live 2026-08-19 residual) is a breach of the 1.15
    bar and must WARN — under the old 1.5 threshold it was silent."""
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)
    rec = _RecordingLogger()
    monkeypatch.setattr(gov, "logger", rec)
    monkeypatch.setattr(gov, "_AI_SAFETY_BUFFER", gov._AI_BUFFER_OVER_LIST_PRICE)  # the dated sample's buffer (#6409)

    ai = 71.19  # buffered; unbuffered 61.90 → ratio 61.90/45.32 ≈ 1.366 (> 1.15, < 1.5)
    gov._emit_metrics(110.81, projected=120.0, tier=1, self_reported_mtd=45.32, ai=ai)

    drift_warns = [w for w in rec.warnings if "CostMetricDrift" in w]
    assert drift_warns, "a 1.37 ratio breaches the 1.15 bar and must warn (#2883 box 3)"
    assert f"{gov.DRIFT_RATIO_BAR}" in drift_warns[0], "the warning should name the bar it measured against"


def test_drift_warning_silent_below_the_bar(gov, monkeypatch):
    """Below the bar (the #2883 target state) the governor logs no drift warning."""
    fake_cw = _RecordingCW()
    monkeypatch.setattr(gov, "_cw", fake_cw)
    rec = _RecordingLogger()
    monkeypatch.setattr(gov, "logger", rec)
    monkeypatch.setattr(gov, "_AI_SAFETY_BUFFER", gov._AI_BUFFER_OVER_LIST_PRICE)  # the dated sample's buffer (#6409)

    # unbuffered 61.90 vs self-reported 56.00 → ratio ≈ 1.105 < 1.15
    gov._emit_metrics(110.81, projected=120.0, tier=1, self_reported_mtd=56.00, ai=71.19)

    assert not [w for w in rec.warnings if "CostMetricDrift" in w]
    # the ratio itself is still published — the bar gates the WARNING, never the metric
    names = {d["MetricName"] for d in fake_cw.calls[0]["MetricData"]}
    assert "CostMetricDriftRatio" in names


def test_drift_bar_is_the_issue_2883_acceptance_bar(gov):
    """< 1.15 is #2883's acceptance line; a silent change here must be deliberate.
    (tests/test_cost_drift_alarm_2883.py separately pins the CloudWatch alarm's
    threshold to this same constant by AST.)"""
    assert gov.DRIFT_RATIO_BAR == 1.15


# ── #3510: the surge-flip signal ─────────────────────────────────────────────
# "Two flips in a month is itself an alarm" is the issue's own Outcome. There is no
# CloudWatch metric ALARM resource: the governor already holds PutMetricData,
# GetMetricStatistics and the alerts topic, so the flip count is emitted as a series,
# read back as a trailing-30d sum, and published as an owner notice on the edge that
# reaches the bar. These tests pin all three halves and the fail-quiet behaviour.


class _FlipCW:
    """Records put_metric_data and answers the SurgeFlip series query."""

    def __init__(self, flip_sums=(), raise_on_get=False):
        self.puts = []
        self._flip_sums = list(flip_sums)
        self._raise_on_get = raise_on_get

    def put_metric_data(self, **kwargs):
        self.puts.append(kwargs)

    def get_metric_statistics(self, **kwargs):
        if self._raise_on_get:
            raise RuntimeError("boom")
        assert kwargs["MetricName"] == "SurgeFlip"
        assert kwargs["Statistics"] == ["Sum"]
        return {"Datapoints": [{"Timestamp": datetime(2026, 9, 1, tzinfo=timezone.utc), "Sum": s} for s in self._flip_sums]}


def test_surge_flips_30d_sums_the_edge_series(gov, monkeypatch):
    monkeypatch.setattr(gov, "_cw", _FlipCW(flip_sums=[1.0, 1.0, 1.0]))
    assert gov._surge_flips_30d(datetime(2026, 9, 6, tzinfo=timezone.utc)) == 3


def test_surge_flips_30d_read_failure_is_none_not_zero(gov, monkeypatch):
    """An unmeasured flip count must never render as a calm zero — that is the
    'absence read as success' shape, on the one number that says the bar is mis-set."""
    monkeypatch.setattr(gov, "_cw", _FlipCW(raise_on_get=True))
    assert gov._surge_flips_30d(datetime(2026, 9, 6, tzinfo=timezone.utc)) is None


def test_emit_surge_flip_publishes_one_datapoint(gov, monkeypatch):
    fake = _FlipCW()
    monkeypatch.setattr(gov, "_cw", fake)
    gov._emit_surge_flip()
    assert fake.puts == [{"Namespace": "LifePlatform/Budget", "MetricData": [{"MetricName": "SurgeFlip", "Value": 1, "Unit": "Count"}]}]


def test_flip_gauge_publishes_the_count_and_skips_an_unknown_one(gov, monkeypatch):
    fake = _FlipCW()
    monkeypatch.setattr(gov, "_cw", fake)
    gov._emit_surge_flip_gauge(4)
    assert fake.puts[0]["MetricData"] == [{"MetricName": "SurgeFlips30d", "Value": 4.0, "Unit": "Count"}]
    gov._emit_surge_flip_gauge(None)
    assert len(fake.puts) == 1, "an unknown flip count was published as a number"


def test_flapping_alert_names_the_count_the_bar_and_the_derivation(gov, monkeypatch):
    fake_sns = _FakeSNS()
    monkeypatch.setattr(gov, "_sns", fake_sns)
    threshold, rule = gov.surge_threshold_from_baseline(DOCUMENTED_WEEKLY_UNIQUES)
    gov._alert_surge_flapping(3, threshold, rule, 1011)
    assert len(fake_sns.calls) == 1
    subj, body = fake_sns.calls[0]["Subject"], fake_sns.calls[0]["Message"]
    assert "3 flips" in subj
    assert str(threshold) in body and "mean" in body and "SD" in body, body
    assert "1011" in body


def test_flapping_alert_never_raises_on_publish_failure(gov, monkeypatch):
    class _BrokenSNS:
        def publish(self, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(gov, "_sns", _BrokenSNS())
    gov._alert_surge_flapping(2, 1188, "rule", 1200)  # must not raise


def test_alert_surge_quotes_the_derived_bar_not_the_floor(gov, monkeypatch):
    """The #1998 lesson applied to the threshold: an alert that quotes the module
    constant emails a number the governor did not decide on."""
    monkeypatch.setattr(gov, "_active_ceilings", gov._REAL_ACTIVE_CEILINGS)
    fake_sns = _FakeSNS()
    monkeypatch.setattr(gov, "_sns", fake_sns)
    gov._alert_surge(active=True, recent_uniques=1300, mtd=50.0, projected=80.0, threshold=1188, rule="mean 873.8 + 3*SD 104.4 = 1188")
    body = fake_sns.calls[0]["Message"]
    assert "1188" in body and "mean 873.8" in body, body
    assert "(900)" not in body, f"the alert quoted the floor constant as the bar: {body!r}"


def test_surge_baseline_is_the_prior_series_oldest_first(gov, monkeypatch):
    points = [
        {"Timestamp": datetime(2026, 8, 31, tzinfo=timezone.utc), "Maximum": 1011},
        {"Timestamp": datetime(2026, 7, 1, tzinfo=timezone.utc), "Maximum": 972},
        {"Timestamp": datetime(2026, 8, 1, tzinfo=timezone.utc), "Maximum": 973},
    ]
    monkeypatch.setattr(gov, "_cw", _FakeCW(points))
    # #5936: 1011 is the reading under test (inside the 14-day lookback), so the baseline
    # is the readings BEFORE it — never the reading itself.
    assert gov._surge_reading_and_baseline(datetime(2026, 9, 6, tzinfo=timezone.utc)) == (1011, [972, 973])


def test_surge_baseline_read_failure_is_empty(gov, monkeypatch):
    class _BrokenCW:
        def get_metric_statistics(self, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(gov, "_cw", _BrokenCW())
    assert gov._surge_reading_and_baseline(datetime(2026, 9, 6, tzinfo=timezone.utc)) == (None, [])
    # …and the empty series degrades to the documented floor, with the reason stated.
    threshold, rule = gov.surge_threshold_from_baseline([])
    assert threshold == gov.SURGE_UNIQUES_THRESHOLD and "floor" in rule


# ── #5821 (owner ruling 2026-11-15): a tier change below the hard cutoff is a digest line ──
# Only the ADR-125 tier-3 hard stop still emails on the alerts topic; tiers 1-2 and every
# step down to a tier below 3 become one line in the daily LP digest (common.ops_digest).


class _FailingDigestSNS(_FakeSNS):
    """The governor role before its DigestLine grant deploys: the digest publish is denied."""

    def publish(self, **kwargs):
        if kwargs.get("TopicArn", "").endswith(":life-platform-alerts-digest"):
            raise RuntimeError("AuthorizationError: not authorized to perform sns:Publish")
        self.calls.append(kwargs)


def _topics(fake):
    return [c["TopicArn"].rsplit(":", 1)[1] for c in fake.calls]


def test_a_non_cutoff_tier_change_is_a_digest_line_not_an_email(gov, monkeypatch):
    """THE control: 0→1, 1→2 and 3→2 publish ONE digest line and nothing to the alerts topic."""
    import json as _json

    for prev, new in ((0, 1), (1, 2), (3, 2), (1, 0)):
        fake = _FakeSNS()
        monkeypatch.setattr(gov, "_sns", fake)
        gov._alert(prev, new, mtd=150.0, projected=190.0, ceiling=215.0)
        assert _topics(fake) == ["life-platform-alerts-digest"], f"{prev}→{new} reached {_topics(fake)}"
        line = _json.loads(fake.calls[0]["Message"])
        assert line["AlarmName"] == f"budget-tier: {'raised' if new > prev else 'lowered'} {prev}→{new}"
        assert gov._TIER_LABELS[new] in line["NewStateReason"] and "$215" in line["NewStateReason"]


def test_the_tier_3_hard_cutoff_still_emails_at_once(gov, monkeypatch):
    """The urgent case: entering tier 3 (brief data-only, AI CI gates paused) mails immediately."""
    for prev in (0, 1, 2):
        fake = _FakeSNS()
        monkeypatch.setattr(gov, "_sns", fake)
        gov._alert(prev, 3, mtd=210.0, projected=240.0, ceiling=215.0)
        assert _topics(fake) == ["life-platform-alerts"], f"{prev}→3 must page the alerts topic, got {_topics(fake)}"
        assert "🛑" in fake.calls[0]["Subject"]


def test_a_failed_digest_publish_falls_back_to_the_alerts_email(gov, monkeypatch):
    fake = _FailingDigestSNS()
    monkeypatch.setattr(gov, "_sns", fake)
    gov._alert(0, 1, mtd=50.0, projected=180.0, ceiling=215.0)
    assert _topics(fake) == ["life-platform-alerts"], "a denied digest publish lost the tier change"
