"""methods_registry.py — the single source of truth for the public Methods page (#544).

ADR-105 is the rigor bar: uncertainty + n on every statistical claim, deterministic
computation before any LLM verdict, thresholds derived from personal variance rather
than picked out of thin air. This module is the credibility artifact that makes that
bar auditable — every statistic the platform publishes gets one entry here: its
formula, the window it runs over, its known limitations, and what surfaces it feeds.

Anti-drift by construction (the pattern of sync_doc_metadata.py's tool-count
auto-discovery, #389): each entry names the actual function it documents, and
`_fingerprint()` hashes that function's CLOSURE — its own source, its bound default
argument values, and every helper function / module-level constant it reads by name in
its OWN defining module, recursively (#3449). The entry also carries the hash recorded
the last time its prose was verified accurate. `verify_fingerprints()` (run in
tests/test_methods_registry.py) diffs the two — if a function's implementation, a
helper it calls, or a constant it reads changes without a human re-reading and
re-committing its registry entry, the test goes red. The registry can go stale by
omission (nobody added an entry for a new stat) but it cannot silently drift out of
sync with a documented one.

Closure-aware, not call-graph-complete (#3449): the fingerprint chases bare-name
references within the fingerprinted function's OWN module (a helper called directly,
e.g. `_block_resample(...)`, or a module constant read directly, e.g. `_Z_CRIT`), plus
its own `__defaults__`/`__kwdefaults__` (the only place a value like
`seed=DEFAULT_SEED` actually shows up post-binding — the literal text `DEFAULT_SEED`
in the signature never changes even when the constant does). It does NOT chase
module-qualified cross-module calls (`stats_core.brier_score(...)` inside
calibration_core.py) — those targets are, in every case in this registry, themselves
separately registered entries that trip independently when their own source changes,
so the residual gap is calling an UNREGISTERED private helper in another module, which
does not occur among the functions below as of #3449.

This is a pure, read-only module — no I/O, no AI, matching the "zero AI cost" /
"deterministic before narrative" posture of every other stats_core/calibration_core
consumer. `scripts/v4_build_methods.py` renders it into the public
`/method/registry/` page; `lambdas/web/site_api_lambda.py` (`handle_methods`) serves it
as JSON at `/api/methods` for machine consumption — same registry, two surfaces, one
source. The per-stat dict shape (keyed by `id`) is deliberately a clean lookup table so
a future "how was this computed?" provenance popover (#584) can resolve a stat id to
its entry without this module knowing anything about that UI.
"""

import hashlib
import inspect
import types

from ai import conversation_enrichment
from coach.coach_prediction_evaluator import _get_ewma_trend  # #3448: the directional-band stamp's fingerprinted source
from coach.prediction_direction_window import measure as _direction_window_measure  # #4617: the window grade's source
from common import stats_core

from experiment import bsts_lite, calibration_core, calibration_v2  # calibration_v2: the adopted verdict (owner 2026-11-09)


def _referenced_names(code):
    """All bare names a code object loads from its enclosing scope, including
    names referenced only inside NESTED code objects (a lambda or comprehension
    gets its own code object with its own `co_names`, e.g. the
    `lambda a, b: pearson_r(a, b, ...)` default statistic in
    `moving_block_bootstrap_ci`) — a shallow `fn.__code__.co_names` read alone
    misses those.
    """
    names = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _referenced_names(const)
    return names


_LITERAL_TYPES = (bool, int, float, complex, str, bytes, type(None))


def _value_repr(value):
    """The fingerprint input for a module-level value a method reads by name.

    A LITERAL (numbers, strings, and containers of them) is the method's constant and hashes by
    value — that is the #3449 point. A RUNTIME object (a boto3 `table`, a client) is not a
    constant: its repr carries the environment (`Table(name='life-platform')` vs `'test-table'`),
    so hashing it made the drift gate depend on which test set TABLE_NAME first — measured
    2026-09-23, `test_fingerprints_match_source` failed after test_character_sheet_lambda.py and
    passed alone. It contributes its name and TYPE instead, which still moves if the binding does.
    """

    def literal(v):
        if isinstance(v, _LITERAL_TYPES):
            return True
        if isinstance(v, (tuple, list, set, frozenset)):
            return all(literal(x) for x in v)
        if isinstance(v, dict):
            return all(literal(k) and literal(x) for k, x in v.items())
        return False

    if literal(value):
        return repr(value)
    return f"<{type(value).__module__}.{type(value).__qualname__}>"


def _closure_sources(fn, visited=None):
    """Deterministic list of source-like strings for everything `fn` can reach
    in its OWN defining module (see the module docstring for the exact scope).

    Three ingredients, all proven necessary by the #3449 blind spot:
      1. `fn`'s own source text (the original, pre-#3449 fingerprint input).
      2. `fn`'s bound `__defaults__`/`__kwdefaults__` — a default like
         `seed=DEFAULT_SEED` is evaluated ONCE at def time; the literal text
         `DEFAULT_SEED` in the signature never changes when the constant does,
         only the bound value in `__defaults__` does.
      3. Every helper function called by bare name (recursively) and every
         module-level constant read by bare name, resolved via `fn.__globals__`
         (which IS the defining module's globals dict) against the names
         `_referenced_names` finds in `fn`'s bytecode.
    `visited` guards mutual/self recursion by (module, qualname).
    """
    if visited is None:
        visited = set()
    key = (getattr(fn, "__module__", None), getattr(fn, "__qualname__", None))
    if key in visited:
        return []
    visited.add(key)

    parts = []
    try:
        parts.append(inspect.getsource(fn))
    except (OSError, TypeError):
        pass
    parts.append(repr(getattr(fn, "__defaults__", None)))
    parts.append(repr(getattr(fn, "__kwdefaults__", None)))

    module_globals = getattr(fn, "__globals__", None)
    code = getattr(fn, "__code__", None)
    if module_globals is not None and code is not None:
        for name in sorted(_referenced_names(code)):
            if name not in module_globals:
                continue
            value = module_globals[name]
            if inspect.isfunction(value) and value.__module__ == fn.__module__:
                parts.extend(_closure_sources(value, visited))
            elif not inspect.ismodule(value) and not inspect.isclass(value) and not inspect.isfunction(value):
                # A module-level constant this function reads by name (e.g.
                # `_Z_CRIT`, checked with `confidence not in _Z_CRIT`).
                parts.append(f"{name}={_value_repr(value)}")
    return parts


