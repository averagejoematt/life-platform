"""evidence_package.py — the ONE deterministic evidence package, at a day and a week scope (#6407).

OWNER-PRIVATE ARTEFACT. A package holds owner-only rows (food, training, sick days, the clinical
record) beside published ones, so the whole artefact is private: `package["privacy"]["publishable"]`
is always False, no public-pipeline module may import this module
(`tests/test_evidence_package_boundary_6407.py`), and every item carries the privacy tier of its
sources from `privacy.field_tiers` so that a later, separate public-eligible view can be cut
from the tags without re-deriving them.

WHAT IT IS. One generator that hands every intelligence experience the same facts with their n,
window, completeness and confidence. It is authoritative for calculations and factual claims; a model
that reads it interprets, prioritises and synthesises and never recalculates. Relationships here are
ASSOCIATIVE (rank correlations over the owner's own days); nothing in a package is a causal claim, a
diagnosis or a treatment suggestion.

WHAT IT REUSES (it adds assembly, not a platform):
  * `common.stats_core` — Spearman rho, AR(1) effective n, Fisher interval, BH-FDR;
  * `health.weight_trend.weight_trajectory` — the one weight-slope computation (block bootstrap);
  * `health.hr_regime` — the dated heart-rate regime markers, the re-baselining window, the
    marker truncation of a trailing baseline and the excluded-day rule;
  * `health.nutrition_logging` — the shared rule for a complete / partial / missing food day;
  * `health.tdee.tdee_from_trend` — expenditure implied by the scale;
  * `privacy.field_tiers` — the tier of every source and field;
  * stored rows written by other jobs, read as stored: `computed_metrics` (load ratio and its
    alert, the protein floor), `anomalies` (the multi-source verdict), `nutrition_titration`
    (the calorie target and the plan band), `weight_episodes`, `weekly_correlations`,
    `hypotheses`, `sick_days`, `travel`, `clinical`.

THE FIVE STATES (`EvidenceState`) are never conflated. Each judged domain gets exactly one, and the
package verdict is derived from them by `_verdict`:
  * `excluded_from_interpretation` — a recorded contextual event makes the metric not comparable on
    this day (a heart-rate regime marker's re-baselining window for heart-rate-derived metrics; a sick
    or travel day for every domain). The value is carried, no baseline comparison is.
  * `insufficient_evidence` — no reading by `as_of`, a baseline under `MIN_BASE_N`, or a food day the
    shared rule does not call complete.
  * `significant_change` — a deviation past its stated cut-off AND its absolute floor.
  * `no_meaningful_change` — assessed, and inside both.
  * `material_contextual_event` — a recorded event (sick day, clinical event, medication change,
    heart-rate regime marker, trip, experiment-cycle start). Material in itself, whatever happened to
    the metrics it affects.

CANNOT ASSESS IS NOT REASSURANCE. The verdict is `no_meaningful_change` only when no new contextual
event is present and no domain that normally reports at this scope is excluded or insufficient; it
then also names the domains it did NOT assess. `check_invariants` enforces this on every build.

AS-OF DISCIPLINE. Only rows whose stored arrival stamp is at or before `as_of` are read
(`ARRIVAL`). The stamps the table keeps are LAST-WRITE stamps: a row rewritten after `as_of` is kept
only where the source declares a measurement time at or before `as_of` (or a closed day), and is then
marked `as_of_uncertain`; a row with no stamp at all is kept and marked the same way. A live build
(`as_of` = now) drops nothing.

Pure: no AWS, no clock. `intelligence.evidence_reads` is the read layer.

PROTOTYPE CUT-OFFS, HAND-SET (ADR-105 rule 4: stated, not derived from personal variance yet). They are
the gate-3 study's, unchanged, so its measured firing fractions apply to the score:

  score >= 1 on 36 of 80 data days (45%, 13.7 days a month)
  score >= 2 on 20 of 80 (25%, 7.6)
  score >= 3 on  8 of 80 (10%, 3.0)
  score >= 4 on  6 of 80 ( 8%, 2.3)

(data days 2026-09-10..2026-11-28, measured on the prototype before two changes made here: a recorded
contextual event now scores `CONTEXT_EVENT_POINTS`, and heart-rate-derived metrics follow
`health.hr_regime` instead of the prototype's six-day window. Re-measure before relying on them.)
"""

from __future__ import annotations

import hashlib
import json
import statistics
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from common.pacific_time import PACIFIC, parse_day_key
from health import medication_record

