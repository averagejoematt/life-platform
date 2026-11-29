"""
tools_benchmark.py — BENCH-1 cut-benchmarking & regain firewall (PRIVATE).

One view-dispatched tool, get_benchmark (Anika; matches get_health / get_nutrition,
protects the ≤80-tool SIMP-1 budget). Reads the precomputed weight_episodes /
training_reference sources (written weekly by the episode-detect Lambda) via
query_source — exactly like computed_metrics — plus a live pace comparison from recent
withings/strava at call time (Viktor: the live comparison is NOT precomputed).

Hard guardrails (board acceptance criteria):
  - Descriptive + correlational only (Henning): every numeric block carries confidence
    + n; no causal language; small-n ⇒ confidence "low".
  - Forward framing (Nathan): output strings never tally failures or render a regain
    count — surface the forward signal (walking is X vs the ~Y/wk that worked).
  - PRIVATE: nothing here may surface to Elena Voss or any public surface.

BENCH-1.3 — dispatcher + pace view (this commit).
BENCH-1.4 — episodes + maintenance views (next commit).
"""

from datetime import datetime, timedelta

from boto3.dynamodb.conditions import Key
from common.pacific_time import pacific_today  # #2817: THE Pacific frame — DATE#/day keys name Pacific calendar days
from health import weight_episode_fields  # #6407: how a stored episode may be shown

from mcp.core import decimal_to_float, get_profile, query_source

# The run gate is the training charter's `gated_movements.running.gate_lb` (#5090 retired the hand copy
# `RUN_GATE_LB`): zero runs logged above it in his own history. This view reads the WEIGHT half only;
# the whole gate (walking weeks, the strain hold, the on-ramp) is `training.run_onramp.gate_state`.
#
# Numeric-anchor disclosure ACCEPTED, dated 2026-08-23 (#3045, DIL-012 residual): the ~0.79x
# regain-asymmetry ratio below is a functional code constant in a public repo. The quantity it
# anchors — the owner's weight ballpark — is itself TIER_OWNER_PUBLISHED (ADR-155: weight is
# deliberately published daily on /api/vitals). Revisit trigger: weight ever leaves the published set.


def _run_gate_lb() -> float | None:
    from training.training_charter import charter_value

    v = charter_value("gated_movements.running.gate_lb")
    return float(v) if v is not None else None


# The chronic training-load window (#3711). Rates computed over a shorter span
# are arithmetic, not measurements — see band_reference.VOLUME_FLOOR_DAYS for
# the provenance of the 21-28d range.
_CHRONIC_WINDOW_DAYS = 28

TRAINING_REFERENCE_SOURCE = "training_reference"
WEIGHT_EPISODES_SOURCE = "weight_episodes"

_BENCHMARK_DISCLAIMER = (
    "For personal health tracking only. Not medical advice. Descriptive of Matthew's own "
    "n=1 history (correlational, not causal). Consult a qualified healthcare provider before "
    "making health decisions based on this data."
)


# ── precomputed-source reads (newest-in-range, like computed_metrics) ───────────


def _today() -> str:
    return pacific_today()


def _read_reference() -> dict:
    """Newest training_reference singleton, or {} if episode-detect hasn't run yet."""
    recs = query_source(TRAINING_REFERENCE_SOURCE, "2000-01-01", _today())
    if not recs:
        return {}
    return max(recs, key=lambda r: r.get("date") or r.get("sk", ""))


def _read_episodes() -> list:
    """All weight_episodes, oldest→newest."""
    recs = query_source(WEIGHT_EPISODES_SOURCE, "2000-01-01", _today())
    return sorted(recs, key=lambda r: r.get("date") or r.get("sk", ""))


# ── live helpers (computed at call time) ───────────────────────────────────────


def _campaign_start() -> str:
    """The current experiment genesis — the campaign this delta is measuring.

    Read from the constant that ships in every bundle and that every reset
    regenerates (#3671's lesson: never a second hand-maintained copy).
    """
    try:
        from common.constants import EXPERIMENT_START_DATE

        return str(EXPERIMENT_START_DATE)
    except Exception:  # noqa: BLE001 - fail soft to a 28-day frame
        return (datetime.strptime(_today(), "%Y-%m-%d") - timedelta(days=_CHRONIC_WINDOW_DAYS)).strftime("%Y-%m-%d")


def _weight_on_or_after(day: str):
    """First weigh-in on/after `day`, or None. The campaign's starting weight."""
    rows = [r for r in query_source("withings", day, _today(), include_pilot=True) if r.get("weight_lbs") is not None]
    pts = sorted(((r.get("date") or r.get("sk", "").replace("DATE#", ""))[:10], float(r["weight_lbs"])) for r in rows)
    return pts[0][1] if pts else None