def _fingerprint(fn):
    """Closure-aware source hash — the drift tripwire (see module docstring).

    Returns None (never raises) when `fn`'s OWN source isn't available, e.g. a
    built-in — none of the functions registered below hit that path. A helper
    further down the closure lacking source (rare — e.g. a C-implemented
    dependency) still contributes its repr'd value/defaults rather than
    vanishing silently.
    """
    try:
        inspect.getsource(fn)
    except (OSError, TypeError):
        return None
    parts = _closure_sources(fn)
    joined = "\x1e".join(parts)  # ASCII record separator: never appears in source
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def _entry(id_, name, fn, category, formula, window, limitations, recorded_fingerprint, min_n=None, used_by=None):
    return {
        "id": id_,
        "name": name,
        # Bare module name, not the dotted path. site/assets/js/provenance_popover.js
        # renders this as `${entry.module}.py::${entry.function}`, so the packaging move
        # in #1653 would otherwise have turned a correct "stats_core.py::pearson_r" into
        # a nonexistent "common.stats_core.py::pearson_r" on the public methods page.
        "module": fn.__module__.rsplit(".", 1)[-1],
        "function": fn.__name__,
        "category": category,
        "formula": formula,
        "window": window,
        "limitations": limitations,
        "min_n": min_n,
        "used_by": used_by,
        # `fingerprint` is always the LIVE hash of the current source — recomputed on
        # every import. `recorded_fingerprint` is the value pasted in below the last
        # time this entry's prose was reviewed against the code. verify_fingerprints()
        # compares the two.
        "fingerprint": _fingerprint(fn),
        "recorded_fingerprint": recorded_fingerprint,
    }


# Source modules the registry currently covers, for the page's "where this lives"
# framing. Extend this (and add entries below) before adding a third module.
SOURCE_MODULES = {
    "stats_core": {
        "title": "stats_core.py",
        "path": "lambdas/common/stats_core.py",
        "description": (
            "The one sanctioned statistics module (ADR-105, story #529) — pure, stdlib-only, "
            "deterministic. Replaced three divergent Pearson-r implementations and two p-value "
            "copies that used to disagree with each other."
        ),
    },
    "calibration_core": {
        "title": "calibration_core.py",
        "path": "lambdas/experiment/calibration_core.py",
        "description": (
            "The one prediction-calibration scorer (#538, ADR-105) — grades every forecast the "
            "platform makes against what actually happened, so the public calibration scoreboard, "
            "/api/coach_team, and the coach track-record tool all read the same numbers."
        ),
    },
    "calibration_v2": {
        "title": "calibration_v2.py",
        "path": "lambdas/experiment/calibration_v2.py",
        "description": (
            "The calibration verdict, adopted by the owner on 2026-11-09 (docs/methods/CALIBRATION_V2.md). Three "
            "separate questions, each with its own test and interval: can calibration across confidence levels be "
            "estimated; is there statistically supported over- or under-confidence at an observed level; does a "
            "coach beat the same-call guess that nothing changes. Not detecting a problem is never read as proof of "
            "good calibration. It replaced calibration_core's single label per forecaster on every page."
        ),
    },
    "conversation_enrichment": {
        "title": "conversation_enrichment.py",
        "path": "lambdas/ai/conversation_enrichment.py",
        "description": (
            "The conversational-capture enrichment layer (#1577) — coach check-in answers, habit "
            "reflections, and field-note responses coded by the same LLM enrichment pass as journal "
            "text. The entry registered here is its pure, deterministic SCOPE POLICY: these signals "
            "are ANALYSIS-ONLY in v1 — they seed hypothesis candidates and are visible as context, "
            "but they do not move character or flourishing scoring."
        ),
    },
}