from intelligence.evidence_core import (
    _COMPOSITE_CITES,
    _EVENT,
    _EXCL,
    _INSUFF,
    _NO,
    _SIG,
    ABS_FLOOR,
    ANALOGUE_SHIFT_IQR,
    ARRIVAL,
    ARTEFACT_PRIVACY,
    AS_OF_LIMITS,
    CONFLICT_KCAL,
    CONTEXT_EVENT_POINTS,
    DOMAINS,
    EVENT_KINDS,
    FDR_ALPHA,
    HISTORY_ID,
    HISTORY_MIN_EPISODE_START,
    HISTORY_RESTATE_DAYS,
    KEY_LIFTS,
    MAX_EXCLUDED_WEEK_DAYS,
    METRICS,
    MIN_ANALOGUES,
    MIN_BASE_N,
    MIN_COMPLETE_FOOD_DAYS_OF_7,
    MIN_N_EFF,
    MIN_N_PAIRS,
    MIN_PRIOR_WEEKS,
    MIN_WEEK_DAYS,
    MIN_WEEKDAY_N,
    NEVER_PUBLIC_SOURCES,
    POINTS_ANOMALY,
    POINTS_COMPOSITE,
    POINTS_CROSS_HISTORY,
    POINTS_DEVIATION,
    POINTS_DEVIATION_STRONG,
    POINTS_LOAD_ALERT,
    POINTS_MULTI_DOMAIN,
    POINTS_STREAK,
    POINTS_TREND,
    POINTS_TREND_INTERVAL_OPEN,
    RELATIONSHIPS,
    RESTATE_DAYS,
    SCHEMA,
    SCOPE_DAY,
    SCOPE_WEEK,
    SCOPES,
    SLOPE_CONFIDENCE,
    SLOPE_WINDOW_DAYS,
    SOURCES,
    STANDING_PREFIXES,
    TRIGGER_MODEL_MIN_SCORE,
    TRIGGER_NOTE_MIN_SCORE,
    UNJUDGED_DOMAINS,
    WEEK_ABS_FLOOR,
    WEEK_SD_DEVIATION,
    Z_DEVIATION,
    Z_STEPS,
    Z_STRONG,
    EvidenceInputs,
    EvidenceState,
    _as_of,
    _confidence,
    _Known,
    _period,
    _r,
    event_class,
    filter_as_of,
    food_day_state,
    min_complete_food_days,
    privacy_of,
)
from intelligence.evidence_sections import (
    _analogues,
    _conflicts,
    _domains_day,
    _domains_week,
    _exclusion,
    _goals,
    _history,
    _relationships,
    _stored,
    _streaks,
    _topic,
    _trends,
)


def _cross_topics(devs: set, A: Mapping[str, Any]) -> list[dict]:
    """A deviation with a history (the condition has moved this outcome before), and several domains off on one day."""
    topics: list[dict] = []
    # a deviation with a history: the condition has moved this outcome before
    for aid, a in A.items():
        for oid, o in (a.get("followed_by") or {}).items():
            if o.get("this_time") is None or o["speaks_to"] not in devs or not o.get("all_days_iqr"):
                continue
            shift = o["median"] - o["all_days_median"]
            if abs(shift) < ANALOGUE_SHIFT_IQR * o["all_days_iqr"]:
                continue
            same = shift * (o["this_time"] - o["all_days_median"]) > 0
            topics.append(
                _topic(
                    f"cross:{aid[2:]}>{oid}",
                    _SIG,
                    POINTS_CROSS_HISTORY,
                    f"{a['condition']}: on the {o['n']} earlier occurrences {oid} had a median of {o['median']} ({o['q25']} to {o['q75']}) against {o['all_days_median']} on all days; this time {o['this_time']}",
                    [aid],
                    level="consistent_with_history" if same else "against_history",
                )
            )
    n_dev = len({d.split(":")[1].split("_")[0] for d in devs} - {"hrv", "rhr"})
    if n_dev >= 2:
        topics.append(
            _topic("cross:multi_domain", _SIG, POINTS_MULTI_DOMAIN, f"{n_dev} domains deviate on the same day", [], level=str(n_dev))
        )
    return topics


