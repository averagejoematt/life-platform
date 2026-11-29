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
import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from common import stats_core
from common.pacific_time import PACIFIC, parse_day_key, parse_iso_utc
from health import hr_regime, nutrition_logging, tdee as tdee_core, weight_trend
from privacy import field_tiers

SCHEMA = "evidence_package/1"
SCOPE_DAY, SCOPE_WEEK = "day", "week"
SCOPES = (SCOPE_DAY, SCOPE_WEEK)


class EvidenceState(str, Enum):
    """The five states. A topic, a judged domain and the package verdict each carry exactly one."""

    NO_MEANINGFUL_CHANGE = "no_meaningful_change"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    EXCLUDED_FROM_INTERPRETATION = "excluded_from_interpretation"
    MATERIAL_CONTEXTUAL_EVENT = "material_contextual_event"
    SIGNIFICANT_CHANGE = "significant_change"


_NO, _INSUFF, _EXCL = (
    EvidenceState.NO_MEANINGFUL_CHANGE.value,
    EvidenceState.INSUFFICIENT_EVIDENCE.value,
    EvidenceState.EXCLUDED_FROM_INTERPRETATION.value,
)
_EVENT, _SIG = EvidenceState.MATERIAL_CONTEXTUAL_EVENT.value, EvidenceState.SIGNIFICANT_CHANGE.value

# ── minimum n (stated in every package) ──────────────────────────────────────────────────────────
MIN_N_PAIRS = 30  # a lagged relationship is emitted only at this many pairs ...
MIN_N_EFF = 20  # ... and this effective n (AR(1)-corrected)
FDR_ALPHA = 0.05  # "supported" = BH-FDR over the whole pre-registered family AND an interval excluding 0
MIN_ANALOGUES = 5  # "the last k times" needs k earlier occurrences
MIN_BASE_N = 14  # a 28-day baseline needs this many values
MIN_WEEKDAY_N = 4  # a same-weekday baseline needs this many earlier same weekdays
MIN_WEEK_DAYS = 4  # a week's mean needs this many usable days of 7
MIN_PRIOR_WEEKS = 4  # a week-on-weeks comparison needs this many earlier usable weeks
MAX_EXCLUDED_WEEK_DAYS = 2  # three or more excluded days and the week's value is not interpreted
MIN_COMPLETE_FOOD_DAYS_OF_7 = 4  # main's value until `nutrition_logging.min_complete_days` exists (#6406)

# ── deviation cut-offs (the study's) ─────────────────────────────────────────────────────────────
Z_DEVIATION, Z_STRONG, Z_STEPS = 2.0, 3.0, 2.5
ABS_FLOOR = {"sleep_h": 1.0, "rec": 15.0, "hrv": 8.0, "rhr": 3.0, "dW": 1.5, "steps": 4000.0}
WEEK_SD_DEVIATION = 2.0
WEEK_ABS_FLOOR = {"sleep_h": 0.5, "rec": 8.0, "hrv": 5.0, "rhr": 2.0, "wt": 0.0, "steps": 2000.0, "kcal": 200.0}
ANALOGUE_SHIFT_IQR = 0.4  # a condition "has a history" when its outcome median sits this many IQRs off all days
CONFLICT_KCAL = 500.0  # expenditure sources disagreeing by this much a day are a conflict
HISTORY_MIN_EPISODE_START = "2018-01-01"  # episodes before it predate regular weigh-ins (see the validation)

# ── materiality: points and trigger thresholds ───────────────────────────────────────────────────
POINTS_DEVIATION, POINTS_DEVIATION_STRONG = 1, 2
POINTS_CROSS_HISTORY, POINTS_MULTI_DOMAIN = 2, 1
POINTS_TREND, POINTS_TREND_INTERVAL_OPEN, POINTS_COMPOSITE = 2, 1, 3
POINTS_STREAK, POINTS_LOAD_ALERT, POINTS_ANOMALY = 1, 2, 1
#: THE MATERIALITY FIX (#6407). A recorded contextual event is material in itself. The prototype scored
#: the onset day of a rhythm episode with a new medication at 0, because the affected metrics were
#: excluded and nothing else crossed a cut-off; every reader of that package then wrote "nothing
#: material changed". Counted once per period however many stores recorded the event. Set at 2 so
#: that an event alone opens a note (`TRIGGER_NOTE_MIN_SCORE`) and does not by itself route the day to
#: a model (`TRIGGER_MODEL_MIN_SCORE`): recorded context is stated, conclusions are not drawn.
CONTEXT_EVENT_POINTS = 2
TRIGGER_NOTE_MIN_SCORE = 1  # a daily note exists at all (study: 45% of days)
TRIGGER_MODEL_MIN_SCORE = 3  # the days the study proposed shadowing a model on (study: 10% of days)
#: INTERPRETIVE EVENTS (#6394, owner amendment 2026-11-29) — the ONE place the class is defined. A recorded event
#: is always acknowledged and never by itself requires a model. It is INTERPRETIVE when it may change how the
#: surrounding data should be read: a clinical event, a medication record with a start date, a sick day (every
#: domain is excluded on it), and any event that excludes heart-rate-derived metrics (a heart-rate regime entry,
#: whose window end is the exit). A trip and the cycle-start bookkeeping row are ROUTINE. A new interpretive event
#: makes the period eligible for the offline shadow evaluation (`trigger.shadow_eligible`) even when the score is
#: under `TRIGGER_MODEL_MIN_SCORE`; `model_eligible` is unchanged. NOT YET EVENTS in this module, so not classified
#: here: a change of the nutrition plan or its targets, and a change of training phase (no dated store is read).
INTERPRETIVE_EVENT_KINDS = frozenset({"clinical_event", "medication_change", "sick_day"})


def is_interpretive_event(kind: str, affects: str) -> bool:
    return kind in INTERPRETIVE_EVENT_KINDS or affects == "hr"


#: The items the composite rule cites (one id a line: a secret scanner reads `key_lifts` beside a quoted id as a credential).
_COMPOSITE_CITES = (
    "T.weight_rate",
    "T.recovery",
    "T.sleep",
    "S.intake_14d",
    "T.lean_share",
    "T.key_lifts",
)
RESTATE_DAYS = 7  # a standing topic is said once, then again on change or after this many days
HISTORY_RESTATE_DAYS = 56  # the loss-episode history: once, then on change or after eight weeks
STANDING_PREFIXES = ("trend:", "admin:", "conflict:")
HISTORY_ID = "history:loss_episodes"

KEY_LIFTS = {"squat": "Squat (Barbell)", "bench": "Bench Press (Barbell)", "deadlift": "Deadlift (Barbell)"}
_LB_PER_KG = 2.20462
SLOPE_WINDOW_DAYS, SLOPE_CONFIDENCE = 28, 0.95

# ── privacy ──────────────────────────────────────────────────────────────────────────────────────
ARTEFACT_PRIVACY = "owner_private"
_TIER_LABEL = {
    field_tiers.TIER_PUBLIC: "public",
    field_tiers.TIER_OWNER_PUBLISHED: "owner_published",
    field_tiers.TIER_INTERNAL: "internal",
    field_tiers.TIER_OWNER_ONLY: "owner_only",
}
_TIER_RANK = {"public": 0, "owner_published": 1, "internal": 2, "owner_only": 3}


def privacy_of(*pairs: tuple[str, Optional[str]]) -> str:
    """The most restrictive registry tier across `(source, field)` pairs. A source-level tier and a
    field-level one are both read; an unknown tier reads as owner-only (fail closed)."""
    worst = "public"
    for source, fld in pairs:
        for tier in (field_tiers.source_tier_of(source), field_tiers.tier_of(source, fld) if fld else field_tiers.TIER_PUBLIC):
            label = _TIER_LABEL.get(tier, "owner_only")
            if _TIER_RANK[label] > _TIER_RANK[worst]:
                worst = label
    return worst


# ── metrics: (source, stored field, heart-rate-derived) ──────────────────────────────────────────
METRICS: dict[str, tuple[str, str, bool]] = {
    "rec": ("whoop", "recovery_score", True),
    "hrv": ("whoop", "hrv", True),
    "rhr": ("whoop", "resting_heart_rate", True),
    "strain": ("whoop", "strain", True),
    "sleep_h": ("whoop", "sleep_duration_hours", False),
    "sleep_eff": ("whoop", "sleep_efficiency_percentage", False),
    "onset": ("whoop", "sleep_start", False),
    "wt": ("withings", "weight_lbs", False),
    "ffm": ("withings", "fat_free_mass_lbs", False),
    "dW": ("withings", "weight_lbs", False),
    "steps": ("apple_health", "steps", False),
    "burn": ("apple_health", "active_calories", False),
    "kcal": ("macrofactor", "total_calories_kcal", False),
    "prot": ("macrofactor", "total_protein_g", False),
    "sodium": ("macrofactor", "total_sodium_mg", False),
    "eve_kcal": ("macrofactor", "food_log", False),
    "last_meal": ("macrofactor", "food_log", False),
    "vol": ("hevy", "total_volume_kg", False),
    "lift": ("hevy", "total_volume_kg", False),
    "sets": ("hevy", "exercises", False),
    "habit": ("habitify", "completion_pct", False),
    "acwr": ("computed_metrics", "acwr", True),
}

