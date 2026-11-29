"""evidence_core.py — the record as it could be read at an instant, and the rules every section shares (#6407).

OWNER-PRIVATE. One of the three modules of the evidence package (`intelligence.evidence_package` is the entry point
and carries the full description): the constants and stated minimums, the five states, the privacy tags, the as-of
filter, the shared food-day rule, the as-of record (`_Known`) and the recorded contextual events. Pure: no AWS, no clock.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence

from common import metric_truth as metric_truth_lib
from common.pacific_time import PACIFIC, parse_day_key, parse_iso_utc
from health import hr_regime, hr_regime_lifecycle, medication_record, nutrition_logging
from ingestion import source_registry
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
# ── goal relationships (stated parameters, not judgements) ─────────────────────────────────────────
KCAL_PER_G_PROTEIN = 4.0  # the Atwater convention
INTAKE_AT_TARGET_PCT = 5.0  # mean intake within this share of the target reads "at"
# An ADVISORY reference only (owner ruling 2026-11-29): the population AMDR upper bound, reported as a comparison
# ("above/below the advisory reference of N%"). It never decides feasibility and carries no health conclusion.
PROTEIN_SHARE_ADVISORY_REFERENCE_PCT = 35.0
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
# The day's step count is carried by more than one source; THE resolver (`common.metric_truth`, registry facet
# `METRIC_TRUTH["steps"]`) says whose count a day's is. The package never reads a step field off a row.
STEPS_METRIC = metric_truth_lib.STEPS
_STEPS_TRUTH = source_registry.metric_truth(STEPS_METRIC)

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
    STEPS_METRIC: (_STEPS_TRUTH["truth_source"], _STEPS_TRUTH["field_by_source"][_STEPS_TRUTH["truth_source"]], False),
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

# ── as-of: (stamp fields in order, fallback when the last write is after as_of, how the partition is read) ──────────────────
# The stamps are LAST-WRITE stamps. `event:<field>` keeps a rewritten row when its own measurement
# time is at or before as_of; `day_closed` keeps it when its day ended before as_of's Pacific day.
# Either way the row is marked uncertain. None = a rewritten row is dropped (its as-of content cannot
# be known: a food row re-exported later holds a different day).
ARRIVAL: dict[str, tuple[tuple[str, ...], Optional[str], str]] = {
    "whoop": (("ingested_at",), "event:sleep_end", "window"),
    "withings": (("ingested_at", "captured_at"), "event:measurement_time_utc", "window"),
    "apple_health": (("webhook_ingested_at", "ingested_at"), "day_closed", "window"),
    "garmin": (("ingested_at",), "day_closed", "window"),  # paused; the steps resolver may fall back to it
    "macrofactor": (("ingested_at",), None, "window"),
    "hevy": (("ingested_at",), "event:end_time", "window"),
    "habitify": (("ingested_at", "updated_at"), "day_closed", "window"),
    "eightsleep": (("ingested_at",), "day_closed", "window"),
    "computed_metrics": (("computed_at",), None, "window"),
    "anomalies": (("updated_at",), None, "window"),
    "sick_days": (("logged_at",), None, "whole"),
    "travel": (("created_at", "logged_at", "updated_at"), None, "whole"),
    "clinical": (("recorded_at", "updated_at"), None, "whole"),  # a medication row keeps the instant it was first recorded
    "nutrition_titration": (("decided_on",), None, "whole"),
    "weight_episodes": (("computed_at",), "day_closed", "whole"),
    "weekly_correlations": (("computed_at",), None, "whole"),
    "hypotheses": (("created_at",), None, "whole"),
}
SOURCES = tuple(ARRIVAL)
#: How the read layer fetches each: a DATE# window from before the cycle start, or the whole (small) partition.
WINDOWED_SOURCES = tuple(s for s, spec in ARRIVAL.items() if spec[2] == "window")
WHOLE_SOURCES = tuple(s for s, spec in ARRIVAL.items() if spec[2] == "whole")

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


# ── contextual event classes: interpretive or routine, in ONE table ─────────────────────────────────
# `interpretive` — the event bears on how the period's numbers should be read. `recorded` — a store holds
# it (False = derived here from recorded events, like the end of a regime). An event is MATERIAL (a
# topic, and `CONTEXT_EVENT_POINTS`) only when it is both. A routine event is carried as context and
# never makes a period material. `emitted` False = the class is part of the shared vocabulary and no
# store read by this module holds it yet. An unknown kind reads as interpretive: it is stated, not hidden.
EVENT_KINDS: dict[str, dict[str, Any]] = {
    "medication_start": {"interpretive": True, "recorded": True, "emitted": True, "why": "a medication change"},
    "medication_stop": {"interpretive": True, "recorded": True, "emitted": True, "why": "a medication change"},
    "medication_dose_change": {"interpretive": True, "recorded": True, "emitted": True, "why": "a medication change"},
    "clinical_event": {"interpretive": True, "recorded": True, "emitted": True, "why": "a significant recorded health event"},
    "sick_day": {"interpretive": True, "recorded": True, "emitted": True, "why": "a significant recorded health event"},
    "hr_regime_change": {
        "interpretive": True,
        "recorded": True,
        "emitted": True,
        "why": "heart-rate baselines stop applying (regime entry)",
    },
    "hr_regime_exit": {"interpretive": True, "recorded": False, "emitted": True, "why": "heart-rate baselines start again (regime exit)"},
    "travel": {"interpretive": True, "recorded": True, "emitted": True, "why": "baselines do not apply while travelling"},
    "experiment_cycle_start": {"interpretive": True, "recorded": True, "emitted": True, "why": "every baseline restarts with the cycle"},
    "nutrition_strategy_change": {"interpretive": True, "recorded": True, "emitted": True, "why": "the calorie target was stepped"},
    "training_strategy_change": {"interpretive": True, "recorded": True, "emitted": False, "why": "a material change of training plan"},
    "appointment": {"interpretive": False, "recorded": True, "emitted": True, "why": "administrative: a logged appointment"},
}


def event_class(kind: str) -> dict[str, Any]:
    """The class of an event kind: `{interpretive, recorded, ...}`. Unknown kinds are interpretive and recorded."""
    return EVENT_KINDS.get(
        kind, {"interpretive": True, "recorded": True, "emitted": True, "why": "unclassified: stated rather than hidden"}
    )


#: Sources whose items can never be public-eligible, whatever tier the registry gives them.
NEVER_PUBLIC_SOURCES = frozenset({"clinical"})


@dataclass(frozen=True)
class EvidenceInputs:
    """Everything a build reads. `rows[source]` are stored rows as plain dicts (the read layer's job);
    `said_before` is the consuming lane's memory of what it has already communicated."""

    rows: Mapping[str, Sequence[Mapping[str, Any]]]
    experiment_start: str
    goal_weight_lbs: Optional[float] = None
    hr_markers: Sequence[Mapping[str, Any]] = hr_regime.HR_REGIME_MARKERS
    said_before: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    #: The advisory protein-share reference (configurable; a comparison only, never a feasibility test).
    protein_share_advisory_pct: float = PROTEIN_SHARE_ADVISORY_REFERENCE_PCT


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
    stamps, fallback, _mode = ARRIVAL.get(source, ((), None, "whole"))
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


def _target_periods(rows: Iterable[Mapping[str, Any]]) -> list[dict]:
    """The calorie-target periods in the titration record, oldest first: `{kcal, decided_on, effective_from, row}`.

    A titration row is decided on `decided_on` FOR the week its key names (`WEEK#<iso-monday>`, `health.titration`):
    that Monday is the date it takes effect. Without a week key the two dates are the same (owner ruling 2026-11-29:
    distinguish the date a target was decided from its effective date; evaluate adherence over the effective period).
    A held week repeats the figure and starts no new period."""
    periods: list[dict] = []
    for r in rows:
        kcal = _num(r.get("kcal"))
        sk = str(r.get("sk", ""))
        decided = str(r.get("decided_on") or "")[:10] or None
        week = sk[5:15] if sk.startswith("WEEK#") and parse_day_key(sk[5:15]) is not None else None
        effective = week or decided
        if kcal and effective is not None:
            periods.append({"kcal": kcal, "decided_on": decided or effective, "effective_from": effective, "row": sk or None})
    out: list[dict] = []
    for p in sorted(periods, key=lambda t: (t["effective_from"], t["row"] or "")):
        if not out or out[-1]["kcal"] != p["kcal"]:
            out.append(p)
    return out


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
        self.protein_share_advisory_pct = float(inputs.protein_share_advisory_pct)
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
        self.steps_sources: list[str] = []
        self.protein_floor: Optional[float] = None
        self._band: tuple[Optional[float], Optional[float]] = (None, None)
        self._load()
        # medication changes that are dated AND were recorded by as_of; the rest is undated context
        self.med_rows = [r for r in self.rows["clinical"] if str(r.get("sk", "")).startswith("MED#")]
        self.med_changes = [
            c
            for r in self.med_rows
            for c in medication_record.changes(r)
            if medication_record.known_at(c, as_of) and c["effective_date"] <= self.M.isoformat()
        ]
        # the heart-rate regimes: entry, extension, cap and exit are `health.hr_regime_lifecycle`'s rules
        hr_events = [{"date": c["effective_date"], "kind": c["kind"]} for c in self.med_changes if c["changes_hr_baseline"]]
        hr_events += [  # the owner's record that a regime has ended: a clinical EVENT# row of that type, never inferred
            {"date": str(r.get("date") or str(r.get("sk", "")).split("#")[1])[:10], "kind": hr_regime_lifecycle.REGIME_END_KIND}
            for r in self.rows["clinical"]
            if str(r.get("sk", "")).startswith("EVENT#") and r.get("type") == hr_regime_lifecycle.REGIME_END_KIND
        ]
        self.regimes = hr_regime_lifecycle.regimes(self.M.isoformat(), self.markers, hr_events)
        self.events = _context_events(self)
        # days on which a metric is not interpreted, and days a baseline may not average
        every = {d for e in self.events if e["affects"] == "all" for d in e["days"]}
        hr_days = {d for e in self.events if e["affects"] == "hr" for d in e["days"]}
        af = {d for d in (parse_day_key(x) for x in hr_regime.af_days(self.rows["eightsleep"], self.rows["withings"])) if d is not None}
        first = parse_day_key(hr_regime_lifecycle.baseline_floor(self.M.isoformat(), self.regimes) or "")
        # the last day a heart-rate value may not be compared: the regime's exit, or a capped regime's last event window
        self.regime_floor: Optional[date] = first - timedelta(days=1) if first else None
        self.no_interp = {name: (every | hr_days if hr else every) for name, (_s, _f, hr) in METRICS.items()}
        self.no_base = {name: (every | hr_days | af if hr else every) for name, (_s, _f, hr) in METRICS.items()}

    def sources_of(self, name: str) -> list[str]:
        """The stored sources behind a metric: its own, or for steps the ones the resolver took a count from."""
        if name == STEPS_METRIC and self.steps_sources:
            return list(self.steps_sources)
        return [METRICS[name][0]]

    def privacy_for(self, name: str) -> str:
        """The most restrictive tier across the sources (and their fields) behind a metric."""
        if name == STEPS_METRIC:
            return privacy_of(*((src, _STEPS_TRUTH["field_by_source"].get(src)) for src in self.sources_of(name)))
        return privacy_of((METRICS[name][0], METRICS[name][1]))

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
        # steps: resolved across the registry's sources (Whoop when it has a count, else the next in order)
        step_rows = {src: self.rows.get(src, []) for src in metric_truth_lib.steps_sources()}
        answered = metric_truth_lib.steps_sources_by_date(step_rows)
        for iso, count in metric_truth_lib.steps_by_date(step_rows).items():
            when = parse_day_key(iso)
            if when is not None:
                v[STEPS_METRIC][when] = float(count)  # steps-truth: the value common.metric_truth resolved
        self.steps_sources = sorted(set(answered.values()))
        for src in self.steps_sources:  # uncertain only when a row that actually answered a day was rewritten after as_of
            if any(r.get("_aou") and (d := _row_day(r)) is not None and answered.get(d.isoformat()) == src for r in step_rows[src]):
                self.uncertain.add(STEPS_METRIC)
        for r in self.rows["apple_health"]:
            day = _row_day(r)
            if day is None:
                continue
            act, bas = _num(r.get("active_calories")), _num(r.get("basal_calories"))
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
        self.kcal_targets = _target_periods(self.rows["nutrition_titration"])
        live = [t for t in self.kcal_targets if t["effective_from"] <= self.D.isoformat()]
        cur, ahead = (live[-1] if live else None), [t for t in self.kcal_targets if t["effective_from"] > self.D.isoformat()]
        self.kcal_target = cur["kcal"] if cur else None  # the target IN FORCE on the data day, not merely decided by it
        self.kcal_target_decided_on = cur["decided_on"] if cur else None
        self.kcal_target_since = cur["effective_from"] if cur else None
        self.kcal_target_row = cur["row"] if cur else None
        self.kcal_target_next = ahead[0] if ahead else None  # decided, not yet effective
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
        days a baseline may not average; a heart-rate-derived metric also starts no earlier than the day
        after the newest regime's exit (`hr_regime_lifecycle.baseline_floor`), so two regimes are never averaged
        and the regime's own days are not baseline. The new baseline is `insufficient_evidence` until it
        holds `hr_regime_lifecycle.REGIME_MIN_BASELINE_N` observations (`hr_baseline_state`)."""
        lo = max(ref - timedelta(days=n_days), self.start)
        if METRICS[name][2]:
            floor = parse_day_key(hr_regime_lifecycle.baseline_floor(ref.isoformat(), self.regimes) or "")
            lo = max(lo, floor) if floor else lo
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

    def hr_baseline_state(self, name: str, ref: date) -> Optional[dict]:
        """`hr_regime_lifecycle.baseline_state` for a heart-rate-derived metric evaluated on `ref`: in a regime, a new
        baseline forming (n of N), stalled, or reliable. None for other metrics and when no regime exists."""
        if not METRICS[name][2] or not hr_regime_lifecycle.last_regime(ref.isoformat(), self.regimes):
            return None
        floor = parse_day_key(hr_regime_lifecycle.baseline_floor(ref.isoformat(), self.regimes) or "") or self.start
        n = sum(1 for d in self.v[name] if max(floor, self.start) <= d < ref and d not in self.no_base[name])
        return hr_regime_lifecycle.baseline_state(ref.isoformat(), n, self.regimes)

    def usable(self, name: str, day: date) -> bool:
        """May `name` on `day` enter a relationship or an analogue outcome? Never on an excluded day;
        a heart-rate-derived metric only after the newest regime marker's re-baselining window."""
        if day not in self.v[name] or day in self.no_base[name] or day < self.start:
            return False
        return not (METRICS[name][2] and self.regime_floor is not None and day <= self.regime_floor)


# ── contextual events: the existing stores, nothing new ──────────────────────────────────────────
def _context_events(K: _Known) -> list[dict]:
    """Every contextual event readable at as_of, oldest first, each with its class (`EVENT_KINDS`).

    Stores read: `sick_days` (one row a day), `travel` (TRIP# rows), `clinical` EVENT# rows (a dated
    clinical event), APPT# rows (routine) and MED# rows through `health.medication_record` (a start, a
    stop or a dose change — only when it has an effective date and was RECORDED by as_of),
    `nutrition_titration` (a week whose calorie target was stepped), the heart-rate regimes of
    `health.hr_regime_lifecycle` (entry, and the derived exit), and the experiment-cycle start.
    `affects` is `all` (no domain is interpreted on those days), `hr` (heart-rate-derived metrics are
    not, from the regime's entry through its exit) or `none`. Free text from the stores (a sick-day
    reason, an event title, a medication name or dose) is NOT copied: the kind and the date are."""
    out: list[dict] = []
    seen: dict[str, int] = {}

    def add(kind: str, day: Optional[date], through: Optional[date], affects: str, sources: tuple, uncertain: bool, **extra: Any) -> None:
        if day is None or day > K.M:
            return
        end = min(through or day, K.M)
        days = [day + timedelta(days=i) for i in range((end - day).days + 1)]
        key = f"C.event.{kind}.{day}"
        seen[key] = seen.get(key, 0) + 1
        cls = event_class(kind)
        out.append(
            {
                "id": key if seen[key] == 1 else f"{key}.{seen[key]}",
                "kind": kind,
                "date": day.isoformat(),
                "through": end.isoformat(),
                "affects": affects,
                "days": days,
                "sources": sources,
                "uncertain": uncertain,
                "interpretive": bool(cls["interpretive"]),
                "recorded": bool(cls["recorded"]),
                **extra,
            }
        )

    for r in K.rows["sick_days"]:
        if not r.get("cleared_at"):
            add("sick_day", _row_day(r), None, "all", ("sick_days",), bool(r.get("_aou")))
    for r in K.rows["travel"]:
        if str(r.get("sk", "")).startswith("TRIP#"):
            s, e = parse_day_key(str(r.get("start_date") or "")[:10]), parse_day_key(str(r.get("end_date") or "")[:10])
            add("travel", s, e or K.M, "all", ("travel",), bool(r.get("_aou")))
    for r in K.rows["clinical"]:
        sk = str(r.get("sk", ""))
        if sk.startswith("EVENT#"):
            add(
                "clinical_event",
                parse_day_key(str(r.get("date") or sk.split("#")[1])[:10]),
                None,
                "none",
                ("clinical",),
                bool(r.get("_aou")),
            )
        elif sk.startswith("APPT#"):
            add("appointment", parse_day_key(str(r.get("date") or sk.split("#")[1])[:10]), None, "none", ("clinical",), bool(r.get("_aou")))
    for c in sorted(K.med_changes, key=lambda c: (c["effective_date"], c["kind"])):
        add(c["kind"], parse_day_key(c["effective_date"]), None, "none", ("clinical",), False, date_precision=c["date_precision"])
    for r in K.rows["nutrition_titration"]:
        if _num(r.get("step_kcal")):
            sk = str(r.get("sk", ""))
            add(
                "nutrition_strategy_change",
                parse_day_key(str(r.get("decided_on") or "")[:10]),
                None,
                "none",
                ("nutrition_titration",),
                bool(r.get("_aou")),
                **({"effective_from": sk[5:15]} if sk.startswith("WEEK#") and parse_day_key(sk[5:15]) else {}),
            )
    for reg in K.regimes:
        entry, leave = parse_day_key(reg["entry"]), parse_day_key(reg["exit"])
        info = {"entry": reg["entry"], "exit": reg["exit"], "events": len(reg["events"]), "capped": bool(reg["capped"])}
        if reg["ended_by_owner"]:
            info["ended_by_owner"] = reg["ended_by_owner"]
        add("hr_regime_change", entry, leave, "hr", ("hr_regime",), True, regime=info)
        if leave is not None:
            add("hr_regime_exit", leave + timedelta(days=1), None, "none", ("hr_regime",), True)
    add("experiment_cycle_start", K.start, None, "none", ("experiment",), True)
    return sorted(out, key=lambda e: (e["date"], e["id"]))


def _period(K: _Known, scope: str) -> tuple[date, date]:
    """The days an event must fall on to be NEW at this scope: the data day and the send morning for a
    day, the seven days ending on the data day (and the send morning) for a week."""
    return (K.D if scope == SCOPE_DAY else K.D - timedelta(days=6)), K.M


class _Truncated(_Known):
    """`K` as it stood at an earlier data day: the same as-of rows, cut by date. Used for the
    stability of a relationship and for the plan-band state on earlier days."""

    def __init__(self, K: _Known, end: date):  # noqa: D401 — deliberately not calling super().__init__
        self.__dict__.update(K.__dict__)
        self.D, self.M = end, end + timedelta(days=1)
        self.v = {name: {d: x for d, x in ser.items() if d <= (self.M if name in _MORNING else end)} for name, ser in K.v.items()}


_MORNING = frozenset({"rec", "hrv", "rhr", "sleep_h", "sleep_eff", "onset", "wt", "ffm", "dW"})