def _band_for(weight: float) -> str:
    base = int(weight // 10) * 10
    return f"{base}-{base + 9}"


def _current_weight_and_rate(end_date: str, days: int = 28) -> tuple:
    """(current_weight, rate_lb_wk [positive=losing], n_weighins) — the rate is THE loss rate.

    The current weight is the latest weigh-in in the trailing `days` (cross-phase — weight is
    physiological, not experiment-scoped). The RATE is `mcp.shared_quantities.loss_rate`
    (#4068): 14 completed days, water weeks 1–2 excluded, least-squares. It was a 28-day
    cross-phase slope of its own, which on 09-22 read the pre-genesis weigh-ins and both
    water weeks and handed `rate_advocate` 4.52 lb/wk while the deficit critic read 2.99. A
    `provisional` rate (window span under 7 days) is returned as None here — the full record,
    reason included, is `_loss_rate_block(end_date)`."""
    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = [r for r in query_source("withings", start, end_date, include_pilot=True) if r.get("weight_lbs") is not None]
    pts = sorted(((r.get("date") or r.get("sk", "").replace("DATE#", ""))[:10], float(r["weight_lbs"])) for r in rows)
    if not pts:
        return None, None, 0
    block = _loss_rate_block(end_date, rows)
    rate = None if block.get("provisional") else block.get("rate_lb_wk")
    return pts[-1][1], rate, len(pts)


def _loss_rate_block(end_date: str, rows: list | None = None) -> dict:
    """THE loss rate with its window, n, span and provisional flag (`mcp.shared_quantities`).

    `rows` are the caller's Withings rows when it already read them (any window that covers
    the 14 days); otherwise the trailing 28 days are read here, cross-phase."""
    from mcp import shared_quantities

    try:
        if rows is None:
            start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=_CHRONIC_WINDOW_DAYS)).strftime("%Y-%m-%d")
            rows = query_source("withings", start, end_date)  # withings is RAW_TIMESERIES: derived = cross-phase
        return shared_quantities.loss_rate_from_rows(rows, shared_quantities.completed_end(end_date))
    except Exception as e:  # noqa: BLE001 — an unreadable rate is unknown, never 0
        return {"rate_lb_wk": None, "provisional": True, "reason": f"{type(e).__name__}: {e}"[:160]}


def _recent_walks_wk(end_date: str, days: int = 14) -> tuple:
    """(walks_per_week, n_strava_records) over the trailing window."""
    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = query_source("strava", start, end_date)
    walks = 0
    for it in rows:
        acts = it.get("activities") if isinstance(it.get("activities"), list) else [it]
        for a in acts:
            st = (a.get("sport_type") or a.get("type") or "").lower().replace(" ", "").replace("_", "")
            if st in ("walk", "hike", "walking", "hiking"):
                walks += 1
    return round(walks / (days / 7.0), 2), len(rows)


def _proven_rate_at(curve: list, weight: float):
    """Local proven loss rate (lb/wk) at the matched weight, from the proven_curve.

    Clamps the lookup into the curve's weight range so a current weight just ABOVE the
    curve's heaviest sample (the common case at re-entry — the curve is rounded to 1dp,
    so 305.44 fell just past a 305.4 max and returned None → 'unknown') still resolves
    to the nearest segment instead of failing."""
    pts = sorted(curve, key=lambda p: p.get("days_from_start", 0))
    if len(pts) < 2:
        return None
    weights = [p.get("weight", 0) for p in pts]
    w = min(max(weight, min(weights)), max(weights))  # clamp into [curve min, curve max]
    for a, b in zip(pts, pts[1:]):
        lo, hi = sorted([a.get("weight", 0), b.get("weight", 0)])
        dd = b.get("days_from_start", 0) - a.get("days_from_start", 0)
        if lo <= w <= hi and dd > 0:
            return round((b.get("cum_lost", 0) - a.get("cum_lost", 0)) / dd * 7.0, 2)
    return None


def _pace_label(rate, proven_rate) -> str:
    if rate is None or proven_rate is None or proven_rate == 0:
        return "unknown"
    if rate >= proven_rate * 1.1:
        return "ahead"
    if rate <= proven_rate * 0.9:
        return "behind"
    return "on"


# ── views ──────────────────────────────────────────────────────────────────────


def _benchmark_pace(args: dict) -> dict:
    """BENCH-1.3 — live pace vs the proven trajectory at the current weight. Forward-framed."""
    end_date = args.get("date") or _today()
    ref = _read_reference()
    if not ref:
        return {"view": "pace", "status": "no training reference yet — episode-detect has not run", "_disclaimer": _BENCHMARK_DISCLAIMER}

    current_weight, rate, n_w = _current_weight_and_rate(end_date)
    if current_weight is None:
        return {"view": "pace", "status": "no recent weight data", "_disclaimer": _BENCHMARK_DISCLAIMER}

    band = _band_for(current_weight)
    band_data = (ref.get("bands") or {}).get(band, {})
    walks_proven = band_data.get("walks_wk")
    proven_rate = _proven_rate_at(ref.get("proven_curve") or [], current_weight)
    walks_current, n_walk = _recent_walks_wk(end_date)
    walk_gap = round(walks_proven - walks_current, 2) if (walks_proven is not None and walks_current is not None) else None
    gate_lb = _run_gate_lb()
    run_gate_ok = None if gate_lb is None else current_weight <= gate_lb
    n_ref = ref.get("n_episodes_with_covariates")

    # Forward-framed signal (Nathan): no failure tally — only what works next.
    bits = []
    if walks_proven is not None:
        bits.append(f"Walking is {walks_current}/wk vs the ~{walks_proven}/wk that worked at this weight last time.")
    if run_gate_ok is None:
        bits.append("The run gate could not be read from the training charter.")
    elif not run_gate_ok:
        bits.append(
            f"Running stays parked until ~{gate_lb:g} lb (currently ~{round(current_weight)}); walking is the highest-leverage lever now."
        )
    else:
        bits.append(f"You're under the ~{gate_lb:g} lb run gate — the run/walk on-ramp opens once the walking weeks are met.")

    return {
        "view": "pace",
        "date": end_date,
        "current": {
            "current_weight": round(current_weight, 1),
            "current_rate_lb_wk": round(rate, 2) if rate is not None else None,
            "walks_wk_current": walks_current,
            "confidence": "low",
            "n": n_w,
        },
        "proven": {
            "band": band,
            "proven_rate_at_weight": proven_rate,
            "walks_wk_proven": walks_proven,
            "confidence": "low",
            "n": n_ref,
        },
        "pace_vs_proven": _pace_label(rate, proven_rate),
        "walks_wk_current": walks_current,
        "walks_wk_proven": walks_proven,
        "walk_gap": walk_gap,
        "run_gate_ok": run_gate_ok,
        "signal": " ".join(bits),
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }


def _benchmark_episodes(args: dict) -> dict:
    """BENCH-1.4 — the weight_episodes ledger + loss/regain rate asymmetry. Read-only
    from the precomputed source; descriptive + correlational, confidence/n surfaced."""
    episodes = _read_episodes()
    if not episodes:
        return {"view": "episodes", "status": "no episodes yet — episode-detect has not run", "_disclaimer": _BENCHMARK_DISCLAIMER}

    losses = [e for e in episodes if e.get("type") == "loss"]
    regains = [e for e in episodes if e.get("type") == "regain"]

    def _mean_rate(eps):
        rates = [e["rate_lb_wk"] for e in eps if e.get("rate_lb_wk") is not None]
        return round(sum(rates) / len(rates), 2) if rates else None

    mean_loss = _mean_rate(losses)
    mean_regain = _mean_rate(regains)
    ratio = round(mean_regain / mean_loss, 2) if (mean_loss and mean_regain) else None

    return {
        "view": "episodes",
        # #6407: rows go out through the one display rule — no `outcome`, no per-episode `confidence`, and the rise
        # under its real 200-day window, marked as part of the episode definition.
        "episodes": [weight_episode_fields.for_display(e) for e in episodes],
        "regain_note": weight_episode_fields.OUTCOME_QUALIFIER,
        "summary": {
            "n_loss": len(losses),
            "n_regain": len(regains),
            "mean_loss_rate_lb_wk": mean_loss,
            "mean_regain_rate_lb_wk": mean_regain,
            # asymmetry: weight returns ~0.79x as fast as it left — the slow post-cut
            # drift never happens. Surfaced as a number, not a render string.
            "regain_to_loss_ratio": ratio,
            "confidence": "low",
            "confidence_note": "a fixed label for a small descriptive set; " + weight_episode_fields.CONFIDENCE_QUALIFIER,
            "n": len(episodes),
        },
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }


def _gate_signals() -> dict:
    """Victor's entry gates — consult get_metabolic_adaptation + get_deficit_sustainability.
    Defensive: thin data returns {'error': ...}; we surface availability, never block hard."""
    out = {}
    try:
        from mcp.tools_nutrition import _get_metabolic_adaptation, tool_get_deficit_sustainability

        ds = tool_get_deficit_sustainability({"critics_model": False})
        out["deficit_sustainability"] = {"available": "error" not in ds, "note": ds.get("error")} if isinstance(ds, dict) else {}
        ma = _get_metabolic_adaptation({})
        out["metabolic_adaptation"] = {"available": "error" not in ma, "note": ma.get("error")} if isinstance(ma, dict) else {}
    except Exception as e:  # noqa: BLE001 — gates are advisory; never break the firewall view
        out["gate_error"] = str(e)
    return out