def _trend_topics(K: _Known, T: Mapping[str, Any], S: Mapping[str, Any]) -> list[dict]:
    """The weight slope against the plan band, three-week falls, a regressing lift, and the composite rule."""
    topics: list[dict] = []
    wr = T["T.weight_rate"]
    band, run = wr.get("vs_plan_band"), int(wr.get("consecutive_days_in_state") or 0)
    if band and band != "within_band" and run >= 3:
        clear = bool(wr.get("interval_clear_of_band"))
        topics.append(
            _topic(
                "trend:weight_rate",
                _SIG,
                POINTS_TREND if clear else POINTS_TREND_INTERVAL_OPEN,
                f"the {SLOPE_WINDOW_DAYS}-day weight slope is {wr['lb_per_wk']} lb a week ({wr['ci95'][0]} to {wr['ci95'][1]}, n={wr['n']}), {band.replace('_', ' ')}"
                + ("" if clear else "; the interval still includes the band"),
                ["T.weight_rate"],
                level=band,
            )
        )

    def falling(tid: str, min_drop: float) -> Optional[list]:
        vals = [b[0] for b in T[tid]["blocks"][-4:] if b[0] is not None and b[1] >= MIN_WEEK_DAYS and b[2] <= MAX_EXCLUDED_WEEK_DAYS]
        return vals if len(vals) == 4 and vals[0] > vals[1] > vals[2] > vals[3] and vals[0] - vals[3] >= min_drop else None

    for tid, drop, lab in (("T.recovery", 8.0, "recovery"), ("T.sleep", 0.5, "sleep"), ("T.steps", 2000.0, "steps")):
        vals = falling(tid, drop)
        if vals:
            topics.append(
                _topic(
                    f"trend:{lab}_falling",
                    _SIG,
                    POINTS_TREND,
                    f"the weekly mean of {lab} has fallen three weeks running: {vals}",
                    [tid],
                    level="3wk",
                )
            )
    lift_down = sorted(
        k
        for k, ser in T["T.key_lifts"]["sessions"].items()
        if len(ser) >= 6 and max(x[1] for x in ser[-3:]) < 0.95 * max(x[1] for x in ser[:-3])
    )
    if lift_down:
        topics.append(
            _topic(
                "trend:lift_regress",
                _SIG,
                POINTS_TREND,
                f"the best estimated one-rep max of the last three sessions is 5% or more under the three before: {', '.join(lift_down)}",
                ["T.key_lifts"],
                level=",".join(lift_down),
            )
        )
    if band == "faster_than_band" and run >= 7:  # the composite "reconsider" rule
        sig: list[str] = []
        for tid, gap, lab in (("T.recovery", 5.0, "recovery lower"), ("T.sleep", 0.4, "sleep shorter")):
            b = [x[0] for x in T[tid]["blocks"][-4:]]
            if len(b) == 4 and all(x is not None for x in b) and (b[0] + b[1]) / 2 - (b[2] + b[3]) / 2 >= gap:
                sig.append(f"{lab} in the last two weeks than the two before")
        if lift_down:
            sig.append("a key lift regressing")
        i14 = S["S.intake_14d"]
        if i14["n"] >= 5 and i14["protein_mean_g"] and K.protein_floor and i14["protein_mean_g"] < K.protein_floor:
            sig.append("protein under the charter floor on complete days")
        k_t = i14["kcal_mean_in_target_period"]
        if i14["n_in_target_period"] >= 5 and k_t and K.kcal_target and k_t < 0.85 * K.kcal_target:
            sig.append("logged calories more than 15% under target on complete days")
        if (T["T.lean_share"].get("lean_share_pct") or 0) >= 30:
            sig.append("bioimpedance assigns 30% or more of the loss to fat-free mass")
        if len(sig) >= 2:
            topics.append(
                _topic(
                    "trend:deficit_strain",
                    _SIG,
                    POINTS_COMPOSITE,
                    "weight has run faster than the plan band for seven days or more together with: " + "; ".join(sig),
                    list(_COMPOSITE_CITES),
                    level="active",
                )
            )
    return topics


def _day_event_topics(K: _Known, S: Mapping[str, Any]) -> list[dict]:
    """Streak crossings and the stored load and anomaly verdicts of the data day."""
    topics: list[dict] = []
    D = K.D
    if S["S.short_sleep"]["nights"] == 3:
        topics.append(
            _topic("streak:short_sleep", _SIG, POINTS_STREAK, "third consecutive night under 7.0 h", ["S.short_sleep"], level="3")
        )
    if S["S.no_weigh_in"]["days"] == 3:
        topics.append(_topic("streak:no_weigh_in", _SIG, POINTS_STREAK, "three days without a weigh-in", ["S.no_weigh_in"], level="3"))
    if (
        S["S.sessions_7d"]["sessions"] < 3
        and (D - K.start).days >= 14
        and _exclusion(K, "vol", [D - timedelta(days=i) for i in range(7)]) is None
    ):
        topics.append(
            _topic(
                "streak:sessions_low",
                _SIG,
                POINTS_STREAK,
                f"{S['S.sessions_7d']['sessions']} lifting sessions in 7 days",
                ["S.sessions_7d"],
                level=str(S["S.sessions_7d"]["sessions"]),
            )
        )
    if K.acwr_alert.get(D) and _exclusion(K, "acwr", [D]) is None:
        topics.append(
            _topic(
                "alert:load",
                _SIG,
                POINTS_LOAD_ALERT,
                f"stored training-load alert (ratio {_r(K.v['acwr'].get(D), 2)})",
                ["D.training"],
                level="stored",
            )
        )
    if K.anomaly.get(D) in ("moderate", "high", "severe") and _exclusion(K, "rec", [D, K.M]) is None:
        topics.append(
            _topic("alert:anomaly", _SIG, POINTS_ANOMALY, f"stored multi-source anomaly verdict: {K.anomaly[D]}", [], level=K.anomaly[D])
        )
    return topics