# ── as-of: (stamp fields in order, fallback when the last write is after as_of) ──────────────────
# The stamps are LAST-WRITE stamps. `event:<field>` keeps a rewritten row when its own measurement
# time is at or before as_of; `day_closed` keeps it when its day ended before as_of's Pacific day.
# Either way the row is marked uncertain. None = a rewritten row is dropped (its as-of content cannot
# be known: a food row re-exported later holds a different day).
ARRIVAL: dict[str, tuple[tuple[str, ...], Optional[str]]] = {
    "whoop": (("ingested_at",), "event:sleep_end"),
    "withings": (("ingested_at", "captured_at"), "event:measurement_time_utc"),
    "apple_health": (("webhook_ingested_at", "ingested_at"), "day_closed"),
    "macrofactor": (("ingested_at",), None),
    "hevy": (("ingested_at",), "event:end_time"),
    "habitify": (("ingested_at", "updated_at"), "day_closed"),
    "eightsleep": (("ingested_at",), "day_closed"),
    "computed_metrics": (("computed_at",), None),
    "anomalies": (("updated_at",), None),
    "sick_days": (("logged_at",), None),
    "travel": (("created_at", "logged_at", "updated_at"), None),
    "clinical": (("updated_at",), None),
    "nutrition_titration": (("decided_on",), None),
    "weight_episodes": (("computed_at",), "day_closed"),
    "weekly_correlations": (("computed_at",), None),
    "hypotheses": (("created_at",), None),
}
SOURCES = tuple(ARRIVAL)

#: Why a source's point-in-time state cannot be fully reconstructed in a replay. Every one of these is
#: a property of the store (it keeps the last write, not the history), so the only cure is to capture
#: the package when it is generated (`snapshot`). A live build has none of these gaps.
AS_OF_LIMITS: dict[str, str] = {
    "whoop": "rows are re-ingested for about three days; a rewritten row is read as stored now, kept because its sleep ended before as_of",
    "withings": "a rewritten weigh-in row is read as stored now, kept because its measurement time precedes as_of; rows before 2026 carry no arrival stamp",
    "apple_health": "the day's row accumulates through the day and after; the step count as it stood at as_of is not stored",
    "macrofactor": "a food day re-imported after as_of is dropped (its earlier content is overwritten), so a day that was partly known at as_of reads as missing",
    "hevy": "a session edited after as_of is read as stored now, kept because it ended before as_of",
    "habitify": "the day's row is rewritten for several days; completion as it stood at as_of is not stored",
    "eightsleep": "rows rewritten after as_of are read as stored now",
    "computed_metrics": "rows are recomputed in place; one recomputed after as_of is dropped, so the load ratio, its alert and the protein floor may be absent",
    "anomalies": "the verdict row is updated in place; one updated after as_of is dropped",
    "sick_days": "a sick day logged after as_of is not read; a cleared one is read as cleared now",
    "travel": "trip rows carry no reliable arrival stamp",
    "clinical": "the clinical record is loaded in bulk; its stamp is the load time, not when an event became known",
    "nutrition_titration": "the decision carries a day, not an instant",
    "weight_episodes": "every row is recomputed weekly from the full weigh-in history; read as stored now",
    "weekly_correlations": "only rows computed before as_of are read",
    "hypotheses": "verdicts are updated in place; the verdict as it stood at as_of is not stored",
    "hr_regime": "a code registry of dated markers with no arrival time: a marker is treated as known from its own date",
}

# ── pre-registered lagged relationships: (id, x, y, lag days x→y, reading) ───────────────────────
# The family is fixed at sixteen; BH-FDR corrects across all of it. Adding a pair changes every
# adjusted p and is a pre-registration change, not a tweak.
RELATIONSHIPS: tuple[tuple[str, str, str, int, str], ...] = (
    ("R.sleep_rec", "sleep_h", "rec", 0, "sleep duration and same-morning recovery"),
    ("R.onset_rec", "onset", "rec", 0, "sleep onset time and same-morning recovery"),
    ("R.strain_rec1", "strain", "rec", 1, "day strain and next-morning recovery"),
    ("R.strain_rec2", "strain", "rec", 2, "day strain and recovery two mornings later"),
    ("R.lift_rec1", "lift", "rec", 1, "lifting volume and next-morning recovery"),
    ("R.steps_rec1", "steps", "rec", 1, "steps and next-morning recovery"),
    ("R.steps_dW1", "steps", "dW", 1, "steps and next-morning weight change"),
    ("R.kcal_dW1", "kcal", "dW", 1, "calories and next-morning weight change"),
    ("R.sodium_dW1", "sodium", "dW", 1, "sodium and next-morning weight change"),
    ("R.lift_dW1", "lift", "dW", 1, "lifting volume and next-morning weight change"),
    ("R.evekcal_sleep", "eve_kcal", "sleep_h", 1, "calories after 19:00 and that night's sleep duration"),
    ("R.lastmeal_eff", "last_meal", "sleep_eff", 1, "time of last meal and that night's sleep efficiency"),
    ("R.prot_rec1", "prot", "rec", 1, "protein and next-morning recovery"),
    ("R.kcal_rec1", "kcal", "rec", 1, "calories and next-morning recovery"),
    ("R.sleep_steps", "sleep_h", "steps", 0, "sleep duration and steps that day"),
    ("R.steps_sleep1", "steps", "sleep_h", 1, "steps and that night's sleep duration"),
)

# ── judged domains: (id, metric, label, unit, anchored on the morning, reports by a day-scope send) ──
# Nutrition does not normally report by a morning send (a manual export every few days: the study
# found the day's food known at send time on 26 of 80 days), so at day scope its absence does not by
# itself block a "no meaningful change" verdict; it is still listed as not assessed. At week scope
# every judged domain normally reports.
DOMAINS: tuple[tuple[str, str, str, str, bool, bool], ...] = (
    ("D.sleep", "sleep_h", "sleep last night", "h", True, True),
    ("D.recovery", "rec", "recovery this morning", "", True, True),
    ("D.hrv", "hrv", "HRV this morning", "ms", True, True),
    ("D.rhr", "rhr", "resting heart rate this morning", "bpm", True, True),
    ("D.weight", "wt", "weight", "lb", True, True),
    ("D.steps", "steps", "steps", "", False, True),
    ("D.nutrition", "kcal", "food logged", "kcal", False, False),
)
#: Carried with a value and a baseline and NOT judged: the study set no deviation rule for them.
UNJUDGED_DOMAINS: tuple[tuple[str, str, str], ...] = (("D.training", "vol", "lifting"), ("D.habits", "habit", "habit completion"))


@dataclass(frozen=True)
class EvidenceInputs:
    """Everything a build reads. `rows[source]` are stored rows as plain dicts (the read layer's job);
    `said_before` is the consuming lane's memory of what it has already communicated."""

    rows: Mapping[str, Sequence[Mapping[str, Any]]]
    experiment_start: str
    goal_weight_lbs: Optional[float] = None
    hr_markers: Sequence[Mapping[str, Any]] = hr_regime.HR_REGIME_MARKERS
    said_before: Sequence[Mapping[str, Any]] = field(default_factory=tuple)


# ── small helpers ────────────────────────────────────────────────────────────────────────────────
def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(x: Optional[float], nd: int = 1) -> Optional[float]:
    return None if x is None else round(float(x), nd)