def _benchmark_maintenance(args: dict) -> dict:
    """BENCH-1.4 — the regain firewall. Only meaningful post-trough / near goal. Compares
    current rolling walk volume to the proven floor + the post-trough decay signature that
    preceded past dips. Support, never indictment (Nathan): forward signal, no failure tally."""
    end_date = args.get("date") or _today()
    ref = _read_reference()
    if not ref:
        return {
            "view": "maintenance",
            "status": "no training reference yet — episode-detect has not run",
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    current_weight, _rate, _n = _current_weight_and_rate(end_date)
    profile = get_profile()
    goal = profile.get("goal_weight_lbs")

    # Gate: the firewall activates near goal / post-trough. In the loss phase it just
    # points back to the walking engine (forward, supportive).
    near_goal = goal is not None and current_weight is not None and (current_weight - float(goal)) <= 25.0
    if not near_goal:
        return {
            "view": "maintenance",
            "applicable": False,
            "current_weight": round(current_weight, 1) if current_weight is not None else None,
            "goal_weight": float(goal) if goal is not None else None,
            "signal": "The maintenance firewall activates near goal weight — right now you're in the proven-loss phase. Keep the easy walking engine on (see view=pace).",
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    # Near goal: compare 4-week rolling walk volume to the proven floor + the post-trough
    # decay signature (the easy-volume level that easy-volume historically dropped toward).
    walks_current, _ = _recent_walks_wk(end_date, days=28)
    band = _band_for(current_weight)
    proven_floor = ((ref.get("bands") or {}).get(band, {}) or {}).get("walks_wk")
    eps = _read_episodes()
    pt = [
        e.get("post_trough_8wk", {}).get("walks_wk")
        for e in eps
        if e.get("type") == "loss" and isinstance(e.get("post_trough_8wk"), dict) and e["post_trough_8wk"].get("walks_wk") is not None
    ]
    post_trough_signature = round(sum(pt) / len(pt), 2) if pt else None
    firewall_ok = walks_current is not None and proven_floor is not None and walks_current >= proven_floor * 0.8

    bits = []
    if proven_floor is not None:
        bits.append(f"Easy walking is {walks_current}/wk; the proven floor at this weight is ~{proven_floor}/wk.")
    if post_trough_signature is not None:
        bits.append(
            f"The easy-volume dip toward ~{post_trough_signature}/wk is the pattern to stay ahead of — keep the walking on as the scale settles."
        )

    return {
        "view": "maintenance",
        "applicable": True,
        "date": end_date,
        "current_weight": round(current_weight, 1) if current_weight is not None else None,
        "walks_wk_current": walks_current,
        "proven_floor_walks_wk": proven_floor,
        "post_trough_signature_walks_wk": post_trough_signature,
        "firewall_ok": firewall_ok,
        "gates": _gate_signals(),
        "signal": " ".join(bits),
        "confidence": "low",
        "n": len(eps),
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }


def _recent_volume(end_date: str, days: int = 28) -> dict:
    """Trailing walking + lifting volume, in the same units the bands carry (#3710).

    28 days matches the chronic window the volume floor is derived from, so
    "now" and "then" are measured with the same denominator rather than one
    being a 14-day slice compared against a month.
    """
    from mcp import shared_quantities

    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    weeks = days / 7.0
    miles = 0.0
    bpm: list = []
    for it in query_source("strava", start, end_date):
        acts = it.get("activities") if isinstance(it.get("activities"), list) else [it]
        for a in acts:
            st = (a.get("sport_type") or a.get("type") or "").lower().replace(" ", "").replace("_", "")
            if st not in ("walk", "hike", "walking", "hiking"):
                continue
            miles += float(a.get("distance_miles") or 0.0)
            if a.get("average_heartrate"):
                bpm.append(float(a["average_heartrate"]))
    # #4068: the HOURS are THE walking definition (Strava UNION Hevy, de-duplicated in time,
    # completed days) — the same number plan_next_session and the nutrition critics carry. It
    # was Strava Walk/Hike moving time alone, which on 09-19 read 2.7x below plan_next_session.
    # Distance and bpm stay Strava-only: Hevy cardio blocks carry neither.
    layer = week = None
    try:
        layer = shared_quantities.walking_layer(end_date, days=days, read=query_source)
        week = shared_quantities.walking_layer(end_date, days=shared_quantities.WALK_WINDOW_DAYS, read=query_source)
    except Exception:  # noqa: BLE001 — unknown, never 0 hours
        pass
    return {
        "window_days": days,
        "walk_mi_wk": round(miles / weeks, 2),
        "walk_hr_wk": (layer or {}).get("hr_wk"),
        "walk_hr_wk_7d": (week or {}).get("total_hr"),
        "walk_hr_window": (layer or {}).get("window"),
        "walk_hr_definition": (layer or {}).get("definition"),
        "walk_bpm": round(sum(bpm) / len(bpm)) if bpm else None,
        "n_walk_bpm": len(bpm),
    }


def _ratio(now, then):
    """`now` as a fraction of `then`, or None when the comparison is undefined."""
    try:
        if then in (None, 0) or now is None:
            return None
        return round(float(now) / float(then), 2)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _benchmark_prescription(args: dict) -> dict:
    """What was he doing at a comparable bodyweight, and is it citable? (#3710)

    The join the night-before authoring path was missing. `get_benchmark` has
    been registered since BENCH-1 and NOTHING in the training path ever called
    it; the daily-debrief skill pulls 14 tools and not one carries a heart rate,
    which is why the coach hedged about target HR on 2026-09-07.

    Two tables, deliberately, and they are not interchangeable:
      proven_target  — from days inside a detected LOSS episode. The target.
      current_typical — from all history in the band he is in now. At his
                        current weight that IS the period he is trying to
                        escape, so it is the baseline, never the prescription.

    The gap between them is the useful number, and #3711 ranks it.
    """
    from training.band_reference import resolve_band

    end_date = args.get("date") or _today()
    ref = _read_reference()
    if not ref:
        return {
            "applicable": False,
            "reason": "episode-detect has not written a training_reference yet",
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    if int(ref.get("reference_schema") or 1) < 2:
        return {
            "applicable": False,
            "reason": (
                "training_reference is v1 (no proven_bands, no per-band n). This is a STALE "
                "REFERENCE, not a finding about his history — episode-detect needs redeploying "
                "and re-running before this view can answer."
            ),
            "reference_schema": int(ref.get("reference_schema") or 1),
            "derived_at": ref.get("derived_at"),
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    weight, rate, n_wi = _current_weight_and_rate(end_date)
    if weight is None:
        return {
            "applicable": False,
            "reason": "no recent weigh-in — cannot resolve a comparable period",
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    proven = resolve_band(weight, ref.get("proven_bands"))
    typical = resolve_band(weight, ref.get("bands"))
    now = _recent_volume(end_date)

    out: dict = {
        "applicable": True,
        "date": end_date,
        "current_weight": round(weight, 1),
        "current_rate_lb_wk": rate,
        # #4068: THE loss rate, with its window, n and provisional flag — `current_rate_lb_wk`
        # above is this block's rate, None while it is provisional.
        "loss_rate": _loss_rate_block(end_date),
        "n_weighins_28d": n_wi,
        "current_typical": None,
        "proven_target": None,
        # #3712 box 3 — the standing bet's volume target, which OVERRIDES the proven
        # number when it was derived from last week's grade.
        "committed_target": _committed_target(end_date),
        "now": now,
        "gap": {},
        # ADR-104 — stated on every output, not inferred from its absence.
        "intake_comparable": False,
        "intake_note": (
            "Training and activity only. There is NO nutrition data for the prior cut — "
            "MacroFactor begins 2025-11-24, seven months after it ended — so intake, the "
            "dominant lever in weight change, cannot be compared to what worked."
        ),
        "confidence": "low",
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }

    if typical:
        out["current_typical"] = {
            "band": typical["band"],
            "walk_mi_wk": typical.get("walk_mi_wk"),
            "walk_hr_wk": typical.get("walk_hr_wk"),
            "walk_bpm": typical.get("walk_bpm"),
            "sets_wk": typical.get("sets_wk"),
            "n_days": typical.get("n_days"),
            "window": typical.get("window"),
            "_role": "baseline — what he has typically done at this weight, NOT a target",
        }

    if not proven:
        out["proven_target"] = None
        out["signal"] = (
            f"No comparable period from a losing phase within reach of {round(weight, 1)} lb. "
            "Nothing to prescribe from — say so rather than substituting the current band."
        ) + _committed_target_line(out["committed_target"])
        return out

    ev = proven.get("evidence") or {}
    citable = bool(ev.get("volume_ok"))
    out["proven_target"] = {
        "band": proven["band"],
        "band_requested": proven["band_requested"],
        "band_distance_lb": proven["band_distance_lb"],
        "exact": proven["exact"],
        "widened_reason": proven.get("widened_reason"),
        "walk_mi_wk": proven.get("walk_mi_wk"),
        "walk_hr_wk": proven.get("walk_hr_wk"),
        "target_walk_bpm": proven.get("walk_bpm"),
        "sets_wk": proven.get("sets_wk"),
        "tonnage_lb_wk": proven.get("tonnage_lb_wk"),
        "top_kg_by_movement": proven.get("top_kg_by_movement"),
        "window": proven.get("window"),
        "cardio_hr_wk": proven.get("cardio_hr_wk"),
        "cycle_hr_wk": proven.get("cycle_hr_wk"),
        # #3717 — present only when the owner has attested to training that was
        # never captured. It is NEVER added to the measured figures above; a
        # renderer must show it as a separate, labelled line or not at all.
        "attested": proven.get("attested"),
        "measurement_is_a_floor": bool(proven.get("attested")),
        "n_days": proven.get("n_days"),
        "n_effective": ev.get("n_effective"),
        "n_weighins": proven.get("n_weighins"),
        "evidence_tier": ev.get("tier"),
        "volume_citable": citable,
        "rate_assertable": bool(ev.get("rate_ok")),
        "floor_provenance": ev.get("floor_provenance"),
        "_role": ("target" if citable else "descriptive only — below the volume evidence floor"),
    }
    out["confidence"] = ev.get("tier") or "low"
    out["gap"] = {
        "walk_mi_wk_ratio": _ratio(now["walk_mi_wk"], proven.get("walk_mi_wk")),
        "walk_hr_wk_ratio": _ratio(now["walk_hr_wk"], proven.get("walk_hr_wk")),
        "walk_mi_wk_delta": (
            round((proven.get("walk_mi_wk") or 0) - now["walk_mi_wk"], 2) if proven.get("walk_mi_wk") is not None else None
        ),
    }

    dist = proven["band_distance_lb"]
    where = "at this weight" if proven["exact"] else f"{dist} lb lighter"
    # #3756 — name which band it fell to and why, whenever the answer did not
    # come from the containing band.
    fell_to = ""
    if not proven["exact"]:
        reason = {
            "volume_floor": (
                f"the containing band ({proven['band_requested']}) doesn't clear the "
                f"{ev.get('volume_floor_days')}-day volume evidence floor"
            ),
            "insufficient_weighins": f"the containing band ({proven['band_requested']}) has too few weigh-ins to use",
            "no_data": f"there is no proven data in the containing band ({proven['band_requested']})",
        }.get(proven.get("widened_reason"), f"the containing band ({proven['band_requested']}) is not usable")
        fell_to = f"Fell to band {proven['band']} because {reason}. "
    if citable:
        out["signal"] = (
            f"{fell_to}Walking {where} ran {proven.get('walk_mi_wk')} mi/wk "
            f"({proven.get('walk_hr_wk')} hr/wk @ {proven.get('target_walk_bpm') or proven.get('walk_bpm')} bpm) "
            f"during a losing phase; the trailing 28d is {now['walk_mi_wk']} mi/wk."
        )
    else:
        out["signal"] = (
            f"The nearest losing-phase period is {proven['band']} ({where}), and it does not clear the "
            f"volume evidence floor — {ev.get('n_effective')} effective days against "
            f"{ev.get('volume_floor_days')}. Citable as description ({proven.get('walk_mi_wk')} mi/wk), "
            "not as a target."
        )
    out["signal"] += _committed_target_line(out["committed_target"])
    return out


def _committed_target(end_date: str) -> dict:
    """The volume the STANDING weekly bet is under, and the arithmetic that set it (#3712 box 3).

    WHY THIS IS ON THE PRESCRIPTION VIEW AND NOT ONLY ON view='forecast'. #3712's
    third box is "a missed forecast feeds the next prescription". Producer-side that
    is true — episode-detect prescribes `derive_adjustment`'s number — but the view
    the night-before authoring path actually reads (#3710) served `proven_target`
    alone, so the adjusted number was reachable only from a different view nobody in
    that path called. A derivation the planning surface cannot see is a derivation
    that gets re-authored freehand, which is the failure mode this issue exists to
    end.

    Fail-soft and read-only: an unreadable partition is reported as unreadable, never
    as "no committed target" — an absent bet and an unreadable one are different
    facts and only one of them licenses picking a number yourself (#3920's posture).
    """
    try:
        rows = _read_prescription_forecasts(end_date)
    except Exception as e:  # noqa: BLE001
        return {
            "available": False,
            "reason": f"the weekly forecast partition could not be read ({type(e).__name__}) — this is not a finding",
        }
    standing = [r for r in rows or [] if not r.get("resolved_at")]
    if not standing:
        return {
            "available": False,
            "reason": "no standing weekly forecast — episode-detect issues one every Sunday, so this is empty until its next run",
        }
    row = standing[-1]
    adj = row.get("adjustment_from_last_week") or {}
    src = row.get("target_source")
    return {
        "available": True,
        "target_week_start": row.get("target_week_start"),
        "target_week_end": row.get("target_week_end"),
        "cardio_hr_wk": row.get("prescribed_cardio_hr_wk"),
        "target_source": src,
        # None, not False, when the row predates the provenance stamp: unknown
        # provenance is not evidence the number was re-read from the band (ADR-104).
        "derived_from_last_grade": (src == "derived_from_last_grade") if src else None,
        "basis": adj.get("basis"),
        "derivation": adj.get("derivation"),
        "proven_cardio_hr_wk": row.get("proven_cardio_hr_wk"),
        "forecast_issued": bool(row.get("issued")),
        "expected_lb_wk": row.get("point_lb_wk"),
        "interval_lb_wk": ([row.get("lo_lb_wk"), row.get("hi_lb_wk")] if row.get("issued") else None),
        "confidence": row.get("confidence"),
        "n_weeks": row.get("n_weeks"),
        "declined_reason": row.get("declined_reason"),
        "_role": (
            "THE volume target for the coming week. It SUPERSEDES proven_target.cardio_hr_wk whenever "
            "target_source is 'derived_from_last_grade' — quote the derivation, never re-author the number."
        ),
    }


def _committed_target_line(ct: dict) -> str:
    """One sentence naming the committed volume, or nothing. Never invents a number."""
    if not (ct or {}).get("available"):
        return ""
    hrs = ct.get("cardio_hr_wk")
    if hrs is None:
        return f" The standing weekly forecast for the week ending {ct.get('target_week_end')} was DECLINED: {ct.get('declined_reason')}."
    if ct.get("derived_from_last_grade"):
        return (
            f" The week ending {ct.get('target_week_end')} is already committed to {hrs} cardio hr/wk, "
            f"DERIVED from last week's grade ({ct.get('basis')}) — use that number, not a fresh one."
        )
    return f" The week ending {ct.get('target_week_end')} is already committed to {hrs} cardio hr/wk (source: {ct.get('target_source')})."


def _campaign_day_n(curve: list, day_n: int):
    """The proven curve's cumulative loss at day N (linear between samples)."""
    pts = sorted(((int(float(p.get("days_from_start") or 0)), float(p.get("cum_lost") or 0.0)) for p in curve or []))
    if not pts:
        return None
    if day_n <= pts[0][0]:
        return pts[0][1]
    if day_n >= pts[-1][0]:
        return pts[-1][1]
    for (d0, c0), (d1, c1) in zip(pts, pts[1:]):
        if d0 <= day_n <= d1:
            if d1 == d0:
                return c1
            return round(c0 + (c1 - c0) * (day_n - d0) / (d1 - d0), 1)
    return None


def _benchmark_campaign(args: dict) -> dict:
    """Is this campaign tracking the one that worked — and WHICH lever explains it? (#3711)

    Reporting that weight is behind is not actionable. Ranking the levers by how
    far each sits below its proven value is: it turns "you are behind" into
    "walking is at 10% of the volume that worked, and it is the furthest-below
    lever." That ranking is the whole output.

    Windows shorter than the chronic window are labelled as artifacts rather
    than printed as rates — three days over 0.43 weeks reads as 4.67 lift
    days/wk, which is arithmetic, not a measurement.
    """
    from training.band_reference import resolve_band

    end_date = args.get("date") or _today()
    ref = _read_reference()
    if not ref:
        return {"applicable": False, "reason": "no training_reference yet", "_disclaimer": _BENCHMARK_DISCLAIMER}
    if int(ref.get("reference_schema") or 1) < 2:
        return {
            "applicable": False,
            "reason": "training_reference is v1 — a STALE REFERENCE, not a finding. Redeploy episode-detect.",
            "reference_schema": int(ref.get("reference_schema") or 1),
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    weight, rate, _ = _current_weight_and_rate(end_date)
    if weight is None:
        return {"applicable": False, "reason": "no recent weigh-in", "_disclaimer": _BENCHMARK_DISCLAIMER}

    genesis = args.get("since") or _campaign_start()
    day_n = (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(genesis, "%Y-%m-%d")).days
    window_days = max(1, day_n + 1)
    artifact = window_days < _CHRONIC_WINDOW_DAYS

    start_w = _weight_on_or_after(genesis)
    actual_lost = round(start_w - weight, 1) if start_w is not None else None
    proven_lost = _campaign_day_n(ref.get("proven_curve") or [], day_n)

    now = _recent_volume(end_date, days=min(window_days, _CHRONIC_WINDOW_DAYS))
    proven = resolve_band(weight, ref.get("proven_bands"))

    levers = []
    if proven:
        for key, label in (("walk_mi_wk", "walking distance"), ("walk_hr_wk", "walking time"), ("sets_wk", "lifting sets")):
            then = proven.get(key)
            mine = now.get(key)
            if mine is None or then in (None, 0):
                continue
            levers.append(
                {
                    "lever": label,
                    "field": key,
                    "now": mine,
                    "proven": then,
                    "ratio": _ratio(mine, then),
                    "shortfall": round(float(then) - float(mine), 2),
                }
            )
        levers.sort(key=lambda x: (x["ratio"] if x["ratio"] is not None else 99))

    ev = (proven or {}).get("evidence") or {}
    out = {
        "applicable": True,
        "date": end_date,
        "campaign_start": genesis,
        "day_n": day_n,
        "window_days": window_days,
        "rates_are_artifacts": artifact,
        "artifact_note": (
            f"The campaign is {window_days} day(s) old, shorter than the {_CHRONIC_WINDOW_DAYS}-day "
            "chronic window. Per-week figures here are arithmetic on a short window, not measurements."
            if artifact
            else None
        ),
        "current_weight": round(weight, 1),
        "lost_to_date_lb": actual_lost,
        "proven_lost_at_same_day_lb": proven_lost,
        "vs_proven_lb": (round(actual_lost - proven_lost, 1) if (actual_lost is not None and proven_lost is not None) else None),
        "reference_band": (proven or {}).get("band"),
        "reference_distance_lb": (proven or {}).get("band_distance_lb"),
        "reference_tier": ev.get("tier"),
        "levers_ranked": levers,
        "worst_lever": levers[0] if levers else None,
        "intake_comparable": False,
        "intake_note": (
            "Training and activity only — no nutrition data exists before 2025-11-24, so intake "
            "cannot be compared to the cut that worked."
        ),
        "confidence": ev.get("tier") or "low",
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }
    if artifact:
        # The ranking is arithmetic on a window shorter than the chronic one.
        # Printing a percentage here would state as a measurement the very thing
        # `rates_are_artifacts` exists to deny — the flag must govern the
        # headline, not sit beside a sentence that ignores it.
        out["worst_lever"] = None
        out["signal"] = (
            f"Day {day_n}. Too early to rank levers: the campaign is {window_days} day(s) old against a "
            f"{_CHRONIC_WINDOW_DAYS}-day chronic window, so per-week figures are arithmetic, not "
            "measurements. Volumes are listed for context only."
        )
    elif levers:
        w = levers[0]
        out["signal"] = (
            f"Day {day_n}. Furthest-below lever: {w['lever']} at {w['now']} vs {w['proven']} "
            f"({int((w['ratio'] or 0) * 100)}% of the comparable losing period, {out['reference_distance_lb']} lb away)."
        )
    else:
        out["signal"] = f"Day {day_n}. No comparable losing-phase period within reach of {round(weight, 1)} lb to rank against."
    return out


def _read_prescription_forecasts(end_date: str, lookback_days: int = 400) -> list:
    """Every PRESCRIPTION# row in the forecast partition, oldest→newest (#3712).

    `query_source` cannot serve this: it keys `sk BETWEEN DATE#lo AND DATE#hi~`, and
    the week's claim is deliberately NOT a DATE# row (see the sk-prefix note in
    episode_detect_lambda — the prefix is what keeps the daily forecast engine's
    resolver and its published coverage headline from swallowing a different model's
    forecasts). The upper bound runs past `end_date` because the OPEN row's target
    week is in the future by construction.
    """
    from mcp.core import USER_PREFIX, table

    lo = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    hi = (datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=21)).strftime("%Y-%m-%d")
    kwargs = {
        "KeyConditionExpression": Key("pk").eq(f"{USER_PREFIX}forecast") & Key("sk").between(f"PRESCRIPTION#{lo}", f"PRESCRIPTION#{hi}~"),
    }
    items: list = []
    while True:
        r = table.query(**kwargs)
        items.extend(r.get("Items", []))
        if "LastEvaluatedKey" not in r:
            break
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    rows = decimal_to_float(items)
    return sorted(rows, key=lambda x: str(x.get("target_week_end") or ""))


def _read_prescription_resolutions(end_date: str, lookback_days: int = 400) -> list:
    """The graded rows from the SHARED CALIB# ledger (#3712).

    Read from the calibration partition rather than from the forecast rows on
    purpose: the calibration ledger is the platform's cross-phase graded record and
    survives a reset, so the track record answers "is the coaching working" across
    campaigns rather than only within the current one. `track_record` filters on the
    model id, because this partition also holds the daily engine's resolutions.
    """
    from mcp.core import USER_PREFIX, table

    lo = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    kwargs = {
        "KeyConditionExpression": Key("pk").eq(f"{USER_PREFIX}calibration") & Key("sk").between(f"CALIB#{lo}", f"CALIB#{end_date}~"),
    }
    items: list = []
    while True:
        r = table.query(**kwargs)
        items.extend(r.get("Items", []))
        if "LastEvaluatedKey" not in r:
            break
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    return decimal_to_float(items)


def _benchmark_forecast(args: dict) -> dict:
    """Is the weekly plan committing to a number, and is it getting them right? (#3712)

    Three things in one read, because they are one question:
      open       — the claim the current week is under, with its interval and n
      last_grade — how the week that just closed actually came out
      adjustment — what the miss changed about next week's number, and the arithmetic
      track_record — the answer to "is the coaching actually working", or an
                     explicit refusal to answer when too few weeks have been graded.

    Read-only. The forecasts are ISSUED weekly by episode-detect; nothing here
    writes, so calling this view can never mint a bet.
    """
    from training import prescription_forecast as pf

    end_date = args.get("date") or _today()
    rows = _read_prescription_forecasts(end_date)
    if not rows:
        return {
            "view": "forecast",
            "applicable": False,
            "reason": (
                "no weekly prescription forecast has been issued yet — episode-detect writes one "
                "every Sunday, so this is empty until the first run after deploy"
            ),
            "_disclaimer": _BENCHMARK_DISCLAIMER,
        }

    open_rows = [r for r in rows if not r.get("resolved_at")]
    closed = [r for r in rows if r.get("resolved_at")]
    resolutions = _read_prescription_resolutions(end_date)
    record = pf.track_record(resolutions)
    last = closed[-1] if closed else None

    out: dict = {
        "view": "forecast",
        "applicable": True,
        "date": end_date,
        "model": pf.MODEL_ID,
        "open": (open_rows[-1] if open_rows else None),
        "last_grade": last,
        # The derivation travels WITH the number it produced — a target a reader
        # cannot trace back to the miss that moved it is re-authoring by another name.
        "adjustment": (last or {}).get("adjustment"),
        "track_record": record,
        "intake_comparable": False,
        "intake_note": pf.INTAKE_NOTE,
        "basis_note": pf.BASIS_NOTE,
        "confidence": pf.CONFIDENCE,
        "n": record.get("n_graded"),
        "_disclaimer": _BENCHMARK_DISCLAIMER,
    }
    bits: list = []
    cur: dict = out["open"] or {}
    if cur and cur.get("issued"):
        bits.append(cur.get("statement") or "")
    elif cur:
        bits.append(cur.get("statement") or f"This week's forecast was declined: {cur.get('declined_reason')}")
    if last and last.get("grade_status") == "graded":
        verdict = "inside" if last.get("covered") else "outside"
        bits.append(
            f"The week ending {last.get('target_week_end')} came in at {last.get('actual_lb_wk')} lb/wk — "
            f"{verdict} the stated interval."
        )
    bits.append(record.get("verdict") or "")
    out["signal"] = " ".join(b for b in bits if b)
    return out


# ── the tool's own description (#3710) ─────────────────────────────────────────
# Extracted from mcp/registry.py, which is FULL against the #1665 module-size
# ceiling. A tool describing itself beside its own implementation is where this
# belonged anyway: the two views added here needed ~15 lines of registry prose,
# and the size guard's rule is to pay for new lines out of an extraction rather
# than raise the baseline.
GET_BENCHMARK_DESCRIPTION = (
    "PRIVATE cut-benchmarking vs Matthew's own proven weight-loss history (descriptive, "
    "correlational, n=1 — never causal). Use 'view' to select: "
    "'pace' (default) = live pace vs the proven trajectory at the current weight — current "
    "weight/rate + recent walking volume vs the by-band proven volumes, walk gap, and the "
    "weight half of the training charter's run gate. "
    "'episodes' = the detected loss/regain ledger + loss-vs-regain rate asymmetry (descriptive only: a rise after "
    "each loss is part of how an episode's end is defined, not a separately observed outcome). "
    "'maintenance' = the regain firewall (near goal): rolling walk volume vs the proven floor "
    "and the post-trough decay signature. "
    "'prescription' = what he was ACTUALLY doing at a comparable bodyweight — walk miles/hours, "
    "target walk heart rate, sets and per-movement loads — from the periods he was LOSING, with "
    "the weight distance to that period and its evidence tier stated. Returns two tables that are "
    "not interchangeable: proven_target (from losing phases; the target) and current_typical (all "
    "history at his current weight; the BASELINE, never a target — at his current weight that is "
    "the period he is trying to escape). It also returns committed_target (#3712): the volume the "
    "week's standing forecast is already under, which OVERRIDES proven_target.cardio_hr_wk whenever "
    "target_source is 'derived_from_last_grade' — quote its derivation, never re-author the number. "
    "Training/activity only: intake is not comparable, no nutrition data exists before 2025-11-24. "
    "'campaign' = is THIS transformation tracking the one that worked, and which lever "
    "explains the gap — day-N cumulative loss vs the proven curve at the same day, plus the "
    "levers RANKED by how far each sits below its comparable losing-phase value. Windows "
    "shorter than the 28-day chronic window are flagged as artifacts, not printed as rates. "
    "'forecast' = the week's prescription AS A GRADED BET (#3712) — the open claim "
    "('at X cardio hr/wk this plan expects Y lb/wk, 80% interval, n weeks'), how the week "
    "that just closed graded, the arithmetic that turned that miss into next week's volume "
    "target, and the running track record (coverage vs the nominal 80%, error vs a no-model "
    "baseline) — or an explicit refusal to answer while too few weeks have been graded. "
    "All views forward-framed (what works next), never a failure tally. "
    "Use for: 'how does my pace compare to last time?', 'am I walking enough?', 'can I run yet?', "
    "'show my cut history', 'am I holding the loss?', 'what was I doing last time I weighed this?', "
    "'what heart rate should I target?', 'how many miles this week?', 'is the coaching actually working?', "
    "'what did the plan predict and did it happen?'."
)


# ── dispatcher ──────────────────────────────────────────────────────────────────


def tool_get_benchmark(args):
    """View-dispatched cut-benchmarking tool (PRIVATE). Default view: pace."""
    VALID_VIEWS = {
        "pace": _benchmark_pace,
        "episodes": _benchmark_episodes,
        "maintenance": _benchmark_maintenance,
        "prescription": _benchmark_prescription,
        "campaign": _benchmark_campaign,
        "forecast": _benchmark_forecast,
    }
    view = (args.get("view") or "pace").lower().strip()
    if view not in VALID_VIEWS:
        return {
            "error": f"Unknown view '{view}'.",
            "valid_views": list(VALID_VIEWS.keys()),
            "hint": (
                "Default is 'pace' (live pace vs your proven trajectory). Also: 'episodes' (ledger), "
                "'maintenance' (regain firewall), 'prescription' (what he was doing at a comparable "
                "bodyweight, with the weight distance and evidence tier stated)."
            ),
        }
    return VALID_VIEWS[view](args)