# ── The registry ──────────────────────────────────────────────────────────────
# Recorded fingerprints below were computed against the source as of #544 (2026-07-05
# session 16) — see tests/test_methods_registry.py::test_fingerprints_match_source.
REGISTRY = {
    "pearson_r": _entry(
        "pearson_r",
        "Pearson correlation (r)",
        stats_core.pearson_r,
        "Correlation",
        "r = Σ(x-x̄)(y-ȳ) / √(Σ(x-x̄)² · Σ(y-ȳ)²), clamped to [-1, 1]",
        "Whatever paired series the caller passes in — the function has no lookback of its "
        "own. The platform's primary caller, the weekly correlation compute, passes a 90-day "
        "rolling window (LOOKBACK_DAYS).",
        "Requires n ≥ min_n (default 3, callers commonly raise this to 5); returns None below "
        "that threshold or when either series has zero variance. Measures linear association "
        "only — a real non-linear relationship can score near zero. Not corrected for "
        "day-to-day autocorrelation on its own (see effective_sample_size) — a raw r without "
        "the effective-n-based p-value/CI overstates confidence on daily physiological series.",
        "317f3c35ee72",
        min_n=3,
        used_by=(
            "The correlation engine (/method/intelligence/), tools_training zone-2 and "
            "exercise-efficiency correlations, get_cross_source_correlation."
        ),
    ),
    "spearman_rho": _entry(
        "spearman_rho",
        "Spearman rank correlation (rho)",
        stats_core.spearman_rho,
        "Correlation",
        "rho = Pearson r over the mid-ranks of each series (ties averaged, 1-based)",
        "Whatever paired series the caller passes in — no lookback of its own. The data room's "
        "pair table (/api/pairs, #5532) passes the genesis-to-today daily series at lags -2…+2.",
        "Requires n ≥ min_n (default 3); returns None below that or when every value on one side "
        "is tied. Reads monotone association, so a curved but one-directional relationship scores "
        "where Pearson under-reads it, and one outlying day moves it by one rank, not by its "
        "distance. Not corrected for day-to-day autocorrelation on its own — served beside "
        "effective_sample_size, never alone (ADR-105).",
        "876e2e684937",
        min_n=3,
        used_by="/api/pairs (the v9 data room's compare/lag panel), served beside pearson_r on the same pairs.",
    ),
    "lag1_autocorr": _entry(
        "lag1_autocorr",
        "Lag-1 autocorrelation",
        stats_core.lag1_autocorr,
        "Correlation",
        "r1 = Σ(xₜ-x̄)(xₜ₊₁-x̄) / Σ(xₜ-x̄)², clamped to [-1, 1]",
        "Caller-supplied series, in the order given — treats the series as one continuous "
        "sequence with no gap-awareness (a missing day is not distinguished from a lag of 1).",
        "Returns 0.0 (no detectable memory) below n=3 or zero variance, which makes the "
        "downstream effective-n correction a no-op rather than an error. A helper, not a "
        "reported statistic on its own — it feeds effective_sample_size.",
        "1a46a46d39ca",
    ),
    "effective_sample_size": _entry(
        "effective_sample_size",
        "Effective sample size (n_eff)",
        stats_core.effective_sample_size,
        "Correlation",
        "Single series: n_eff = n·(1-r1)/(1+r1). Paired (Pyper & Peterman 1998): " "n_eff = n·(1-r1x·r1y)/(1+r1x·r1y)",
        "Same series/window as the r or mean it's correcting.",
        "Clamped to [2, n] — a negative-autocorrelation 'bonus' (n_eff > n) is discarded so "
        "the correction only ever moves toward conservatism, never inflates apparent evidence. "
        "First-order (Bartlett/AR(1)) only — does not model higher-order or seasonal "
        "autocorrelation. The core answer to the ADR-105 rule that daily physiological series "
        "(recovery, HRV, weight) are not i.i.d. and raw n overstates the evidence.",
        "9ff962e2c609",
        used_by="Every correlation surface: correlation_report (mcp/helpers.py), tools_training, the weekly correlation compute.",
    ),
    "pearson_p_value": _entry(
        "pearson_p_value",
        "Pearson p-value",
        stats_core.pearson_p_value,
        "Correlation",
        "Two-tailed via the t-distribution: t = r·√df / √(1-r²), df = n-2; erf-based normal "
        "approximation with a small-df shrink z = t·√(df/(df+2)) below df=30",
        "Takes fractional n, so it composes directly with effective_sample_size's "
        "autocorrelation-corrected n_eff rather than the raw observation count.",
        "None when |r| ≥ 1 or n ≤ 2. Accurate to ~3 decimals for df > 10, conservative "
        "(slightly wider) below — a stated intentional trade-off, not an unhandled edge case. "
        "Always compute on n_eff for daily series, never raw n (ADR-105).",
        "132e2e353de4",
        used_by="correlation_report (the ONE correlation-reporting helper, replacing 6 duplicate copies), tools_training.",
    ),
    "fisher_ci": _entry(
        "fisher_ci",
        "Correlation confidence interval (Fisher z)",
        stats_core.fisher_ci,
        "Correlation",
        "z_r = atanh(r); CI = tanh(z_r ± z_crit·SE), SE = 1/√(n-3)",
        "Same n as the r it's bounding — pass effective_sample_size's n_eff for " "autocorrelated daily series.",
        "None when |r| ≥ 1 or n ≤ 3. Supports exactly four confidence levels (0.80, 0.90, "
        "0.95, 0.99) — anything else raises ValueError rather than silently approximating.",
        "5d18f372e25e",
        used_by="correlation_report, tools_training correlation reads.",
    ),
    "correlation_evidence": _entry(
        "correlation_evidence",
        "Correlation evidence score (Evidence Bar)",
        stats_core.correlation_evidence,
        "Correlation",
        "score = 0.5·s_n + 0.3·s_ci + 0.2·s_fdr, s_n = min(1, log1p(n_eff-2)/log1p(88)) "
        "(0 at n_eff≤2, ~0.67 at n_eff=21, 1.0 at n_eff≥90), s_ci = max(0, 1 - width of "
        "the 95% Fisher CI on r), s_fdr = 1 if fdr_significant is True else 0",
        "The same (r, n, n_eff, fdr_significant) a caller already computed for one " "correlation claim — no lookback of its own.",
        "Tolerant of None/garbage inputs (returns the honest low/zero shape rather than "
        "raising) since it sits on a public serving path. `level` (high/medium/low) "
        "mirrors charts.js's client-side n thresholds (≥21/≥8) so the served level and "
        "every existing confidence treatment read the same grammar. `ci95`/`ci_width` "
        "are None (never a fabricated band) when no CI is computable; `fdr_significant` "
        "is None (never coerced to False) when the batch was never checked. #1372's ONE "
        "deterministic source for the public Evidence Bar — no authored strength grades "
        "anywhere, every component computed.",
        # Re-recorded 2026-10-12 (#4892). METHOD unchanged, prose re-read: the only source
        # change is `int(n)` now also catching OverflowError (n=inf raised before, which
        # broke the "tolerant of None/garbage" promise above — found by the new property
        # test tests/test_prop_stats_core.py). The prose is now true for that input too.
        "0c57a8063eaa",
        used_by=(
            "The Evidence Bar on /api/vitals correlations (site_api_discovery.py) and the "
            "correlation ledger surface (site_api_ledger.py) — every published correlation "
            "claim's per-claim evidence readout."
        ),
    ),
    "moving_block_bootstrap_ci": _entry(
        "moving_block_bootstrap_ci",
        "Moving-block bootstrap CI",
        stats_core.moving_block_bootstrap_ci,
        "Interval estimation",
        "Percentile CI over 1000 resamples of contiguous blocks (default block length "
        "n^(1/3), floored at 2) — preserves short-range autocorrelation that i.i.d. "
        "resampling would destroy",
        "Caller-supplied series (paired or single); a fixed seed (1337) makes the interval "
        "reproducible for identical input — same data always yields the same interval.",
        "Needs n ≥ 5, and at least 100 of the 1000 replicates must produce a valid statistic "
        "or the call returns None (e.g. degenerate resamples with zero variance). Default "
        "statistic is Pearson r (paired) or the mean (single series); a custom stat may be "
        "passed in. Only 4 confidence levels supported (see fisher_ci).",
        "364a826647e5",
        min_n=5,
        used_by="weight_trend.py (the weight-rate confidence interval on /api/journey, #535).",
    ),
    "bootstrap_mean_diff_ci": _entry(
        "bootstrap_mean_diff_ci",
        "Bootstrap CI for a mean difference",
        stats_core.bootstrap_mean_diff_ci,
        "Interval estimation",
        "Block-resamples baseline and window series independently (1000 replicates each), "
        "returns the percentile CI of mean(window) - mean(baseline)",
        "The two series the caller defines as 'baseline' and 'window' — the n-of-1 "
        "experiment primitive: is this metric different in the test window than before it "
        "started, and by how much?",
        "Both series need n ≥ 5 or the call returns None. Independent block-resampling means "
        "it does not account for any correlation between the baseline and window periods "
        "themselves (e.g. a slow seasonal drift spanning both).",
        "38bbf01a47f3",
        min_n=5,
        used_by="experiment_design.py (evaluate_design) — the n-of-1 pre-registered experiment analysis (#539).",
    ),
    "cohens_d": _entry(
        "cohens_d",
        "Cohen's d (effect size)",
        stats_core.cohens_d,
        "Effect size",
        "d = (mean(window) - mean(baseline)) / pooled SD, pooled SD from both groups' " "sample variances",
        "The same two caller-supplied series as bootstrap_mean_diff_ci — the two are always "
        "reported together (a CI without a size, or a size without a CI, is half the honesty "
        "bar).",
        "None when either group has n < 2 or pooled SD is 0. A standardized magnitude, not a "
        "significance test — always report alongside the bootstrap CI, never alone.",
        "6e8b79c3da55",
        used_by="experiment_design.py (evaluate_design).",
    ),
    "start_point_randomization_test": _entry(
        "start_point_randomization_test",
        "Start-point randomization test (SCED)",
        stats_core.start_point_randomization_test,
        "Randomization inference",
        "For every candidate start k the pre-declared window could have produced: "
        "T(k) = mean(post_k) - mean(pre_k), washout excluded identically at each; "
        "one-sided p = #{T(k) at least as extreme as the observed split} / k_valid",
        "The full daily series of the pre-registered criterion metric, from baseline_days "
        "before the declared window's first candidate through the experiment's end — one "
        "continuous series, so every candidate start sees the same data.",
        "Only valid when the start was actually DRAWN at random from the frozen window "
        "(experiment_design.draw_start_date) — applied to a hand-picked start it is decorative, "
        "not inferential. Exact under the randomization performed, so no independence assumption "
        "is needed (the autocorrelation objection to parametric tests on N=1 daily series does "
        "not apply), but resolution is capped at p = 1/k: a 7-14 day window can never report "
        "below 1/7-1/14, which is a granularity floor, not high precision. Candidates with a "
        "thin arm (< 5 points after gaps) are excluded and reported in n_excluded; a pure "
        "pre-existing linear trend scores p ≈ 1 by construction — the coincident-trend "
        "confound the design exists to defeat.",
        "dfce6c20abd5",
        min_n=2,
        used_by=(
            "experiment_design.randomization_test — the end_experiment close-path analysis for "
            "randomized-start designs (#1413); reported on /data/ experiment cards next to the "
            "effect + CI, and in the analysis summary sentence."
        ),
    ),
    "bsts_lite_counterfactual": _entry(
        "bsts_lite_counterfactual",
        "BSTS-lite synthetic-control counterfactual (the Ghost)",
        bsts_lite.fit_counterfactual,
        "Randomization inference",
        "y_t = beta·[1, controls_t] + mu_t + eps_t with mu a local-level random walk; "
        "beta by OLS on the pre-period, level variances by maximum innovations likelihood "
        "over a fixed signal-to-noise grid; post-period ghost = frozen level + regression, "
        "variance P_T + t·sigma_eta² + sigma_eps² + OLS prediction covariance",
        "The pre-period declared in the FROZEN design spec (pre_days before the intervention "
        "start, default 28) for fitting; the washout-trimmed post-period for the effect. Only "
        "days where the criterion AND every declared control have values — gaps dropped and "
        "counted, never imputed.",
        "Spec (controls, pre-window, MAPE gate) is frozen at pre-registration — applied post-hoc "
        "it is spec shopping, which the design gate exists to forbid. The ghost is withheld with "
        "a stated reason when the pre-period one-step-ahead MAPE exceeds the frozen gate, when "
        "fewer than 14 aligned pre-days exist, or when MAPE is unevaluable (criterion near zero). "
        "First-order only: a local level plus static regression — no seasonality or dynamic "
        "coefficients, so a strong weekly cycle the controls don't carry inflates MAPE and "
        "(correctly) withholds the ghost. The effect CI uses the full forecast-error covariance "
        "(shared level error correlates post days); the interval widens with distance from start "
        "by construction — the model's honesty about extrapolation, drawn as-is on the card.",
        "e21e6e635149",
        min_n=14,
        used_by=(
            "experiment_design.counterfactual_analysis — the end_experiment close path for designs "
            "that froze a counterfactual spec (#1410); rendered on /data/ experiment cards as the "
            "ghost trace + widening band, and in the analysis summary sentence."
        ),
    ),
    "ewma_fit": _entry(
        "ewma_fit",
        "EWMA fit (simple exponential smoothing)",
        stats_core.ewma_fit,
        "Forecasting",
        "level update: levelₜ = levelₜ₋₁ + α·(xₜ - levelₜ₋₁); α chosen by deterministic grid "
        "search over 0.05–0.95 (step 0.05) minimizing one-step-ahead squared error when not "
        "given explicitly",
        "Caller-supplied series in chronological order.",
        "Needs ≥ 4 clean points or returns None. The grid search always picks the same α for "
        "the same data (ties go to the smaller α) — deterministic, no randomness, per ADR-105's "
        "'deterministic computation before any LLM verdict' rule.",
        "be7249b58368",
        used_by="ewma_forecast (below); indirectly, the forecast engine.",
    ),
    "ewma_forecast": _entry(
        "ewma_forecast",
        "EWMA h-step-ahead forecast",
        stats_core.ewma_forecast,
        "Forecasting",
        "Point forecast = final smoothed level; interval width σ_h = σ·√(1 + (h-1)·α²) where "
        "σ is the sample SD of one-step-ahead residuals",
        "Caller-supplied series; the platform's forecast engine runs this daily at 0.80 "
        "confidence — chosen deliberately below the more common 0.95 so the 'did the interval "
        "cover the outcome ~80% of the time?' calibration question is answerable in weeks, not "
        "months.",
        "Needs ≥ min_n clean points (default 10) and ≥ 3 residuals or returns None. An "
        "EXPECTATION extrapolated from the series' own recent pattern — never a causal claim. "
        "Supports only the 4 fisher_ci confidence levels.",
        "454a81e5791d",
        min_n=10,
        used_by="forecast_engine_lambda.py — daily expectations graded into the calibration ledger.",
    ),
    "ewma_series": _entry(
        "ewma_series",
        "EWMA series (exponentially-weighted moving average)",
        stats_core.ewma_series,
        "Forecasting",
        "ewaₜ = α·xₜ + (1-α)·ewaₜ₋₁, with α = 1 - exp(-1/decay_days); optional warm-start seed",
        "Caller-supplied chronological series; EWMA-ACWR runs it with a 7-day (acute) and "
        "28-day (chronic) time-constant over the daily Whoop-strain series.",
        "Recent observations are weighted most, older ones decay smoothly — unlike a flat "
        "rolling mean, which weights its whole window equally and drops days off a cliff at "
        "the edge. ACWR = EWMA(acute)/EWMA(chronic) is a COUPLED ratio: the acute load is a "
        "mathematical component of the chronic load, so they move together by construction "
        "(Lolli et al. 2019) — a directional signal, not a precise injury predictor. The "
        "Gabbett zone thresholds it is compared against are population-derived (ADR-105 r4).",
        "c74d381d2ed0",
        used_by="acwr_compute_lambda.py (EWMA-ACWR, #543); mcp/helpers.compute_ewa.",
    ),
    "detect_changepoints": _entry(
        "detect_changepoints",
        "Changepoint detection (abrupt level shift)",
        stats_core.detect_changepoints,
        "Changepoint detection",
        "Binary segmentation: recursively finds the strongest single-changepoint split "
        "(CUSUM-style max-statistic scan, _single_changepoint) in each sub-segment, up "
        "to max_changepoints (default 3); each accepted break must clear a "
        "Bonferroni-corrected confidence gate (default 0.99) AND a |Cohen's d| ≥ "
        "min_effect (default 1.0) magnitude gate",
        "Caller-supplied chronological series (None/non-numeric dropped, order kept); "
        "the one registered consumer runs it over a 60-day lookback "
        "(CHANGEPOINT_WINDOW_DAYS) and only surfaces breaks dated within the trailing "
        "28 days (CHANGEPOINT_RECENT_DAYS) as actionable.",
        "Needs ≥ 2·min_segment (default 7) clean points on both sides of a candidate "
        "split or returns status 'insufficient_data' with an empty changepoint list — "
        "no shift is ever claimed that can't be tested. Finds abrupt LEVEL shifts only, "
        "not gradual drift (see the platform's separate slow-drift window comparison) "
        "or seasonal breaks. Binary segmentation is greedy (strongest break first), not "
        "exhaustive, so a real but smaller simultaneous break can be missed. "
        "SCOPE NOTE (#542, the deliberately weaker exemplar of this hygiene pass, "
        "#3449): as of this entry the only registered consumer is the daily-insight "
        "compute's priority-3/4 injection into the DAILY EMAIL BRIEF, a private "
        "single-recipient surface — not the public website. This entry documents it "
        "anyway because the registry's contract is 'every stat the platform publishes', "
        "and a personal daily brief is a publication surface even though it is not "
        "public; re-scope this note if a public consumer is added.",
        "f35e0e72f845",
        min_n=14,
        used_by=(
            "daily_insight_compute_lambda.py's _compute_changepoints (IC-31, #542) — HRV / "
            "Resting HR / Weight level-shift detection injected into the daily brief's "
            "priority queue. No public website consumer as of #3449."
        ),
    ),
    "bh_fdr": _entry(
        "bh_fdr",
        "Benjamini-Hochberg FDR correction",
        stats_core.bh_fdr,
        "Multiple comparisons",
        "Sort p-values ascending; adjusted p(k) = min(1, m/(k+1) · p(k)), then enforced "
        "monotone non-decreasing from the largest rank down",
        "Applied across one batch of simultaneous comparisons (e.g. all correlation pairs "
        "computed by one tool call) — not across the platform's entire history of tests.",
        "None entries (untestable pairs) pass through unadjusted and don't count toward m. "
        "Controls the FALSE DISCOVERY rate, not the false-positive rate of any single test — "
        "with dozens of simultaneous correlation pairs, some individually-significant p-values will "
        "still be flagged non-significant after correction, by design.",
        "2e5c4e316de7",
        used_by="correlation_report (per-tool FDR across every correlation in a batch).",
    ),
    "brier_score": _entry(
        "brier_score",
        "Brier score",
        stats_core.brier_score,
        "Calibration",
        "mean((p - y)²) over all (stated probability, realized outcome) pairs",
        "Every resolved prediction to date for the surface being scored (a coach, the "
        "hypothesis engine, or platform-wide) — grows as more predictions resolve, never a "
        "fixed lookback.",
        "0.0 is perfect, 0.25 is the always-say-50% baseline, 1.0 is confidently-wrong-every-"
        "time. None when there are no valid (probability in [0,1], outcome in {0,1}) pairs — "
        "an unresolved or too-new coach shows no score rather than a misleading 0.",
        "6a38b3284b68",
        used_by="The calibration scoreboard (/method/calibration/), /api/calibration, /api/coach_team, the coach track-record MCP tool.",
    ),
    "brier_skill_score": _entry(
        "brier_skill_score",
        "Brier skill score",
        stats_core.brier_skill_score,
        "Calibration",
        "1 - (Brier score / Brier score of the base-rate climatology forecast)",
        "Same pair set as the Brier score it's compared against.",
        "None when fewer than 2 pairs or every outcome is identical (skill is undefined "
        "against a degenerate base rate). 1.0 is perfect, 0.0 means no better than always "
        "guessing the observed base rate, negative means worse than that baseline — the "
        "honest 'does stated confidence beat just guessing the average?' number.",
        "0588098f2bb8",
        used_by="The calibration scoreboard.",
    ),
    "reliability_bins": _entry(
        "reliability_bins",
        "Reliability curve (calibration bins)",
        stats_core.reliability_bins,
        "Calibration",
        "Splits [0,1] into n_bins equal bands (default 10); each non-empty bin reports mean " "stated confidence vs. observed outcome rate",
        "Same pair set as the Brier score for that surface.",
        "Empty list when there are no valid pairs. Bins with very few points can show a noisy "
        "observed rate — the bin's n is always reported alongside so a 1-of-1 bin isn't read "
        "as strong evidence.",
        "257a92e7d9fc",
        used_by="The calibration scoreboard's reliability curve.",
    ),
    "calibration_score_pairs": _entry(
        "calibration_score_pairs",
        "Calibration summary (n, Brier, reliability, verdict)",
        calibration_core.score_pairs,
        "Calibration",
        "Composes brier_score + brier_skill_score + reliability_bins over the same " "(confidence, outcome) pairs into one summary dict",
        "Every resolved prediction for the coach/surface being scored, to date.",
        "Needs at least 1 resolved pair to report accuracy_pct; the v1 verdict field "
        "(deprecated 2026-11-09 — see calibration_v2_*) needs ≥ 5. Below those thresholds the relevant field is None "
        "rather than a guess dressed as a number. Also reports `skilled` (Brier skill > 0?) — "
        "calibrated (reliability: stated confidence tracks observed rates) and skilled (beats "
        "the base rate) are different claims, and the summary carries both so no surface can "
        "conflate them (#1370). Reports `accuracy_ci95` — the 95% Wilson interval on the same "
        "confirmed/n, same percentage-point units as accuracy_pct — whenever n > 0 (#3450, "
        "ADR-105): a bare accuracy_pct off a small n reads as more precise than it is (21.6% "
        "vs. 'somewhere between 11% and 37%' are different decisions at n=37).",
        "4481a5efb5d7",
        used_by="/api/calibration, /api/coach_team's per-coach calibration line.",
    ),
    "calibration_score_strata": _entry(
        "calibration_score_strata",
        "Pooled calibration card scored against a stratified base rate",
        calibration_core.score_strata,
        "Calibration",
        "Pooled Brier over every stratum's pairs; reference Brier = Σ n_i · bs_ref_i / Σ n_i where bs_ref_i "
        "is stratum i's OWN base-rate Brier; skill = 1 − brier / reference. Over/under-confidence is tripped "
        "by the worst stratum's n-weighted reliability gap (among strata with n ≥ 5), not the pooled gap",
        "Every resolved pair on the platform, partitioned by stratum (coach calls · hypothesis bets · " "interval forecasts), to date.",
        "Pooling strata with different base rates and scoring the pool against ONE pooled base rate can "
        "manufacture a positive skill no stratum has (the pooled reference is worse than either stratum's "
        "own, so knowing the stratum beats it) — the 2026-09-05 lifetime card read skilled with a favourable "
        "verdict while both strata were unskilled (#3550). Against the stratified reference, pooled skill > 0 is "
        "impossible unless a stratum beats its own climatology; `skilled` is additionally forced False when "
        "no stratum is skilled, and each stratum's own n / Brier / skill / gap is served on the card. Same "
        "n ≥ 5 verdict floor and the same fixed ±0.15 gap trip as calibration_verdict (a documented ADR-105 "
        "exception). A stratum with n < 2 or every outcome identical contributes no reference — unknown, "
        "never counted as unskilled. The pooled verdict field is deprecated since 2026-11-09: calibration-v2 "
        "assesses each stratum separately and never pools them.",
        "20068039a956",
        min_n=5,
        used_by="/api/calibration's platform + platform.lifetime cards; the State of Matthew calibration section.",
    ),
    "directional_trend_verdict": _entry(
        "directional_trend_verdict",
        "Directional trend verdict (up / down / flat)",
        _get_ewma_trend,
        "Calibration",
        "slope = (EWMA_now - EWMA_prior_lag7) / |EWMA_prior_lag7| over the metric's trailing "
        "30d series (decay 0.87); slope > +0.02 \u2192 up, < -0.02 \u2192 down, else flat",
        "Trailing 30 days of the predicted metric, minimum 9 observations (else no verdict, " "not a flat one).",
        "The \u00b12% band is a FIXED editorial choice, not derived from each metric's own "
        "trailing variance \u2014 a documented exception to the ADR-105 'thresholds from "
        "personal variance' rule, dated 2026-09-02 (#3448). Its reach is the dominant live "
        "scoring path: every machine spec re-routed to directional evaluation by the #813 "
        "rescue (1,207/1,207 live specs at stamping) is judged against this one band, so a "
        "high-variance metric can clear it on noise and a low-variance metric's real signal "
        "can be absorbed as flat. Re-derive trigger: once a per-metric trailing-variance "
        "baseline exists over a clean cycle window (the September 2026 n\u226530 read is the "
        "first candidate), the band is derived from it as its own measured change.",
        # Re-recorded 2026-09-06 (#3553). The METHOD is unchanged and this prose was
        # re-read against it: same EWMA formula, same ±2% band, same 9-observation
        # floor. What moved is the plumbing around it — `_get_ewma_trend` gained an
        # `include_pilot` pass-through so the commitment grader can read a window that
        # predates the current genesis, and `_get_source_data`'s cache slot is now
        # derived by `source_cache_key`. Neither touches the verdict.
        # Re-recorded 2026-09-23 (#4129). METHOD unchanged, prose re-read: same EWMA,
        # same ±2% band, same 9-observation floor. What moved is the read window in
        # `_fetch_range`: its end bound is now `DATE#{end}~`, so a partition with
        # suffixed sks returns the END day's sub-rows like every other day of the 30.
        # The series still reads only rows carrying the metric field.
        # Re-recorded again 2026-09-23: NO source change. The fingerprint now hashes a
        # module-level runtime object (`table`) by type, not by its env-bearing repr, so
        # this entry no longer depends on TABLE_NAME or test order (see `_value_repr`).
        # Re-recorded 2026-09-28 (#4419). METHOD unchanged, prose re-read: same EWMA, same
        # ±2% band, same 9-observation floor. What moved is `_fetch_range`'s return: it goes
        # through `strava_read_seam`, a no-op for every source but strava, where it drops
        # multi-device duplicate activities and recomputes the day totals.
        # Re-recorded 2026-10-16 (#4630). METHOD unchanged, prose re-read: same EWMA, same
        # ±2% band, same 9-observation floor. What moved is `_get_source_data`: a resolved
        # pseudo-source (`resolved:steps`) reads every source in the registry's steps truth
        # facet and serves the resolved day rows — steps' series is now Whoop-first.
        # Re-recorded 2026-10-31 (#5533). METHOD unchanged, prose re-read: same EWMA, same
        # ±2% band, same 9-observation floor. What moved is `_extract_metric_series`: a
        # behavioral source's zero-entry day (`entries_count == 0`, no `food_log` — the #5519
        # MacroFactor stub) yields NO reading instead of its pre-filled default, so the
        # trailing series is shorter on such days and the 9-observation floor applies to
        # logged days only. Non-behavioral metrics are untouched.
        # Re-recorded 2026-11-12 (public brief, Hevy). METHOD unchanged, prose re-read: same EWMA, same ±2% band, same
        # 9-observation floor. What moved is `_extract_metric_series`: a row the metric's reading rule excludes
        # (`measurable_metrics.row_is_reading` — for Hevy's total_volume_kg, a non-WORKOUT# row such as a routine or a
        # plan, or a session with no load) yields NO reading. Every other metric is untouched.
        # Re-recorded 2026-11-29 (#6401). METHOD unchanged, prose re-read: same EWMA, same ±2% band, same
        # 9-observation floor. What moved is `_extract_metric_series`: it reads the window through
        # `grading_quality.readable_rows` (`health.nutrition_logging.readable_rows`) — the zero-entry day as before,
        # plus a MacroFactor diary row that is a PARTIAL day (`partial_at_export`, imported on its own Pacific day, or
        # not reached by any export since its day ended), which yields NO reading instead of part of a day. Every
        # non-food metric is untouched.
        "fa4af4ec3b17",
        min_n=9,
        used_by=(
            "Coach prediction grading \u2014 since #4617 only a direction call with no filing date "
            "(every dated call is graded by directional_window_verdict)."
        ),
    ),
    "directional_window_verdict": _entry(
        "directional_window_verdict",
        "Direction call graded across its own window (up / down / flat)",
        _direction_window_measure,
        "Calibration",
        "change = last reading \u2212 first reading of [filed day, filed day + stated window]; "
        "band = median |day-to-day change| of the window's readings (\u00f7 \u221ak for an "
        "N-day-average call, comparing the mean of the first k and last k readings, "
        "k = min(N, readings \u00f7 2)); change > band \u2192 up, < \u2212band \u2192 down, else flat",
        "The call's own stated window (the domain-clamped window when none is stated), from "
        "the day it was filed \u2014 genesis for a call sealed before day one. Readings after "
        "the window's last day never enter. At least 4 readings, the first and last within "
        "2 days of their edges, else no verdict (never a flat one).",
        "The band is derived from the subject's own day-to-day variance inside the window "
        "(ADR-105), about one standard deviation of the first-minus-last difference a "
        "no-change series would produce \u2014 so a single noisy edge reading (a partial "
        "day of steps) can still decide a raw-reading call; the N-day-average calls smooth "
        "it. The median step includes any real trend per day, which widens the band slightly "
        "on a steadily moving series. Replaced the latest-readings EWMA check (#4617): two "
        "sealed weight calls it graded flat sat on a window where the served weigh-ins fell "
        "more than ten pounds.",
        "e6fd28082ad4",
        min_n=4,
        used_by="Coach prediction grading \u2014 every dated direction call, and every machine spec the #813 rescue re-routes.",
    ),
    "calibration_verdict": _entry(
        "calibration_verdict",
        "Calibration verdict v1 (RETIRED from every page 2026-11-09)",
        calibration_core.score_pairs,
        "Calibration",
        "Weighted mean gap = Σ(bin_n · (bin_mean_confidence - bin_observed_rate)) / Σ(bin_n); one word per "
        "forecaster from a fixed ±0.15 trip on that gap, a Brier-skill gate and a one-band withhold rule",
        "Same reliability bins as reliability_bins for that surface.",
        "RETIRED (owner ruling 2026-11-09): replaced on every page by calibration-v2 (calibration_v2_*), because "
        "one fixed threshold answered three different questions — can calibration be estimated, is there over- or "
        "under-confidence, is there skill — at once. The ±0.15 trip was a fixed editorial choice with no "
        "uncertainty statement. The field is still computed and served on /api/calibration for API compatibility "
        "only, listed as deprecated in its `calibration_method` block; no page renders it.",
        "4481a5efb5d7",
        min_n=5,
        used_by="Nothing on the site since 2026-11-09 — a deprecated API field.",
    ),
    "credibility_label": _entry(
        "credibility_label",
        "Coarse credibility ladder v1 (RETIRED from every page 2026-11-09)",
        calibration_core.score_pairs,
        "Calibration",
        "A five-rung word and a 0–100 score from n, the Brier score (0.15 / 0.20 cut points) and the sign of the " "Brier skill",
        "Same pair set as the Brier score for that surface.",
        "RETIRED (owner ruling 2026-11-09) with the v1 calibration verdict: its cut points were fixed rather than "
        "derived, and a single at-a-glance word cannot carry an interval. Still served on /api/calibration for API "
        "compatibility only (deprecated in `calibration_method`); no page renders it.",
        "4481a5efb5d7",
        used_by="Nothing on the site since 2026-11-09 — a deprecated API field.",
    ),
    "calibration_v2_estimability": _entry(
        "calibration_v2_estimability",
        "Calibration v2, question 1 — can calibration across confidence levels be estimated?",
        calibration_v2.estimability,
        "Calibration",
        "Per stated-confidence level (the reliability curve's ten bands): hits of n with an exact (Clopper-Pearson) "
        "95% interval. Across levels: estimable only with ≥ 2 levels of ≥ 17 calls (17 = the fewest calls whose "
        "exact interval is ≤ 0.5 wide at any hit count, derived not typed) and ≥ 20 calls of the rarer outcome "
        "(10 events per parameter × 2); then the logistic recalibration slope (Cox 1958) with a Wald 95% interval",
        "This season's publication-eligible decided calls of one forecaster, or one platform stratum (never pooled).",
        "Answers only whether an across-level number can be reported — no label depends on it. Calls that share a "
        "metric and a window are not independent, so the interval is optimistic. Constants fixed before any "
        "per-coach output was computed (docs/methods/CALIBRATION_V2.md).",
        "825f23726320",
        min_n=17,
        used_by="/api/calibration assessment_v2; /method/calibration/; /api/coach_team; /method/grade-your-coach/ (browser port).",
    ),
    "calibration_v2_confidence_direction": _entry(
        "calibration_v2_confidence_direction",
        "Calibration v2, question 2 — over- or under-confidence at an observed confidence level",
        calibration_v2.confidence_direction,
        "Calibration",
        "At every level with a resolved call: an exact two-sided binomial test of its hits against its mean stated "
        "confidence; Holm-adjusted across the levels tested, family-wise α = 0.05 per forecaster. A rejecting "
        "level reads over-confident (came true less often than stated) or under-confident; both directions read "
        "mixed; otherwise 'consistent with stated confidence (not established)', or 'insufficient evidence' "
        "when no level could have rejected at its most extreme result",
        "This season's publication-eligible decided calls of one forecaster, or one platform stratum (never pooled).",
        "A finding names its level and is never a statement about calibration across levels. Not detecting a "
        "departure is never proof of good calibration. Mixed stated values inside a level make the test "
        "conservative; shared metrics and windows make the p-values optimistic.",
        "3e096cce7d05",
        min_n=1,
        used_by="/api/calibration assessment_v2; /method/calibration/; /api/coach_team; /method/grade-your-coach/ (browser port).",
    ),
    "calibration_v2_skill": _entry(
        "calibration_v2_skill",
        "Calibration v2, question 3 — skill against the same-call baseline",
        calibration_v2.skill_vs_baseline,
        "Calibration",
        "Paired against the guess that nothing changes, scored on the SAME calls by the same grader: exact sign "
        "test on the calls only one of the two got right; estimate = hit-rate difference (coach − guess), its "
        "interval exact conditional on the disagreements (Clopper-Pearson), Bonferroni-adjusted across the "
        "number / direction / yes-no / sealed records, which are never added together",
        "This season's publication-eligible decided calls of one coach that the guess could also score.",
        "'Advantage' only when the interval is wholly above 0; 'the guess did better' only when wholly below; "
        "otherwise 'no demonstrated advantage'. Strata with no baseline (hypotheses, interval forecasts) answer "
        "'no baseline'. Unscorable and not-yet-scored calls are counted and shown, never dropped.",
        "b0c27e26ae69",
        used_by="/api/calibration assessment_v2; /method/calibration/; /api/coach_team.",
    ),
    "conversational_enrichment_scope": _entry(
        "conversational_enrichment_scope",
        "Conversational enrichment signals — analysis-only scope",
        conversation_enrichment.enrichment_policy,
        "Provenance",
        "scope = analysis_only (v1, #1577): LLM-coded signals from coach check-in answers, habit reflections, "
        "field-note responses and — since #1708 — reactions to the coach's weekly Horizons pick "
        "(channel prescription_reaction) seed HYPO_CANDIDATE# rows (channel-tagged) and are visible as enriched "
        "context, but they do NOT enter character or flourishing scoring. Absence of conversation is 'no data', "
        "never a zero (ADR-104). Dedup vs the journal (AC4): content-hash equality, or a ≥40-char normalized "
        "containment match.",
        "Rolling 14-day sweep on the daily 6:30 AM enrichment cadence; each record is coded once "
        "(re-coded only on a schema bump or explicit force).",
        "These numbers are a language model's (Haiku) reading of short conversational prose — never sensor data, and "
        "shorter/noisier input than a journal entry. ANALYSIS-ONLY by declared policy: promotion into character or "
        "flourishing scoring requires personal-variance thresholds derived from an observed baseline FIRST (ADR-105) "
        "plus a human re-review of this entry — the fingerprint below trips if the policy function changes without "
        "that review. Causal hints survive only the deterministic verbatim-quote grounding gate (ADR-104). "
        "Enrichment pauses at budget tier 1 (internal band, ADR-125); paused windows are visible as unenriched "
        "records, never fabricated. The #1708 prescription_reaction channel inherits this scope unchanged: it "
        "calibrates the DETERMINISTIC Horizons reaction ledger (counts only, no model verdict) and moves no scoring.",
        "706b7e77a7fa",
        min_n=None,
        used_by=(
            "journal_analyzer_lambda HYPO_CANDIDATE# aggregation (channel provenance on every quote) → the weekly "
            "hypothesis engine's candidate seeding; enriched context wherever enriched_* fields are read."
        ),
    ),
}