def _q(vals: Sequence[float], p: float) -> float:
    v = sorted(vals)
    k = (len(v) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def _row_day(r: Mapping[str, Any]) -> Optional[date]:
    raw = r.get("date") or (str(r.get("sk", ""))[5:15] if str(r.get("sk", "")).startswith("DATE#") else None)
    return parse_day_key(str(raw)[:10]) if raw else None


def _as_of(value: Any) -> datetime:
    dt = value if isinstance(value, datetime) else parse_iso_utc(value)
    if dt is None or dt.tzinfo is None:
        raise ValueError(f"as_of must be a timezone-aware instant, got {value!r}")
    return dt


def _confidence(n: int, minimum: int) -> str:
    """`insufficient` under the minimum, `low` under twice it, else `moderate`. Never `high`: every
    cut-off here is hand-set."""
    return "insufficient" if n < minimum else "low" if n < 2 * minimum else "moderate"


def filter_as_of(source: str, rows: Iterable[Mapping[str, Any]], as_of: datetime) -> tuple[list[dict], dict]:
    """The rows of `source` readable at `as_of`, each a copy with `_aou` True when its as-of content
    is uncertain, and `{kept, uncertain, dropped}`. `dropped` counts rows of days up to as_of whose
    last write is after it: either they arrived later (correctly unknown) or they were rewritten (their
    earlier content is lost) — the store cannot say which. Tombstoned rows are never read."""
    stamps, fallback = ARRIVAL.get(source, ((), None))
    today = as_of.astimezone(PACIFIC).date()
    kept: list[dict] = []
    meta = {"kept": 0, "uncertain": 0, "dropped": 0}
    for r in rows or ():
        if not isinstance(r, Mapping) or r.get("tombstone"):
            continue
        day = _row_day(r)
        if day is not None and day > today:
            continue  # a day after as_of: not yet lived, so not a gap in what could be known
        stamp = next((s for s in (parse_iso_utc(r.get(f)) for f in stamps) if s is not None), None)
        uncertain = False
        if stamp is None:
            uncertain = True
        elif stamp > as_of:
            ok = False
            if fallback and fallback.startswith("event:"):
                ev = parse_iso_utc(r.get(fallback[6:]))
                ok = ev is not None and ev <= as_of
            elif fallback == "day_closed":
                ok = day is not None and day < today
            if not ok:
                meta["dropped"] += 1
                continue
            uncertain = True
        row = dict(r)
        row["_aou"] = uncertain
        kept.append(row)
        meta["kept"] += 1
        meta["uncertain"] += int(uncertain)
    return kept, meta


def food_day_state(rec: Optional[Mapping[str, Any]], day: Optional[str] = None, last_arrival_day: Optional[str] = None) -> str:
    """`complete` / `partial` / `missing` for one stored food row, by THE shared rule.

    The seam for #6406: when `health.nutrition_logging.day_state` exists it decides (and is given the
    day and the newest export's arrival day); until then main's predicates do — a missing or stub row
    is missing, a partial export is partial, anything else complete."""
    shared = getattr(nutrition_logging, "day_state", None)
    if shared is not None:
        return str(shared(rec, day, last_arrival_day))
    if not isinstance(rec, Mapping) or not rec or rec.get("tombstone") or nutrition_logging.is_stub(rec):
        return "missing"
    return "partial" if nutrition_logging.is_partial_export(rec) else "complete"


def min_complete_food_days(window_days: int = 7) -> int:
    shared = getattr(nutrition_logging, "min_complete_days", None)
    return int(shared(window_days)) if shared is not None else max(1, MIN_COMPLETE_FOOD_DAYS_OF_7 * window_days // 7)


# ── the record as it could be read at as_of ──────────────────────────────────────────────────────
class _Known:
    def __init__(self, inputs: EvidenceInputs, as_of: datetime):
        self.as_of = as_of
        self.M = as_of.astimezone(PACIFIC).date()  # the Pacific day of the send
        self.D = self.M - timedelta(days=1)  # the data day
        start = parse_day_key(str(inputs.experiment_start)[:10])
        if start is None:
            raise ValueError(f"experiment_start is not a day key: {inputs.experiment_start!r}")
        self.start = start
        self.goal = _num(inputs.goal_weight_lbs)
        self.markers = [m for m in inputs.hr_markers if str(m.get("date", "")) <= self.M.isoformat()]
        self.said = [dict(s) for s in inputs.said_before or ()]
        self.rows: dict[str, list[dict]] = {}
        self.as_of_meta: dict[str, dict] = {}
        for source in SOURCES:
            kept, self.as_of_meta[source] = filter_as_of(source, inputs.rows.get(source) or (), as_of)
            self.rows[source] = sorted(kept, key=lambda r: str(r.get("sk", "")))  # row order never reaches the bytes
        self.v: dict[str, dict[date, float]] = {k: {} for k in METRICS}
        self.uncertain: set[str] = set()  # metrics with at least one uncertain row behind them
        self.food_state: dict[date, str] = {}
        self.sessions: dict[date, list[str]] = {}
        self.e1rm: dict[str, dict[date, float]] = {k: {} for k in KEY_LIFTS}
        self.acwr_alert: dict[date, bool] = {}
        self.anomaly: dict[date, str] = {}
        self.kcal_target: Optional[float] = None
        self.protein_floor: Optional[float] = None
        self._band: tuple[Optional[float], Optional[float]] = (None, None)
        self._load()
        self.events = _context_events(self)
        # days on which a metric is not interpreted, and days a baseline may not average
        every = {d for e in self.events if e["affects"] == "all" for d in e["days"]}
        hr_days = {d for e in self.events if e["affects"] == "hr" for d in e["days"]}
        af = {d for d in (parse_day_key(x) for x in hr_regime.af_days(self.rows["eightsleep"], self.rows["withings"])) if d is not None}
        latest = hr_regime.latest_marker(self.M.isoformat(), self.markers)
        self.regime_floor: Optional[date] = parse_day_key(hr_regime.window_end(latest)) if latest else None
        self.no_interp = {name: (every | hr_days if hr else every) for name, (_s, _f, hr) in METRICS.items()}
        self.no_base = {name: (every | hr_days | af if hr else every) for name, (_s, _f, hr) in METRICS.items()}

    def _mark(self, name: str, row: Mapping[str, Any]) -> None:
        if row.get("_aou"):
            self.uncertain.add(name)

    def _load(self) -> None:
        v = self.v
        for r in self.rows["whoop"]:
            day = _row_day(r)
            if day is None or len(str(r.get("sk", "DATE#0000-00-00"))) != 15:
                continue  # workout sub-rows share the partition
            for name in ("rec", "hrv", "rhr", "strain", "sleep_h", "sleep_eff"):
                x = _num(r.get(METRICS[name][1]))
                if x is not None:
                    v[name][day] = x
                    self._mark(name, r)
            onset = parse_iso_utc(r.get("sleep_start"))
            if onset is not None:
                local = onset.astimezone(PACIFIC).replace(tzinfo=None)
                v["onset"][day] = (local - datetime.combine(day, datetime.min.time())).total_seconds() / 3600.0
                self._mark("onset", r)
        for r in self.rows["withings"]:
            day, w = _row_day(r), _num(r.get("weight_lbs"))
            if day is None or not w:
                continue
            v["wt"][day] = w
            self._mark("wt", r)
            self._mark("dW", r)
            ffm = _num(r.get("fat_free_mass_lbs"))
            if ffm:
                v["ffm"][day] = ffm
        for r in self.rows["apple_health"]:
            day = _row_day(r)
            if day is None:
                continue
            steps, act, bas = _num(r.get("steps")), _num(r.get("active_calories")), _num(r.get("basal_calories"))
            if steps is not None:
                v["steps"][day] = steps
                self._mark("steps", r)
            if act is not None and bas is not None and bas > 1000 and r.get("watch_last_reading_epoch_apple"):
                v["burn"][day] = act + bas  # watch-worn days only
        food = {d: r for r in self.rows["macrofactor"] if (d := _row_day(r)) is not None}
        arrivals = [parse_iso_utc(r.get("ingested_at")) for r in food.values()]
        last_arrival = max((a for a in arrivals if a is not None), default=None)
        last_day = last_arrival.astimezone(PACIFIC).date().isoformat() if last_arrival else None
        day = self.start
        while day <= self.D:
            self.food_state[day] = food_day_state(food.get(day), day.isoformat(), last_day)
            day += timedelta(days=1)
        for day, r in food.items():
            if self.food_state.get(day) != "complete":
                continue
            for name in ("kcal", "prot", "sodium"):
                x = _num(r.get(METRICS[name][1]))
                if x is not None:
                    v[name][day] = x
            if day not in v["kcal"]:
                self.food_state[day] = "missing"  # a row with no calorie total is not a day's intake
                continue
            eve, last = 0.0, None
            for item in r.get("food_log") or ():
                t = str((item or {}).get("time") or "")
                if len(t) >= 2 and t[:2].isdigit():
                    hour = int(t[:2]) + (int(t[3:5]) / 60.0 if len(t) >= 5 and t[3:5].isdigit() else 0.0)
                    c = _num(item.get("calories_kcal")) or 0.0
                    if c >= 100:
                        last = hour if last is None else max(last, hour)
                    if hour >= 19:
                        eve += c
            v["eve_kcal"][day] = eve
            if last is not None:
                v["last_meal"][day] = last
        for r in self.rows["hevy"]:
            day = _row_day(r)
            if day is None:
                continue
            work = 0
            for ex in r.get("exercises") or ():
                best = None
                for s in (ex or {}).get("sets") or ():
                    reps, kg = _num(s.get("reps")), _num(s.get("weight_kg"))
                    if s.get("type") == "warmup" or not reps or not kg:
                        continue
                    work += 1
                    if reps <= 10:
                        est = kg * _LB_PER_KG * (1 + reps / 30.0)  # Epley
                        best = est if best is None else max(best, est)
                for key, name in KEY_LIFTS.items():
                    if ex.get("name") == name and best:
                        self.e1rm[key][day] = max(best, self.e1rm[key].get(day, 0.0))
            if work >= 3:  # a lifting session, not a cardio- or stretch-only entry
                v["vol"][day] = v["vol"].get(day, 0.0) + (_num(r.get("total_volume_kg")) or 0.0) * _LB_PER_KG
                v["sets"][day] = v["sets"].get(day, 0.0) + work
                self.sessions.setdefault(day, []).append(" ".join(str(r.get("title", "")).split(" - ")[:2]))
                self._mark("vol", r)
        for r in self.rows["habitify"]:
            day, pct = _row_day(r), _num(r.get("completion_pct"))
            if day is not None and pct is not None:
                v["habit"][day] = pct * 100.0
                self._mark("habit", r)
        for r in sorted(self.rows["computed_metrics"], key=lambda x: str(x.get("sk", ""))):
            day = _row_day(r)
            if day is None:
                continue
            acwr = _num(r.get("acwr"))
            if acwr is not None:
                v["acwr"][day] = acwr
            self.acwr_alert[day] = bool(r.get("acwr_alert"))
            self.protein_floor = _num(r.get("protein_g_floor")) or self.protein_floor
        for r in self.rows["anomalies"]:
            day = _row_day(r)
            if day is not None and r.get("severity"):
                self.anomaly[day] = str(r["severity"])
        for r in sorted(self.rows["nutrition_titration"], key=lambda x: str(x.get("sk", ""))):
            band = (r.get("inputs") or {}).get("band") or {}
            if _num(band.get("floor_lb_wk")) is not None and _num(band.get("ceiling_lb_wk")) is not None:
                self._band = (_num(band.get("floor_lb_wk")), _num(band.get("ceiling_lb_wk")))
            self.kcal_target = _num(r.get("kcal")) or self.kcal_target
        for day, w in v["wt"].items():
            prev = v["wt"].get(day - timedelta(days=1))
            if prev is not None:
                v["dW"][day] = w - prev
        day = self.start
        while day <= self.D:  # a day with no session lifted nothing: zero is a value for `lift`
            v["lift"][day] = v["vol"].get(day, 0.0)
            day += timedelta(days=1)

    # ── baselines ──
    def window(self, name: str, ref: date, n_days: int) -> list[float]:
        """Values in the `n_days` before `ref` (ref excluded), this experiment cycle only, minus the
        days a baseline may not average; a heart-rate-derived metric is also cut at the newest regime
        marker (`hr_regime.baseline_window`), so two regimes are never averaged. The marker's own
        re-baselining window is not baseline either (stricter than `hr_regime.baseline_values`, which
        counts it): a new baseline is `insufficient_evidence` until it holds `MIN_BASE_N` mornings."""
        lo = max(ref - timedelta(days=n_days), self.start)
        if METRICS[name][2]:
            eff, _ = hr_regime.baseline_window(lo.isoformat(), ref.isoformat(), self.markers)
            lo = max(lo, parse_day_key(eff) or lo)
        skip = self.no_base[name]
        return [x for d, x in self.v[name].items() if lo <= d < ref and d not in skip]

    def base(self, name: str, ref: date, value: Optional[float]) -> dict:
        out: dict[str, Any] = {"v": _r(value, 1)}
        for w in (28, 90):
            vals = self.window(name, ref, w)
            out[f"n{w}"] = len(vals)
            out[f"med{w}"] = _r(statistics.median(vals), 1) if len(vals) >= MIN_BASE_N else None
        vals = self.window(name, ref, 28)
        z = None
        if value is not None and len(vals) >= MIN_BASE_N:
            med = statistics.median(vals)
            mad = statistics.median([abs(x - med) for x in vals]) * 1.4826
            if mad > 0:
                z = (value - med) / mad
        out["z"] = _r(z, 1)
        return out

    def usable(self, name: str, day: date) -> bool:
        """May `name` on `day` enter a relationship or an analogue outcome? Never on an excluded day;
        a heart-rate-derived metric only after the newest regime marker's re-baselining window."""
        if day not in self.v[name] or day in self.no_base[name] or day < self.start:
            return False
        return not (METRICS[name][2] and self.regime_floor is not None and day <= self.regime_floor)


# ── contextual events: the existing stores, nothing new ──────────────────────────────────────────
def _context_events(K: _Known) -> list[dict]:
    """Every recorded contextual event readable at as_of, oldest first.

    Stores read: `sick_days` (one row a day), `travel` (TRIP# rows with a start and an end),
    `clinical` EVENT# rows (a dated clinical event) and MED# rows that carry a start date (a
    medication change), `health.hr_regime.HR_REGIME_MARKERS` (a dated heart-rate regime change; a code
    registry with no arrival stamp, so always `as_of_uncertain`), and the experiment-cycle start.
    `affects` is `all` (no domain is interpreted on those days), `hr` (heart-rate-derived metrics are
    not, through the marker's re-baselining window) or `none`. Free text from the stores (a sick-day
    reason, an event title, a medication name) is NOT copied: the kind and the date are."""
    out: list[dict] = []

    def add(eid: str, kind: str, day: Optional[date], through: Optional[date], affects: str, sources: tuple, uncertain: bool) -> None:
        if day is None or day > K.M:
            return
        end = min(through or day, K.M)
        days = [day + timedelta(days=i) for i in range((end - day).days + 1)]
        out.append(
            {
                "id": eid,
                "kind": kind,
                "date": day.isoformat(),
                "through": end.isoformat(),
                "affects": affects,
                "days": days,
                "sources": sources,
                "uncertain": uncertain,
            }
        )

    for r in K.rows["sick_days"]:
        if not r.get("cleared_at"):
            d = _row_day(r)
            add(f"C.event.sick_day.{d}", "sick_day", d, None, "all", ("sick_days",), bool(r.get("_aou")))
    for r in K.rows["travel"]:
        if str(r.get("sk", "")).startswith("TRIP#"):
            s, e = parse_day_key(str(r.get("start_date") or "")[:10]), parse_day_key(str(r.get("end_date") or "")[:10])
            add(f"C.event.travel.{s}", "travel", s, e or K.M, "all", ("travel",), bool(r.get("_aou")))
    seen: dict[str, int] = {}
    for r in K.rows["clinical"]:
        sk = str(r.get("sk", ""))
        if sk.startswith("EVENT#"):
            kind, d = "clinical_event", parse_day_key(str(r.get("date") or sk.split("#")[1])[:10])
        elif sk.startswith("MED#") and (r.get("start_date") or r.get("date")):
            kind, d = "medication_change", parse_day_key(str(r.get("start_date") or r.get("date"))[:10])
        else:
            continue
        key = f"C.event.{kind}.{d}"
        seen[key] = seen.get(key, 0) + 1
        add(f"{key}.{seen[key]}", kind, d, None, "none", ("clinical",), bool(r.get("_aou")))
    for m in K.markers:
        d = parse_day_key(str(m.get("date"))[:10])
        add(
            f"C.event.hr_regime.{d}",
            str(m.get("kind") or "hr_regime_change"),
            d,
            parse_day_key(hr_regime.window_end(m)),
            "hr",
            ("hr_regime",),
            True,
        )
    add(f"C.event.cycle_start.{K.start}", "experiment_cycle_start", K.start, None, "none", ("experiment",), True)
    return sorted(out, key=lambda e: (e["date"], e["id"]))


def _period(K: _Known, scope: str) -> tuple[date, date]:
    """The days an event must fall on to be NEW at this scope: the data day and the send morning for a
    day, the seven days ending on the data day (and the send morning) for a week."""
    return (K.D if scope == SCOPE_DAY else K.D - timedelta(days=6)), K.M


# ── relationships ────────────────────────────────────────────────────────────────────────────────
def _relationship_rows(K: _Known, end: date) -> list[dict]:
    rows = []
    for rid, x, y, lag, text in RELATIONSHIPS:
        xs, ys = [], []
        for d in sorted(K.v[x]):
            d2 = d + timedelta(days=lag)
            if d2 > end + timedelta(days=1) or not K.usable(x, d) or not K.usable(y, d2):
                continue
            xs.append(K.v[x][d])
            ys.append(K.v[y][d2])
        n = len(xs)
        row: dict[str, Any] = {"id": rid, "x": x, "y": y, "lag_d": lag, "what": text, "n": n}
        if n < MIN_N_PAIRS:
            row.update(status="not_emitted", why=f"n={n} under the minimum {MIN_N_PAIRS}")
        else:
            rho = stats_core.spearman_rho(xs, ys)
            ne = stats_core.effective_sample_size(xs, ys)
            if rho is None or ne < MIN_N_EFF:
                row.update(status="not_emitted", why=f"effective n={_r(ne, 0)} under the minimum {MIN_N_EFF}")
            else:
                ci = stats_core.fisher_ci(rho, ne)
                row.update(
                    rho=_r(rho, 2),
                    n_eff=_r(ne, 0),
                    p=stats_core.pearson_p_value(rho, ne),
                    ci95=[_r(ci[0], 2), _r(ci[1], 2)] if ci else None,
                )
        rows.append(row)
    adj = stats_core.bh_fdr([r.get("p") if r.get("status") != "not_emitted" else None for r in rows])
    for r, a in zip(rows, adj):
        if r.get("status") == "not_emitted":
            continue
        r["p_fdr"] = _r(a, 3)
        ci = r.get("ci95")
        if a is not None and a < FDR_ALPHA and ci and (ci[0] > 0 or ci[1] < 0):
            r["status"] = "supported"
        elif r.get("p") is not None and r["p"] < FDR_ALPHA:
            r["status"] = "weak_uncorrected"
        else:
            r["status"] = "not_distinguishable"
    return rows


def _relationships(K: _Known) -> dict:
    now = _relationship_rows(K, K.D)
    stability: dict[str, list[str]] = {}
    for i in range(4):  # the same rows truncated at the last four week-ends
        Kp = _Truncated(K, K.D - timedelta(days=7 * i))
        for r in _relationship_rows(Kp, Kp.D):
            stability.setdefault(r["id"], []).append(r["status"])
    window = f"{K.start.isoformat()}..{K.D.isoformat()}"
    emitted, withheld = {}, []
    for r in now:
        if r["status"] == "not_emitted":
            withheld.append({"id": r["id"], "why": r["why"]})
            continue
        sx, sy = METRICS[r["x"]], METRICS[r["y"]]
        directed = r["status"] in ("supported", "weak_uncorrected")
        row = {
            "what": r["what"],
            "kind": "associative",
            "lag_d": r["lag_d"],
            "rho": r["rho"],
            "ci95": r["ci95"],
            "n": r["n"],
            "n_eff": r["n_eff"],
            "p_fdr": r["p_fdr"],
            "status": r["status"],
            "sign": (1 if r["rho"] > 0 else -1 if r["rho"] < 0 else 0) if directed else 0,
            "supported_at_week_ends": f"{stability[r['id']].count('supported')} of 4",
            "window": window,
            "confidence": "moderate" if r["status"] == "supported" else "low",
            "privacy": privacy_of((sx[0], sx[1]), (sy[0], sy[1])),
            "sources": sorted({sx[0], sy[0]}),
            **({"as_of_uncertain": True} if {r["x"], r["y"]} & K.uncertain else {}),
        }
        if not directed:  # nothing to state about it but that it was tested: no estimate is offered for quoting
            row = {k: v for k, v in row.items() if k not in ("what", "rho", "ci95", "p_fdr", "lag_d", "supported_at_week_ends", "sources")}
        emitted[r["id"]] = row
    return {
        "rule": (
            f"Spearman over this cycle's days; emitted only at n>={MIN_N_PAIRS} and effective n>={MIN_N_EFF}; supported = BH-FDR p<{FDR_ALPHA} "
            f"across all {len(RELATIONSHIPS)} pre-registered pairs and an interval excluding 0; associative, never causal; sign 0 = no direction may be stated"
        ),
        "family_size": len(RELATIONSHIPS),
        "rows": emitted,
        "not_emitted": withheld,
    }


class _Truncated(_Known):
    """`K` as it stood at an earlier data day: the same as-of rows, cut by date. Used for the
    stability of a relationship and for the plan-band state on earlier days."""

    def __init__(self, K: _Known, end: date):  # noqa: D401 — deliberately not calling super().__init__
        self.__dict__.update(K.__dict__)
        self.D, self.M = end, end + timedelta(days=1)
        self.v = {name: {d: x for d, x in ser.items() if d <= (self.M if name in _MORNING else end)} for name, ser in K.v.items()}


_MORNING = frozenset({"rec", "hrv", "rhr", "sleep_h", "sleep_eff", "onset", "wt", "ffm", "dW"})


# ── weight rate against the plan band ────────────────────────────────────────────────────────────
def _weight_rate(K: _Known, end: date) -> Optional[dict]:
    """`health.weight_trend.weight_trajectory` over the as-of weigh-ins. The plan band is read for a
    categorical state only: its figures are never emitted (owner ruling)."""
    series = [(d.isoformat(), w) for d, w in K.v["wt"].items() if K.start <= d <= end]
    recent = [s for s in series if s[0] > (end - timedelta(days=SLOPE_WINDOW_DAYS)).isoformat()]
    if len(recent) < 10:
        return None
    ref = datetime.combine(end, datetime.min.time())
    t = weight_trend.weight_trajectory(
        series, K.v["wt"][max(K.v["wt"])], K.goal, ref_dt=ref, window_days=SLOPE_WINDOW_DAYS, confidence=SLOPE_CONFIDENCE
    )
    lo, hi = t.get("weekly_rate_ci_low"), t.get("weekly_rate_ci_high")
    if lo is None or hi is None:
        return None
    out = {
        "lb_per_wk": t["weekly_rate_lbs"],
        "ci95": [lo, hi],
        "n": len(recent),
        "window": f"{SLOPE_WINDOW_DAYS}d to {end.isoformat()}",
        "provisional": bool(t["rate_provisional"]),
    }
    floor, ceiling = K._band
    if floor is not None and ceiling is not None:
        loss, loss_lo, loss_hi = -t["weekly_rate_lbs"], -hi, -lo
        out["vs_plan_band"] = "faster_than_band" if loss > ceiling else "slower_than_band" if loss < floor else "within_band"
        out["interval_clear_of_band"] = bool(loss_lo > ceiling or loss_hi < floor)
    return out


def _band_run(K: _Known, state: Optional[str], limit: int = 7) -> int:
    """Consecutive data days ending on D with the same plan-band state, counted up to `limit`."""
    if not state:
        return 0
    run = 1
    while run < limit:
        prev = _weight_rate(_Truncated(K, K.D - timedelta(days=run)), K.D - timedelta(days=run))
        if not prev or prev.get("vs_plan_band") != state:
            break
        run += 1
    return run


# ── trends, streaks ──────────────────────────────────────────────────────────────────────────────
def _blocks(K: _Known, name: str, end: date, n_blocks: int, agg: str = "mean") -> list[list]:
    """`n_blocks` seven-day blocks ending on `end`, oldest first: `[value, n usable days, n excluded]`."""
    out = []
    for b in range(n_blocks - 1, -1, -1):
        e = end - timedelta(days=7 * b)
        days = [e - timedelta(days=i) for i in range(7)]
        skip = [
            d
            for d in days
            if d in K.no_interp[name] or (METRICS[name][2] and K.regime_floor is not None and d <= K.regime_floor and d in K.v[name])
        ]
        vals = [K.v[name][d] for d in days if d in K.v[name] and d not in skip and d >= K.start]
        if agg == "sum":
            out.append([_r(sum(vals), 0), len(vals), len(skip)])
        else:
            out.append([_r(sum(vals) / len(vals), 1) if vals else None, len(vals), len(skip)])
    return out


_TREND_METRICS = (
    ("T.recovery", "rec", "mean"),
    ("T.sleep", "sleep_h", "mean"),
    ("T.steps", "steps", "mean"),
    ("T.kcal", "kcal", "mean"),
    ("T.protein", "prot", "mean"),
    ("T.lift_volume", "vol", "sum"),
)


def _trends(K: _Known, scope: str) -> dict:
    D = K.D
    n_blocks = 4 if scope == SCOPE_DAY else 8
    T: dict[str, Any] = {}
    wr = _weight_rate(K, K.M if K.M in K.v["wt"] else D)
    rate: dict[str, Any] = {"what": f"{SLOPE_WINDOW_DAYS}-day weight slope (least squares, block-bootstrap interval)"}
    if wr:
        rate.update(wr)
        rate["consecutive_days_in_state"] = _band_run(K, wr.get("vs_plan_band"))
        rate["confidence"] = "low" if wr["provisional"] else _confidence(wr["n"], MIN_BASE_N)
    else:
        rate.update(
            n=sum(1 for d in K.v["wt"] if d > D - timedelta(days=SLOPE_WINDOW_DAYS)),
            window=f"{SLOPE_WINDOW_DAYS}d to {D.isoformat()}",
            confidence="insufficient",
        )
    rate.update(privacy=privacy_of(("withings", "weight_lbs"), ("nutrition_titration", None)), sources=["withings", "nutrition_titration"])
    T["T.weight_rate"] = rate
    for tid, name, agg in _TREND_METRICS:
        end = K.M if name in _MORNING and K.M in K.v[name] else D
        blocks = _blocks(K, name, end, n_blocks, agg)
        n = sum(b[1] for b in blocks)
        src, fld, _hr = METRICS[name]
        T[tid] = {
            "what": f"{name}, seven-day {'totals' if agg == 'sum' else 'means'} oldest to newest as [value, usable days, excluded days]",
            "blocks": blocks,
            "n": n,
            "window": f"{7 * n_blocks}d to {end.isoformat()}",
            "confidence": _confidence(n, MIN_BASE_N),
            "privacy": privacy_of((src, fld)),
            "sources": [src],
        }
    lifts = {}
    for key in KEY_LIFTS:
        ser = sorted((d, x) for d, x in K.e1rm[key].items() if K.start <= d <= D)[-6:]
        if ser:
            lifts[key] = [[d.isoformat()[5:], _r(x, 0)] for d, x in ser]
    n_l = sum(len(s) for s in lifts.values())
    T["T.key_lifts"] = {
        "what": "estimated one-rep max (Epley, best working set of ten reps or fewer) at the last sessions of each lift, lb",
        "sessions": lifts,
        "n": n_l,
        "window": f"last six sessions of each lift to {D.isoformat()}",
        "confidence": _confidence(n_l, 6),
        "privacy": privacy_of(("hevy", None)),
        "sources": ["hevy"],
    }
    end_w = K.M if K.M in K.v["wt"] else D

    def med7(name: str, e: date) -> Optional[float]:
        vals = [K.v[name][e - timedelta(days=i)] for i in range(7) if (e - timedelta(days=i)) in K.v[name]]
        return statistics.median(vals) if len(vals) >= 4 else None

    w1, w0, f1, f0 = med7("wt", end_w), med7("wt", end_w - timedelta(days=28)), med7("ffm", end_w), med7("ffm", end_w - timedelta(days=28))
    lean: dict[str, Any] = {
        "what": "share of the 28-day weight change that bioimpedance assigns to fat-free mass (noisy, hydration-sensitive)",
        "window": f"28d to {end_w.isoformat()}",
    }
    if w1 is not None and w0 is not None and f1 is not None and f0 is not None and (w0 - w1) > 2:
        lean.update(
            weight_change_lb=_r(w1 - w0, 1),
            fat_free_change_lb=_r(f1 - f0, 1),
            lean_share_pct=_r(100 * (f0 - f1) / (w0 - w1), 0),
            n=8,
            confidence="low",
        )
    else:
        lean.update(n=0, confidence="insufficient")
    lean.update(privacy=privacy_of(("withings", "fat_free_mass_lbs")), sources=["withings"])
    T["T.lean_share"] = lean
    return T


def _streaks(K: _Known) -> dict:
    D, M, v = K.D, K.M, K.v
    S: dict[str, Any] = {}

    def item(what: str, n: int, window: str, sources: list, pairs: tuple, **extra: Any) -> dict:
        return {
            "what": what,
            "n": n,
            "window": window,
            "confidence": "moderate",
            "privacy": privacy_of(*pairs),
            "sources": sources,
            **extra,
        }

    gap, d = 0, D
    while d >= K.start and K.food_state.get(d) != "complete":
        gap += 1
        d -= timedelta(days=1)
    S["S.food_gap"] = item(
        "consecutive days up to the data day with no complete food day readable",
        gap,
        f"to {D.isoformat()}",
        ["macrofactor"],
        (("macrofactor", None),),
        days=gap,
    )
    end = M if M in v["sleep_h"] else D
    n, d = 0, end
    while d in v["sleep_h"] and v["sleep_h"][d] < 7.0:
        n += 1
        d -= timedelta(days=1)
    S["S.short_sleep"] = item(
        "consecutive nights under 7.0 h", n, f"to {end.isoformat()}", ["whoop"], (("whoop", "sleep_duration_hours"),), nights=n
    )
    n, d = 0, M
    while d not in v["wt"] and n < 30:
        n += 1
        d -= timedelta(days=1)
    S["S.no_weigh_in"] = item("days since the last weigh-in", n, f"to {M.isoformat()}", ["withings"], (("withings", "weight_lbs"),), days=n)
    s7 = sum(1 for i in range(7) if (D - timedelta(days=i)) in v["vol"])
    S["S.sessions_7d"] = item(
        "lifting sessions in the 7 days to the data day", s7, f"7d to {D.isoformat()}", ["hevy"], (("hevy", None),), sessions=s7
    )
    days14 = [D - timedelta(days=i) for i in range(14)]
    kc = [v["kcal"][d] for d in days14 if d in v["kcal"]]
    pr = [v["prot"][d] for d in days14 if d in v["prot"]]
    S["S.intake_14d"] = {
        "what": "complete food days in the 14 days to the data day (the shared day-state rule)",
        "n": len(kc),
        "window": f"14d to {D.isoformat()}",
        "confidence": _confidence(len(kc), min_complete_food_days(14)),
        "kcal_mean": _r(sum(kc) / len(kc), 0) if kc else None,
        "protein_mean_g": _r(sum(pr) / len(pr), 0) if pr else None,
        "kcal_target": K.kcal_target,
        "protein_floor_g": K.protein_floor,
        "food_days": {s: sum(1 for d in days14 if K.food_state.get(d) == s) for s in ("complete", "partial", "missing")},
        "privacy": privacy_of(("macrofactor", None), ("nutrition_titration", None)),
        "sources": ["macrofactor", "nutrition_titration", "computed_metrics"],
    }
    return S


# ── analogues: what followed the last times a condition held ─────────────────────────────────────
# (condition, metric, quantile, side, anchored on the morning). Cut-offs are the owner's own p10/p90
# over the last 90 days, needing 30 values. Descriptive counts and medians, not a tested effect.
_CONDITIONS = (
    ("high_steps", "steps", 0.9, "hi", False),
    ("low_steps", "steps", 0.1, "lo", False),
    ("high_strain", "strain", 0.9, "hi", False),
    ("low_kcal", "kcal", 0.1, "lo", False),
    ("high_kcal", "kcal", 0.9, "hi", False),
    ("short_sleep", "sleep_h", 0.1, "lo", True),
    ("late_onset", "onset", 0.9, "hi", True),
)
# outcome id, metric, lag days from the anchor, the deviation topic it speaks to
_OUTCOMES_DAY = (("rec_next", "rec", 1, "dev:rec"), ("dW_next", "dW", 1, "dev:weight_change"), ("sleep_next", "sleep_h", 1, "dev:sleep_h"))
_OUTCOMES_MORNING = (("rec_following", "rec", 1, None), ("sleep_following", "sleep_h", 1, None))


def _analogues(K: _Known) -> dict:
    out: dict[str, Any] = {}
    for cond, name, p, side, morning in _CONDITIONS:
        anchor = K.M if morning else K.D
        if anchor not in K.v[name] or anchor in K.no_interp[name]:
            continue
        vals = K.window(name, anchor, 90)
        if len(vals) < 30:
            continue
        cut = _q(vals, p)

        def holds(x: float) -> bool:
            return x >= cut if side == "hi" else x <= cut

        if not holds(K.v[name][anchor]):
            continue
        hits = [d for d in sorted(K.v[name]) if K.start <= d < anchor and K.usable(name, d) and holds(K.v[name][d])]
        src, fld, _hr = METRICS[name]
        row: dict[str, Any] = {
            "condition": f"{cond} on {anchor.isoformat()}",
            "n": len(hits),
            "window": f"{K.start.isoformat()}..{anchor.isoformat()}",
            "kind": "descriptive",
            "sources": [src],
            "privacy": privacy_of((src, fld)),
        }
        if len(hits) < MIN_ANALOGUES:
            row.update(confidence="insufficient", why=f"{len(hits)} earlier occurrence(s); minimum {MIN_ANALOGUES}")
            out[f"A.{cond}"] = row
            continue
        row["confidence"], row["followed_by"] = "low", {}
        for oid, om, lag, speaks_to in _OUTCOMES_MORNING if morning else _OUTCOMES_DAY:

            def outcome(d: date, om: str = om, lag: int = lag) -> Optional[float]:
                d2 = d + timedelta(days=lag)
                return K.v[om][d2] if K.usable(om, d2) else None

            got = [x for x in (outcome(h) for h in hits) if x is not None]
            every = [x for x in (outcome(K.start + timedelta(days=i)) for i in range((anchor - K.start).days)) if x is not None]
            if len(got) < MIN_ANALOGUES or not every:
                continue
            target = anchor + timedelta(days=lag)
            now = K.v[om].get(target) if target <= K.M and target not in K.no_interp[om] else None
            nd = 0 if om == "steps" else 1
            row["followed_by"][oid] = {
                "n": len(got),
                "median": _r(statistics.median(got), nd),
                "q25": _r(_q(got, 0.25), nd),
                "q75": _r(_q(got, 0.75), nd),
                "all_days_median": _r(statistics.median(every), nd),
                "all_days_n": len(every),
                "all_days_iqr": _r(_q(every, 0.75) - _q(every, 0.25), nd),
                "this_time": _r(now, nd),
                "speaks_to": speaks_to,
            }
            row["privacy"] = max(row["privacy"], privacy_of((METRICS[om][0], METRICS[om][1])), key=lambda t: _TIER_RANK[t])
        out[f"A.{cond}"] = row
    return out


# ── source conflicts ─────────────────────────────────────────────────────────────────────────────
def _conflicts(K: _Known, wr: Mapping[str, Any]) -> dict:
    """Do logged intake, measured expenditure and the scale agree, over the last 28 days? The scale's
    side is `health.tdee.tdee_from_trend` (3,500 kcal a pound is a convention). None of the three is
    ground truth, and the package says which is off only when the data can: it cannot."""
    D = K.D
    days = [D - timedelta(days=i) for i in range(28)]
    kc = [K.v["kcal"][d] for d in days if d in K.v["kcal"]]
    burn = [K.v["burn"][d] for d in days if d in K.v["burn"]]
    item: dict[str, Any] = {
        "what": "logged intake, watch-measured expenditure and the scale over the last 28 days",
        "n": len(kc),
        "window": f"28d to {D.isoformat()}",
        "complete_food_days": len(kc),
        "watch_days": len(burn),
        "privacy": privacy_of(("macrofactor", None), ("withings", "weight_lbs"), ("apple_health", "active_calories")),
        "sources": ["macrofactor", "withings", "apple_health"],
    }
    need = min_complete_food_days(28)
    rate = wr.get("lb_per_wk")
    if rate is None or len(kc) < need or len(burn) < need:
        item.update(confidence="insufficient", why=f"needs a weight slope and {need} complete food days and watch days of 28")
        return {"K.energy_balance": item}
    intake = sum(kc) / len(kc)
    back = tdee_core.tdee_from_trend(intake, rate) or {}
    watch = sum(burn) / len(burn)
    implied = _num(back.get("tdee"))
    if implied is None:
        item.update(confidence="insufficient", why="the scale-implied expenditure could not be computed")
        return {"K.energy_balance": item}
    item.update(
        confidence="low",
        logged_intake_kcal=_r(intake, 0),
        scale_implied_expenditure_kcal=_r(implied, 0),
        watch_expenditure_kcal=_r(watch, 0),
        watch_minus_scale_implied_kcal=_r(watch - implied, 0),
        loss_watch_and_log_would_predict_lb_wk=_r((watch - intake) * 7.0 / tdee_core.KCAL_PER_LB_FAT, 1),
        loss_on_the_scale_lb_wk=_r(-rate, 1),
        in_conflict=bool(abs(watch - implied) >= CONFLICT_KCAL),
        resolvable_from_data=False,
    )
    return {"K.energy_balance": item}


# ── personal history: the stored loss episodes, in the form their validation supports ────────────
def _history(K: _Known) -> dict:
    """Earlier loss episodes from the stored `weight_episodes` rows (`episode-detect`), descriptive.

    WHAT THE VALIDATION FOUND (2026-11-29, private): an episode's end is recorded only once the
    smoothed weight has risen 12 lb off its low, so "episodes followed by a regain" can never be
    fewer than all of them — it held at every threshold tried and is a property of the
    segmentation, not a finding. The regain figures are therefore NOT emitted. What the rows do
    support is how long and how fast earlier episodes ran, which is what is stated, with the current
    cycle placed against it and a question for the owner rather than a warning. The rows' `outcome`
    field has the same construction and is not read either. Their `confidence` field holds one fixed
    value on every row: a placeholder, never read as a rating of an episode (the item's own
    confidence is this module's, from the number of episodes). Rows before 2020 carry no reliable
    activity record, and no food log exists before late 2025, so no episode is comparable on how it
    was run. Owner ruling 2026-11-29: no regain or outcome statistic, and no alternative
    maintenance calculation, appears in any package."""
    eps = sorted(
        (
            r
            for r in K.rows["weight_episodes"]
            if r.get("type") == "loss"
            and HISTORY_MIN_EPISODE_START <= str(r.get("start_date", ""))
            and str(r.get("end_date", "9")) < K.start.isoformat()
        ),
        key=lambda r: str(r.get("start_date")),
    )
    weeks = [w for w in (_num(r.get("duration_wk")) for r in eps) if w is not None]
    rates = [x for x in (_num(r.get("rate_lb_wk")) for r in eps) if x is not None]
    item: dict[str, Any] = {
        "what": "earlier loss episodes of 15 lb or more in the stored record since 2018: how long and how fast they ran",
        "kind": "descriptive",
        "n": len(eps),
        "window": f"{HISTORY_MIN_EPISODE_START}..{K.start.isoformat()}",
        "privacy": privacy_of(("weight_episodes", None), ("withings", "weight_lbs")),
        "sources": ["weight_episodes"],
        "as_of_uncertain": True,
    }
    if len(eps) < MIN_ANALOGUES or len(weeks) < MIN_ANALOGUES:
        item.update(confidence="insufficient", why=f"{len(eps)} stored episode(s); minimum {MIN_ANALOGUES}")
        return {"H.loss_episodes": item}
    week_now = (K.D - K.start).days // 7 + 1
    longer = sum(1 for w in weeks if w > week_now)
    item.update(
        confidence="low",
        median_weeks=_r(statistics.median(weeks), 0),
        longest_weeks=_r(max(weeks), 0),
        median_rate_lb_wk=_r(statistics.median(rates), 1) if rates else None,
        this_cycle_week=week_now,
        earlier_episodes_still_running_at_this_week=longer,
        not_a_prediction=True,
        regain_statistics="not emitted: an episode ends, by construction, only once weight has risen off its low",
        limits=[
            "the stored rows carry one fixed confidence value on every episode: it is a placeholder, not an assessment of any one of them",
            "no food log exists before late 2025 and activity rows before 2020 are unreliable, so episodes are not comparable on how they were run",
            "goals and circumstances of earlier episodes are not recorded",
        ],
        question=(
            f"This cycle is in week {week_now}. {len(eps) - longer} of the {len(eps)} earlier episodes had already reached their low by this week. "
            "What would make this one sustainable past the point where earlier ones stopped?"
        ),
    )
    item["signature"] = f"{len(eps)}:{longer}"
    return {"H.loss_episodes": item}


def _stored(K: _Known) -> dict:
    """Stored cross-domain computation written by other jobs, read as stored (week scope)."""
    out: dict[str, Any] = {}
    rows = sorted(K.rows["weekly_correlations"], key=lambda r: str(r.get("computed_at", "")))
    if rows:
        r = rows[-1]
        sig = sorted(
            (
                {
                    "pair": k,
                    "r": _r(_num(c.get("pearson_r")), 2),
                    "n": int(_num(c.get("n_days")) or 0),
                    "n_eff": _r(_num(c.get("n_eff")), 0),
                    "p_fdr": _r(_num(c.get("p_value_fdr")), 3),
                }
                for k, c in (r.get("correlations") or {}).items()
                if isinstance(c, Mapping) and c.get("fdr_significant") and _num(c.get("pearson_r")) is not None
            ),
            key=lambda x: (-abs(x["r"] or 0.0), x["pair"]),
        )[:5]
        out["Q.correlations"] = {
            "what": "weekly-correlation-compute, newest stored row: same-day and one-day-lag Pearson pairs significant after FDR within its own family",
            "kind": "associative",
            "pairs": sig,
            "n": int(_num(r.get("n_pairs")) or 0),
            "window": f"{r.get('start_date')}..{r.get('end_date')}",
            "confidence": "low",
            "privacy": "owner_only",  # the stored family mixes owner-only sources; tagged at the strictest tier
            "sources": ["weekly_correlations"],
        }
    hyp = [
        h
        for h in K.rows["hypotheses"]
        if h.get("deterministic_verdict")
        and (_num(h.get("n_condition")) or 0) >= MIN_ANALOGUES
        and (_num(h.get("n_comparison")) or 0) >= MIN_ANALOGUES
    ]
    if hyp:
        last = sorted(hyp, key=lambda h: str(h.get("sk", "")))[-4:]
        out["Q.hypotheses"] = {
            "what": "hypothesis-engine rows with a deterministic verdict and five or more days an arm; verdicts are as stored now (rows are updated in place)",
            "rows": [
                {
                    "id": str(h.get("hypothesis_id") or h.get("sk")),
                    "verdict": str(h["deterministic_verdict"]),
                    "n_condition": int(_num(h.get("n_condition")) or 0),
                    "n_comparison": int(_num(h.get("n_comparison")) or 0),
                }
                for h in last
            ],
            "n": len(last),
            "window": "stored to as_of",
            "confidence": "low",
            "privacy": "owner_only",
            "sources": ["hypotheses"],
            "as_of_uncertain": True,
        }
    return out


# ── domains ──────────────────────────────────────────────────────────────────────────────────────
def _exclusion(K: _Known, name: str, days: Iterable[date]) -> Optional[dict]:
    """The contextual event that makes `name` not interpretable on any of `days`, else None."""
    hr = METRICS[name][2]
    wanted = set(days)
    for e in K.events:
        if (e["affects"] == "all" or (e["affects"] == "hr" and hr)) and wanted & set(e["days"]):
            return e
    return None


def _steps_weekday(K: _Known, D: date) -> tuple[Optional[float], int, Optional[float]]:
    """Steps are bimodal by weekday, so the baseline is the same weekday over the last eight weeks."""
    days = [D - timedelta(days=7 * i) for i in range(1, 9)]
    vals = [K.v["steps"][d] for d in days if d in K.v["steps"] and d >= K.start and d not in K.no_base["steps"]]
    x = K.v["steps"].get(D)
    if x is None or len(vals) < MIN_WEEKDAY_N:
        return None, len(vals), None
    med = statistics.median(vals)
    mad = statistics.median([abs(a - med) for a in vals]) * 1.4826
    return ((x - med) / mad if mad > 0 else None), len(vals), med


def _domains_day(K: _Known) -> tuple[dict, list[dict]]:
    D, M, v = K.D, K.M, K.v
    dom: dict[str, Any] = {}
    topics: list[dict] = []
    for did, name, label, unit, morning, _reports in DOMAINS:
        src, fld, _hr = METRICS[name]
        anchor = (M if M in v[name] else D if name == "wt" and D in v["wt"] else M) if morning else D
        item: dict[str, Any] = {
            "what": f"{label}{f' ({unit})' if unit else ''}",
            "date": anchor.isoformat(),
            "sources": [src],
            "privacy": privacy_of((src, fld)),
        }
        if name in K.uncertain:
            item["as_of_uncertain"] = True
        window = f"28d to {anchor.isoformat()}"
        ev = _exclusion(K, name, [anchor])
        value = v[name].get(anchor)
        if name == "kcal":
            fs = K.food_state.get(D, "missing")
            item["food_day_state"] = fs
            if fs != "complete":
                value = None
        state, reason, points, text = _NO, None, 0, ""
        if ev is not None:
            state, reason = _EXCL, f"{ev['kind']} recorded {ev['date']} ({ev['id']}): not comparable with the baseline"
            item.update(v=_r(value, 1), n=0, window=window, confidence="not_interpreted", excluded_by=ev["id"])
        elif value is None:
            state = _INSUFF
            reason = (
                f"food for {D.isoformat()} is {item.get('food_day_state')}: nothing about that day's intake can be concluded, and missing food is not evidence of what was eaten"
                if name == "kcal"
                else f"no reading readable at as_of for {anchor.isoformat()}"
            )
            item.update(v=None, n=0, window=window, confidence="insufficient")
        elif name == "wt":
            item.update(v=_r(value, 1))
            change = v["dW"].get(anchor)
            b = K.base("dW", anchor, change)
            item.update(
                change_vs_prev_day=_r(change, 1), change_z=b["z"], n=b["n28"], window=window, confidence=_confidence(b["n28"], MIN_BASE_N)
            )
            if change is None or b["z"] is None:
                state, reason = _INSUFF, f"no previous-day weigh-in or under {MIN_BASE_N} daily changes in the window (n={b['n28']})"
            elif abs(b["z"]) >= Z_DEVIATION and abs(change) >= ABS_FLOOR["dW"]:
                state, points = _SIG, POINTS_DEVIATION_STRONG if abs(b["z"]) >= Z_STRONG else POINTS_DEVIATION
                text = f"weight {change:+.1f} lb overnight (robust z {b['z']:+.1f} against {b['n28']} daily changes)"
        elif name == "steps":
            z, n_w, med = _steps_weekday(K, D)
            item.update(
                v=_r(value, 0),
                same_weekday_median=_r(med, 0),
                z=_r(z, 1),
                n=n_w,
                window=f"same weekday, 8 weeks to {D.isoformat()}",
                confidence=_confidence(n_w, MIN_WEEKDAY_N),
            )
            if z is None or med is None:
                state, reason = _INSUFF, f"under {MIN_WEEKDAY_N} earlier same weekdays (n={n_w})"
            elif abs(z) >= Z_STEPS and n_w >= 6 and abs(value - med) >= ABS_FLOOR["steps"]:
                state, points = _SIG, POINTS_DEVIATION
                text = f"steps {value:.0f} against a same-weekday median of {med:.0f} (n={n_w}, robust z {z:+.1f})"
        else:
            b = K.base(name, anchor, value)
            item.update(
                v=b["v"],
                med28=b["med28"],
                med90=b["med90"],
                n90=b["n90"],
                z=b["z"],
                n=b["n28"],
                window=window,
                confidence=_confidence(b["n28"], MIN_BASE_N),
            )
            if name == "kcal":
                p = K.base("prot", D, v["prot"].get(D))
                item["protein_g"] = {"v": p["v"], "med28": p["med28"], "n": p["n28"]}
            if b["z"] is None or b["med28"] is None:
                state, reason = _INSUFF, f"baseline has {b['n28']} values; minimum {MIN_BASE_N}"
            elif abs(b["z"]) >= Z_DEVIATION and abs(value - b["med28"]) >= ABS_FLOOR.get(name, 0.0):
                state, points = _SIG, POINTS_DEVIATION_STRONG if abs(b["z"]) >= Z_STRONG and name != "kcal" else POINTS_DEVIATION
                text = f"{label} {b['v']} against a 28-day median of {b['med28']} (n={b['n28']}, robust z {b['z']:+.1f})"
        item["state"] = state
        dom[did] = item
        tid = {"wt": "dev:weight_change"}.get(name, f"dev:{name}")
        topics.append(
            _topic(
                tid,
                state,
                points if state == _SIG else 0,
                text or reason or f"{label}: inside its usual range",
                [did],
                domain=did,
                reason=reason,
            )
        )
    for did, name, label in UNJUDGED_DOMAINS:
        src, fld, _hr = METRICS[name]
        b = K.base(name, D, v[name].get(D))
        ev = _exclusion(K, name, [D])
        item = {
            "what": label,
            "date": D.isoformat(),
            "v": b["v"],
            "judged": False,
            "why_not_judged": "no deviation rule was set for this domain; value and baseline only",
            "sources": [src],
            "privacy": privacy_of((src, fld)),
        }
        item.update(n=b["n28"], window=f"28d to {D.isoformat()}", confidence="not_interpreted" if ev else _confidence(b["n28"], MIN_BASE_N))
        if ev:
            item["excluded_by"] = ev["id"]
        else:
            item.update(med28=b["med28"])
        if name == "vol":
            item.update(session=K.sessions.get(D), working_sets=_r(v["sets"].get(D), 0), load_ratio=_r(v["acwr"].get(D), 2))
        dom[did] = item
    return dom, topics


def _domains_week(K: _Known, trends: Mapping[str, Any]) -> tuple[dict, list[dict]]:
    D = K.D
    days = [D - timedelta(days=i) for i in range(6, -1, -1)]
    dom: dict[str, Any] = {}
    topics: list[dict] = []
    for did, name, label, unit, _morning, _reports in DOMAINS:
        src, fld, _hr = METRICS[name]
        blocks = _blocks(K, name, D, MIN_PRIOR_WEEKS * 2 + 1)
        this, prior = blocks[-1], [b for b in blocks[:-1] if b[0] is not None and b[1] >= MIN_WEEK_DAYS and b[2] <= MAX_EXCLUDED_WEEK_DAYS]
        need = min_complete_food_days(7) if name == "kcal" else MIN_WEEK_DAYS
        item: dict[str, Any] = {
            "what": f"{label}{f' ({unit})' if unit else ''}, mean of the week",
            "week_mean": this[0],
            "n": this[1],
            "days_excluded": this[2],
            "window": f"{days[0].isoformat()}..{D.isoformat()}",
            "prior_weeks_n": len(prior),
            "sources": [src],
            "privacy": privacy_of((src, fld)),
        }
        if name == "kcal":
            item["food_days"] = {s: sum(1 for d in days if K.food_state.get(d) == s) for s in ("complete", "partial", "missing")}
        if name in K.uncertain:
            item["as_of_uncertain"] = True
        state, reason, points, text = _NO, None, 0, ""
        ev = _exclusion(K, name, days)
        if this[2] > MAX_EXCLUDED_WEEK_DAYS and ev is not None:
            state, reason = (
                _EXCL,
                f"{this[2]} of 7 days fall under {ev['kind']} recorded {ev['date']} ({ev['id']}): the week is not comparable",
            )
            item.update(confidence="not_interpreted", excluded_by=ev["id"])
            item.pop("week_mean")
        elif this[0] is None or this[1] < need:
            state, reason = _INSUFF, f"{this[1]} usable day(s) of 7; minimum {need}" + (
                "; missing food is not evidence of what was eaten" if name == "kcal" else ""
            )
            item["confidence"] = "insufficient"
        elif len(prior) < MIN_PRIOR_WEEKS:
            state, reason = _INSUFF, f"{len(prior)} earlier usable week(s); minimum {MIN_PRIOR_WEEKS}"
            item["confidence"] = "insufficient"
        else:
            vals = [b[0] for b in prior]
            mean, sd = sum(vals) / len(vals), statistics.pstdev(vals)
            diff = this[0] - mean
            item.update(
                prior_mean=_r(mean, 1),
                prior_sd=_r(sd, 1),
                diff=_r(diff, 1),
                diff_in_sd=_r(diff / sd, 1) if sd > 0 else None,
                confidence=_confidence(len(prior), MIN_PRIOR_WEEKS),
            )
            if name != "wt" and sd > 0 and abs(diff) / sd >= WEEK_SD_DEVIATION and abs(diff) >= WEEK_ABS_FLOOR.get(name, 0.0):
                state, points = _SIG, POINTS_DEVIATION
                text = (
                    f"{label}: week mean {this[0]} against {_r(mean, 1)} over the {len(prior)} weeks before ({_r(diff / sd, 1)} weekly SDs)"
                )
        item["state"] = state
        dom[did] = item
        topics.append(
            _topic(
                f"dev:{name}",
                state,
                points,
                text or reason or f"{label}: inside its usual range for a week",
                [did],
                domain=did,
                reason=reason,
            )
        )
    for did, name, label in UNJUDGED_DOMAINS:
        src, fld, _hr = METRICS[name]
        vals = [K.v[name][d] for d in days if d in K.v[name]]
        dom[did] = {
            "what": f"{label}, the week",
            "judged": False,
            "why_not_judged": "no deviation rule was set for this domain; value only",
            "n": len(vals),
            "window": f"{days[0].isoformat()}..{D.isoformat()}",
            "confidence": "not_interpreted",
            "value": _r(sum(vals), 0) if name == "vol" else (_r(sum(vals) / len(vals), 0) if vals else None),
            "sources": [src],
            "privacy": privacy_of((src, fld)),
        }
    return dom, topics


# ── topics, memory, materiality, verdict ─────────────────────────────────────────────────────────
def _topic(
    tid: str,
    state: str,
    points: int,
    text: str,
    cites: list,
    *,
    domain: Optional[str] = None,
    reason: Optional[str] = None,
    level: str = "",
    admin: bool = False,
) -> dict:
    return {
        "id": tid,
        "state": state,
        "points": points,
        "admin": admin,
        "level": level,
        "text": text,
        "cites": cites,
        "domain": domain,
        "reason": reason,
        "new": True,
    }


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
    D = K.D
    topics: list[dict] = []
    devs = {t["id"] for t in dom_topics if t["state"] == _SIG}
    if scope == SCOPE_DAY:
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
        if i14["n"] >= 5 and i14["kcal_mean"] and K.kcal_target and i14["kcal_mean"] < 0.85 * K.kcal_target:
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
    if scope == SCOPE_DAY:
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
                _topic(
                    "alert:anomaly", _SIG, POINTS_ANOMALY, f"stored multi-source anomaly verdict: {K.anomaly[D]}", [], level=K.anomaly[D]
                )
            )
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
    """The loss-episode history is stated once, then again only when it materially changes (the
    number of stored episodes, or how many were still running at this week of the cycle) or after
    `HISTORY_RESTATE_DAYS`. `communicate` says which; the item itself is always in a week package."""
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


_ITEM_SECTIONS = ("context", "domains", "trends", "analogues", "conflicts", "streaks", "history", "stored")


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
            "interpretive": is_interpretive_event(e["kind"], e["affects"]),
            "excludes": affected,
            "n": 1,
            "window": f"{e['date']}..{e['through']}",
            "confidence": "recorded",
            "privacy": privacy_of(*((s, None) for s in e["sources"])),
            "sources": list(e["sources"]),
            **({"as_of_uncertain": True} if e["uncertain"] else {}),
        }
        if in_period:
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
    meds = [r for r in K.rows["clinical"] if str(r.get("sk", "")).startswith("MED#")]
    if meds:
        status: dict[str, int] = {}
        for r in meds:
            key = str(r.get("status") or "unstated").lower()
            status[key] = status.get(key, 0) + 1
        ctx["C.medications"] = {
            "what": "medication records on file by status (names are in the clinical record, not here)",
            "by_status": dict(sorted(status.items())),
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
        H: dict[str, Any] = {}
        Q: dict[str, Any] = {}
    else:
        A = {}
        dom, dom_topics = _domains_week(K, T)
        Kc, H, Q = _conflicts(K, T["T.weight_rate"]), _history(K), _stored(K)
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
        "history": H,
        "stored": Q,
        "said_before": said,
        "topics": topics,
        "verdict": _verdict(scope, topics, dom),
        "materiality": _materiality(topics),
    }
    new_interpretive = any(
        t["new"] and t["state"] == _EVENT and any(ctx.get(c, {}).get("interpretive") for c in t["cites"]) for t in topics
    )
    trigger = package["materiality"]["trigger"]
    trigger["new_interpretive_event"] = new_interpretive
    trigger["shadow_eligible"] = bool(trigger["model_eligible"] or new_interpretive)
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