def _standing_topics(S: Mapping[str, Any], Kc: Mapping[str, Any]) -> list[dict]:
    """The administrative food-export gap and a conflict between sources."""
    topics: list[dict] = []
    gap = S["S.food_gap"]["days"]
    if gap >= 3:
        topics.append(
            _topic(
                "admin:food_export",
                _INSUFF,
                0,
                f"no complete food day readable for {gap} days",
                ["S.food_gap"],
                level="7+" if gap >= 7 else "3+",
                admin=True,
                reason="administrative: an export is due",
            )
        )
    eb = Kc.get("K.energy_balance") or {}
    if eb.get("in_conflict"):
        topics.append(
            _topic(
                "conflict:energy_balance",
                _SIG,
                POINTS_TREND_INTERVAL_OPEN,
                f"watch expenditure ({eb['watch_expenditure_kcal']:.0f} kcal) with logged intake ({eb['logged_intake_kcal']:.0f}) would predict {eb['loss_watch_and_log_would_predict_lb_wk']} lb a week; the scale shows {eb['loss_on_the_scale_lb_wk']}. The sources disagree and the data cannot say which is off",
                ["K.energy_balance"],
                level="over" if eb["watch_minus_scale_implied_kcal"] > 0 else "under",
            )
        )
    return topics


def _rule_topics(
    K: _Known,
    scope: str,
    dom: Mapping[str, Any],
    dom_topics: Sequence[Mapping[str, Any]],
    T: Mapping[str, Any],
    S: Mapping[str, Any],
    A: Mapping[str, Any],
    Kc: Mapping[str, Any],
    H: Mapping[str, Any],
) -> list[dict]:
    """Every topic the rules raise beyond the judged domains, in a fixed order."""
    devs = {t["id"] for t in dom_topics if t["state"] == _SIG}
    topics = _cross_topics(devs, A) if scope == SCOPE_DAY else []
    topics += _trend_topics(K, T, S)
    if scope == SCOPE_DAY:
        topics += _day_event_topics(K, S)
    return topics + _standing_topics(S, Kc)


def _apply_memory(K: _Known, topics: list[dict]) -> list[dict]:
    """Mark standing topics already communicated as not new, and return the `said_before` section.

    The memory is the consuming lane's (`EvidenceInputs.said_before`): entries `{id, level,
    last_said}` written from `said_now` after a note or an assessment is actually SENT. A standing
    topic (`STANDING_PREFIXES`) is new when it has no entry, when its level changed, or when
    `RESTATE_DAYS` have passed (the loss-episode history has its own rule, `_suppress_history`). A recorded
    contextual event is new once: an entry for its id suppresses it. Every other topic is an event of
    its own day and is always new."""
    memory = {str(s.get("id")): s for s in K.said}
    said = []
    for t in topics:
        entry = memory.get(t["id"])
        if entry is None:
            continue
        last = parse_day_key(str(entry.get("last_said", ""))[:10])
        age = (K.D - last).days if last else None
        if t["id"].startswith("context:"):
            t["new"] = False
        elif t["id"].startswith(STANDING_PREFIXES):
            t["new"] = str(entry.get("level", "")) != t["level"] or age is None or age >= RESTATE_DAYS
        else:
            continue
        if not t["new"]:
            said.append({"id": t["id"], "level": t["level"], "last_said": str(entry.get("last_said"))[:10], "days_since": age})
    return said


def _suppress_history(K: _Known, H: dict) -> None:
    """The loss-episode history is stated once, then again only when it materially changes — the number of
    stored episodes changes, or this cycle passes a milestone against them (outlasting the median earlier
    episode, then the longest) — or after `HISTORY_RESTATE_DAYS`. The weekly drift in how many earlier
    episodes were still running does not reopen it. `communicate` says which; the item is always in a week package."""
    item = H.get("H.loss_episodes")
    if not item or "signature" not in item:
        return
    entry = next((s for s in K.said if s.get("id") == HISTORY_ID), None)
    last = parse_day_key(str((entry or {}).get("last_said", ""))[:10])
    age = (K.D - last).days if last else None
    changed = entry is None or str(entry.get("level")) != item["signature"]
    item["communicate"] = bool(changed or age is None or age >= HISTORY_RESTATE_DAYS)
    if not item["communicate"]:
        item["suppressed"] = f"already stated {age} day(s) ago and unchanged; restated on change or after {HISTORY_RESTATE_DAYS} days"


def said_now(package: Mapping[str, Any]) -> list[dict]:
    """The memory entries a consumer persists AFTER it has communicated this package: one for every
    standing topic and contextual event that was new. Persistence is the consuming lane's (this module
    holds no store); passing the merged entries back as `EvidenceInputs.said_before` is the whole
    interface."""
    day = package["period"]["end"]
    out = [
        {"id": t["id"], "level": t["level"], "last_said": day}
        for t in package["topics"]
        if t["new"] and (t["id"].startswith(STANDING_PREFIXES) or t["id"].startswith("context:"))
    ]
    h = (package.get("history") or {}).get("H.loss_episodes") or {}
    if h.get("communicate"):
        out.append({"id": HISTORY_ID, "level": h["signature"], "last_said": day})
    return out


def merge_said(memory: Iterable[Mapping[str, Any]], entries: Iterable[Mapping[str, Any]]) -> list[dict]:
    out = {str(m["id"]): dict(m) for m in memory}
    out.update({str(e["id"]): dict(e) for e in entries})
    return [out[k] for k in sorted(out)]