def get_registry():
    """The full registry, keyed by stat id."""
    return REGISTRY


def get_stat(stat_id):
    """One entry, or None — the lookup a future provenance popover (#584) would call."""
    return REGISTRY.get(stat_id)


def list_stats():
    """All entries as a list, insertion order (roughly: correlation → calibration)."""
    return list(REGISTRY.values())


def list_categories():
    """Ordered, de-duplicated category names as they first appear in the registry."""
    seen = []
    for entry in REGISTRY.values():
        if entry["category"] not in seen:
            seen.append(entry["category"])
    return seen


def verify_fingerprints():
    """Entries whose live source no longer matches the recorded fingerprint.

    Returns a list of {id, function, recorded, live} dicts — empty when everything is
    in sync. Exercised by tests/test_methods_registry.py so a code change to a
    documented function fails CI until a human re-reads the entry and updates
    `recorded_fingerprint` to match.
    """
    stale = []
    for stat_id, entry in REGISTRY.items():
        if entry["fingerprint"] != entry["recorded_fingerprint"]:
            stale.append(
                {
                    "id": stat_id,
                    "function": f"{entry['module']}.{entry['function']}",
                    "recorded": entry["recorded_fingerprint"],
                    "live": entry["fingerprint"],
                }
            )
    return stale