def _verdict(scope: str, topics: Sequence[Mapping[str, Any]], dom: Mapping[str, Any]) -> dict:
    """The package verdict, by precedence:
    1. a NEW recorded contextual event            -> material_contextual_event
    2. a NEW significant change (not admin)       -> significant_change
    3. a normally-reporting domain is excluded    -> excluded_from_interpretation
    4. a normally-reporting domain is insufficient -> insufficient_evidence
    5. otherwise                                  -> no_meaningful_change
    Reassurance is supported only at 5, and then only for the domains listed as assessed."""
    reports = {did for did, _n, _l, _u, _m, rep in DOMAINS if rep or scope == SCOPE_WEEK}
    dom_state = {t["domain"]: t for t in topics if t.get("domain")}
    new = [t for t in topics if t["new"] and not t["admin"]]
    blocked_excl = sorted(d for d in reports if dom_state[d]["state"] == _EXCL)
    blocked_insuff = sorted(d for d in reports if dom_state[d]["state"] == _INSUFF)
    if any(t["state"] == _EVENT for t in new):
        state = _EVENT
    elif any(t["state"] == _SIG for t in new):
        state = _SIG
    elif blocked_excl:
        state = _EXCL
    elif blocked_insuff:
        state = _INSUFF
    else:
        state = _NO
    not_assessed = [
        {"domain": d, "state": t["state"], "reason": t["reason"]} for d, t in sorted(dom_state.items()) if t["state"] in (_EXCL, _INSUFF)
    ]
    not_assessed += [
        {"domain": d, "state": "not_judged", "reason": i["why_not_judged"]} for d, i in sorted(dom.items()) if i.get("judged") is False
    ]
    return {
        "state": state,
        "material": state in (_EVENT, _SIG),
        "states_present": sorted({t["state"] for t in topics}),
        "assessed": sorted(d for d, t in dom_state.items() if t["state"] in (_NO, _SIG)),
        "not_assessed": not_assessed,
        "reassurance": "limited_to_assessed_domains" if state == _NO else "not_supported",
        "standing_topics": sorted(t["id"] for t in topics if not t["new"]),
    }


def _materiality(topics: Sequence[Mapping[str, Any]]) -> dict:
    new = [t for t in topics if t["new"] and not t["admin"]]
    events = [t for t in new if t["state"] == _EVENT]
    points = {t["id"]: t["points"] for t in new if t["state"] == _SIG and t["points"]}
    if events:
        points["context:recorded_event"] = CONTEXT_EVENT_POINTS  # once, however many stores recorded it
    score = sum(points.values())
    new_admin = any(t["new"] and t["admin"] for t in topics)
    return {
        "score": score,
        "points": dict(sorted(points.items())),
        "thresholds": {"note": TRIGGER_NOTE_MIN_SCORE, "model": TRIGGER_MODEL_MIN_SCORE},
        "trigger": {
            "send_note": score >= TRIGGER_NOTE_MIN_SCORE,
            "model_eligible": score >= TRIGGER_MODEL_MIN_SCORE,
            "new_administrative_item": new_admin,
        },
    }


def check_invariants(package: Mapping[str, Any]) -> list[str]:
    """Every violation of the package's own contract (empty = sound). `build_package` raises on any."""
    bad: list[str] = []
    verdict, topics = package["verdict"], package["topics"]
    reports = {did for did, _n, _l, _u, _m, rep in DOMAINS if rep or package["scope"] == SCOPE_WEEK}
    new_event = any(t["state"] == _EVENT and t["new"] for t in topics)
    blocked = [t["domain"] for t in topics if t.get("domain") in reports and t["state"] in (_EXCL, _INSUFF)]
    if verdict["state"] == _NO and new_event:
        bad.append("verdict is no_meaningful_change while a new contextual event is present")
    if verdict["state"] == _NO and blocked:
        bad.append(f"verdict is no_meaningful_change while {blocked} cannot be assessed")
    if (verdict["reassurance"] != "not_supported") != (verdict["state"] == _NO):
        bad.append("reassurance is offered outside a no_meaningful_change verdict")
    if new_event and (package["materiality"]["score"] < CONTEXT_EVENT_POINTS or not package["materiality"]["trigger"]["send_note"]):
        bad.append("a new contextual event did not score or did not open a note")
    for t in topics:
        if t["state"] not in {s.value for s in EvidenceState}:
            bad.append(f"{t['id']} carries an unknown state")
        if t["state"] in (_EXCL, _INSUFF) and not t.get("reason"):
            bad.append(f"{t['id']} is {t['state']} with no reason")
        if t["state"] != _SIG and t["points"]:
            bad.append(f"{t['id']} scores without being a significant change")
    for did, item in package["domains"].items():
        if item.get("state") == _EXCL and any(k in item for k in ("z", "med28", "change_z", "diff_in_sd", "week_mean")):
            bad.append(f"{did} is excluded and still carries a baseline comparison")
    for iid, item in items_of(package).items():
        for key in ("n", "window", "confidence", "privacy"):
            if key not in item:
                bad.append(f"{iid} has no {key}")
    if package["privacy"]["publishable"] is not False:
        bad.append("the package is marked publishable")
    return bad


_ITEM_SECTIONS = ("context", "domains", "trends", "analogues", "conflicts", "goals", "streaks", "history", "stored")


def items_of(package: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Every citable item of a package by id (the citation keys a model output uses)."""
    out: dict[str, Mapping[str, Any]] = {}
    for section in _ITEM_SECTIONS:
        out.update(package.get(section) or {})
    out.update((package.get("relationships") or {}).get("rows") or {})
    return out


# ── assembly ─────────────────────────────────────────────────────────────────────────────────────
def _context(K: _Known, scope: str) -> tuple[dict, list[dict]]:
    D = K.D
    first = [w for d, w in K.v["wt"].items() if K.start <= d <= K.start + timedelta(days=6)]
    last = [K.v["wt"][d] for d in (K.M - timedelta(days=i) for i in range(7)) if d in K.v["wt"]]
    goal: dict[str, Any] = {
        "what": "the objective and the charter figures in force",
        "goal_weight_lb": K.goal,
        "cycle_began": K.start.isoformat(),
        "experiment_day": (D - K.start).days + 1,
        "kcal_target": K.kcal_target,
        "protein_floor_g": K.protein_floor,
        "n": len(last),
        "window": f"7d to {K.M.isoformat()}",
        "confidence": _confidence(len(last), MIN_WEEK_DAYS),
        "privacy": privacy_of(("withings", "weight_lbs"), ("nutrition_titration", None)),
        "sources": ["withings", "nutrition_titration", "computed_metrics"],
    }
    if len(first) >= 2 and len(last) >= MIN_WEEK_DAYS:
        f, now = statistics.median(first), statistics.median(last)
        goal.update(first_week_median_lb=_r(f, 1), last_7d_median_lb=_r(now, 1), lost_lb=_r(f - now, 1))
        if K.goal is not None and f > K.goal:
            goal["share_of_distance_to_goal_pct"] = _r(100 * (f - now) / (f - K.goal), 0)
    ctx: dict[str, Any] = {"C.goal": goal}
    lo, hi = _period(K, scope)
    topics: list[dict] = []
    for e in K.events:
        in_period = lo.isoformat() <= e["date"] <= hi.isoformat()
        standing = not in_period and e["through"] >= lo.isoformat() and e["affects"] != "none"
        if not (in_period or standing):
            continue
        affected = sorted(did for did, name, *_ in DOMAINS if e["affects"] == "all" or (e["affects"] == "hr" and METRICS[name][2]))
        ctx[e["id"]] = {
            "what": "a recorded contextual event; the record states that it happened, not what it means",
            "kind": e["kind"],
            "date": e["date"],
            "through": e["through"],
            "in_period": in_period,
            "interpretive": e["interpretive"],
            "recorded": e["recorded"],
            **({k: e[k] for k in ("date_precision", "regime") if k in e}),
            "excludes": affected,
            "n": 1,
            "window": f"{e['date']}..{e['through']}",
            "confidence": "recorded",
            "privacy": privacy_of(*((s, None) for s in e["sources"])),
            "sources": list(e["sources"]),
            **({"as_of_uncertain": True} if e["uncertain"] else {}),
        }
        if in_period and e["interpretive"] and e["recorded"]:  # a routine or derived event never makes a period material
            topics.append(
                _topic(
                    f"context:{e['id'][8:]}",
                    _EVENT,
                    0,
                    f"recorded context: {e['kind'].replace('_', ' ')} on {e['date']}"
                    + (f"; {len(affected)} domain(s) are not interpreted through {e['through']}" if affected else ""),
                    [e["id"]],
                    level=e["kind"],
                )
            )
    meds = K.med_rows
    if meds:
        status: dict[str, int] = {}
        for r in meds:
            key = str(r.get("status") or "unstated").lower()
            status[key] = status.get(key, 0) + 1
        undated = sum(1 for r in meds if not medication_record.is_dated(r))
        note = f"{undated} medication record(s) with no known start date: recorded context, not a dated event; no date is inferred"
        ctx["C.medications"] = {
            "what": "medication records on file by status (names and doses are in the clinical record, not here)",
            "by_status": dict(sorted(status.items())),
            "dated": len(meds) - undated,
            "undated": undated,
            **({"undated_note": note} if undated else {}),
            "n": len(meds),
            "window": "on file at as_of",
            "confidence": "recorded",
            "privacy": privacy_of(("clinical", None)),
            "sources": ["clinical"],
        }
    return ctx, topics


def build_package(inputs: EvidenceInputs, scope: str, as_of: Any) -> dict:
    """Assemble the package for `scope` as it could be known at `as_of`. Pure and deterministic: the
    same inputs give the same bytes (`package_bytes`). Raises `ValueError` on a broken invariant."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}, got {scope!r}")
    at = _as_of(as_of)
    K = _Known(inputs, at)
    D = K.D
    T = _trends(K, scope)
    S = _streaks(K)
    R = _relationships(K)
    if scope == SCOPE_DAY:
        A = _analogues(K)
        dom, dom_topics = _domains_day(K)
        Kc: dict[str, Any] = {}
        G: dict[str, Any] = {}
        H: dict[str, Any] = {}
        Q: dict[str, Any] = {}
    else:
        A = {}
        dom, dom_topics = _domains_week(K, T)
        Kc, H, Q = _conflicts(K, T["T.weight_rate"]), _history(K), _stored(K)
        G = _goals(K)
        _suppress_history(K, H)
    ctx, ctx_topics = _context(K, scope)
    topics = ctx_topics + list(dom_topics) + _rule_topics(K, scope, dom, dom_topics, T, S, A, Kc, H)
    said = _apply_memory(K, topics)
    for t in topics:  # an excluded or unassessed domain never scores; a repeated topic keeps its text
        if t["state"] != _SIG:
            t["points"] = 0
    start = D if scope == SCOPE_DAY else D - timedelta(days=6)
    package: dict[str, Any] = {
        "schema": SCHEMA,
        "privacy": {
            "artefact": ARTEFACT_PRIVACY,
            "publishable": False,
            "note": "owner-private; each item carries the registry tier of its sources",
        },
        "scope": scope,
        "as_of": at.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M Pacific"),
        "period": {"start": start.isoformat(), "end": D.isoformat(), "send_day": K.M.isoformat(), "week_no": (D - K.start).days // 7 + 1},
        "as_of_discipline": {
            "rule": "rows stamped at or before as_of; a row rewritten later is kept only with a measurement time or a closed day before as_of and is then uncertain",
            "dropped": {s: m["dropped"] for s, m in sorted(K.as_of_meta.items()) if m["dropped"]},
            "uncertain": {s: m["uncertain"] for s, m in sorted(K.as_of_meta.items()) if m["uncertain"]},
        },
        "minimum_n": {
            "pairs": MIN_N_PAIRS,
            "effective_n": MIN_N_EFF,
            "analogues": MIN_ANALOGUES,
            "baseline": MIN_BASE_N,
            "week_days": MIN_WEEK_DAYS,
            "prior_weeks": MIN_PRIOR_WEEKS,
        },
        "context": ctx,
        "domains": dom,
        "trends": T,
        "relationships": R,
        "analogues": A,
        "streaks": S,
        "conflicts": Kc,
        "goals": G,
        "history": H,
        "stored": Q,
        "said_before": said,
        "topics": topics,
        "verdict": _verdict(scope, topics, dom),
        "materiality": _materiality(topics),
    }
    package["privacy"]["items_by_tier"] = _tier_counts(package)
    package["as_of_limitations"] = _as_of_limitations(K, package)
    broken = check_invariants(package)
    if broken:
        raise ValueError("evidence package invariant broken: " + "; ".join(broken))
    return package


def _as_of_limitations(K: _Known, package: Mapping[str, Any]) -> list[dict]:
    """Every source whose point-in-time state could NOT be reconstructed for this build, with the
    items it feeds. Empty for a live build over stamped rows, except the stores that never keep an
    arrival time (the heart-rate regime registry, in-place verdicts, the weekly-recomputed episodes)."""
    items = items_of(package)
    out = []
    always = {"hr_regime", "hypotheses", "weight_episodes"}
    for source in sorted(AS_OF_LIMITS):
        meta = K.as_of_meta.get(source, {"uncertain": 0, "dropped": 0})
        fed = sorted(i for i, item in items.items() if source in (item.get("sources") or ()))
        if not (meta["uncertain"] or meta["dropped"] or (source in always and fed)):
            continue
        out.append(
            {
                "source": source,
                "rows_uncertain": meta["uncertain"],
                "rows_dropped": meta["dropped"],
                "why": AS_OF_LIMITS[source],
                "items": fed,
            }
        )
    return out


def _tier_counts(package: Mapping[str, Any]) -> dict:
    counts: dict[str, int] = {}
    for item in items_of(package).values():
        counts[str(item.get("privacy"))] = counts.get(str(item.get("privacy")), 0) + 1
    return dict(sorted(counts.items()))


def build_evidence(
    scope: str = SCOPE_DAY,
    as_of: Any = None,
    *,
    inputs: Optional[EvidenceInputs] = None,
    reader: Optional[Callable[[datetime], EvidenceInputs]] = None,
) -> dict:
    """THE entry point: the evidence package for `scope` ("day" | "week") as of `as_of` (a
    timezone-aware instant; the data day is the Pacific day before it).

    `inputs` are the stored rows (tests pass them; no AWS is touched). Without them the read layer
    (`intelligence.evidence_reads.read_inputs`, or `reader`) fetches them. Nothing calls this in
    production yet: the module is built dark."""
    if as_of is None:
        raise ValueError("as_of is required: the package never reads the clock")
    at = _as_of(as_of)
    if inputs is None:
        if reader is None:
            from intelligence import evidence_reads  # noqa: PLC0415 — the read layer pulls boto3; pure callers never load it

            reader = evidence_reads.read_inputs
        inputs = reader(at)
    return build_package(inputs, scope, at)


def public_eligible(item_id: str, item: Mapping[str, Any]) -> bool:
    """May this item enter a public-eligible view? Only at a publishable registry tier, and NEVER when it comes from
    the clinical record or is a medication item or event, whatever tier the registry gives that source."""
    if (
        set(item.get("sources") or ()) & NEVER_PUBLIC_SOURCES
        or str(item.get("kind", "")).startswith("medication")
        or item_id == "C.medications"
    ):
        return medication_record.PUBLIC_ELIGIBLE
    return item.get("privacy") in ("public", "owner_published")


def public_eligible_items(package: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """THE SEAM for a public-eligible view (the structured-prediction lane, #6408): the items of this owner-private
    package that a public surface or a public prediction may read. The package itself stays private."""
    return {iid: item for iid, item in items_of(package).items() if public_eligible(iid, item)}


def package_bytes(package: Mapping[str, Any]) -> bytes:
    """The canonical serialisation: sorted keys, no whitespace, UTF-8. Same inputs, same bytes."""
    return json.dumps(package, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def content_hash(package: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical bytes: the identity of exactly this package."""
    return hashlib.sha256(package_bytes(package)).hexdigest()


SNAPSHOT_SCHEMA = "evidence_snapshot/1"


def snapshot(package: Mapping[str, Any]) -> dict:
    """The plain artefact a consumer persists AT GENERATION TIME, so that what it was given can be
    read back exactly instead of being reconstructed later from rows that have since been rewritten
    (`as_of_limitations`). This module stores nothing: the consuming lane writes the snapshot (or the
    hash and the bytes) onto a row it already keeps."""
    return {"schema": SNAPSHOT_SCHEMA, "content_hash": content_hash(package), "package": json.loads(package_bytes(package).decode("utf-8"))}


def verify_snapshot(snap: Mapping[str, Any]) -> bool:
    """True when a persisted snapshot still hashes to the hash it was stored with."""
    return snap.get("schema") == SNAPSHOT_SCHEMA and content_hash(snap.get("package") or {}) == snap.get("content_hash")


def estimated_tokens(package: Mapping[str, Any]) -> int:
    """A size estimate at four characters a token over the canonical JSON (a heuristic, not a count)."""
    return len(package_bytes(package)) // 4


# every public name of the three modules is reachable from the entry point
__all__ = [
    "ABS_FLOOR",
    "ANALOGUE_SHIFT_IQR",
    "ARRIVAL",
    "ARTEFACT_PRIVACY",
    "AS_OF_LIMITS",
    "CONFLICT_KCAL",
    "CONTEXT_EVENT_POINTS",
    "DOMAINS",
    "EVENT_KINDS",
    "EvidenceInputs",
    "EvidenceState",
    "FDR_ALPHA",
    "HISTORY_ID",
    "HISTORY_MIN_EPISODE_START",
    "HISTORY_RESTATE_DAYS",
    "KEY_LIFTS",
    "MAX_EXCLUDED_WEEK_DAYS",
    "METRICS",
    "MIN_ANALOGUES",
    "MIN_BASE_N",
    "MIN_COMPLETE_FOOD_DAYS_OF_7",
    "MIN_N_EFF",
    "MIN_N_PAIRS",
    "MIN_PRIOR_WEEKS",
    "MIN_WEEKDAY_N",
    "MIN_WEEK_DAYS",
    "NEVER_PUBLIC_SOURCES",
    "POINTS_ANOMALY",
    "POINTS_COMPOSITE",
    "POINTS_CROSS_HISTORY",
    "POINTS_DEVIATION",
    "POINTS_DEVIATION_STRONG",
    "POINTS_LOAD_ALERT",
    "POINTS_MULTI_DOMAIN",
    "POINTS_STREAK",
    "POINTS_TREND",
    "POINTS_TREND_INTERVAL_OPEN",
    "RELATIONSHIPS",
    "RESTATE_DAYS",
    "SCHEMA",
    "SCOPES",
    "SCOPE_DAY",
    "SCOPE_WEEK",
    "SLOPE_CONFIDENCE",
    "SLOPE_WINDOW_DAYS",
    "SNAPSHOT_SCHEMA",
    "SOURCES",
    "STANDING_PREFIXES",
    "TRIGGER_MODEL_MIN_SCORE",
    "TRIGGER_NOTE_MIN_SCORE",
    "UNJUDGED_DOMAINS",
    "WEEK_ABS_FLOOR",
    "WEEK_SD_DEVIATION",
    "Z_DEVIATION",
    "Z_STEPS",
    "Z_STRONG",
    "build_evidence",
    "build_package",
    "check_invariants",
    "content_hash",
    "estimated_tokens",
    "event_class",
    "filter_as_of",
    "food_day_state",
    "items_of",
    "merge_said",
    "min_complete_food_days",
    "package_bytes",
    "privacy_of",
    "public_eligible",
    "public_eligible_items",
    "said_now",
    "snapshot",
    "verify_snapshot",
]
