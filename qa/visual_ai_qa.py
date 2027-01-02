#!/usr/bin/env python3
"""
visual_ai_qa.py — Claude (Bedrock) semantic vision QA over the visual_qa.py screenshots.

The companion to qa/visual_qa.py. The deterministic harness answers "did the
elements/APIs/interactions work"; this layer answers the question pixel-diff can't on a
data-driven site: **does each page actually LOOK right** — charts populated, no broken/garbled
renders, no clipped/overlapping text, no raw tokens (undefined/NaN/[object Object]) — while
NOT flagging legitimate sparse-data states ("N readings so far") that change daily.

It feeds each page's screenshots (full-page + chart crops) to Claude via the existing
`lambdas/bedrock_client.invoke()` (Haiku-primary, vision-capable, ~$0.001/image) and asks for
a structured JSON verdict. Verdicts merge back into the harness `results`:
  - severity "high"  → adds an issue + flips the page to FAIL
  - severity "med"/"low" → adds a warning (advisory)

The judge only ever grades an image it can actually READ (#3067). Fitting Bedrock's
8000px reject limit is not enough: the model's own input pipeline then resizes to its
native resolution tier, so a 1440x17271 full-page capture arrives at ~9% scale with
every glyph illegible, and the model returns a high "illegibly small text" verdict
about the degraded input rather than the page. `_prepare_tiles` slices any capture
taller than the derived legibility bound into overlapping full-width sections — the
judge still sees the whole page, at a resolution where body text clears the site's own
11px floor. Pages inside the bound are sent unchanged, as one image, at no extra cost.

Degrades cleanly: if Bedrock/`bedrock_client` is unavailable, AI-QA is skipped with a
warning — the deterministic checks still stand. Budget-aware (#1428): checks
budget_guard feature "visual_ai_qa" (OPERATOR-TRUTH band — pauses at tier 3 only since
the ADR-125 2026-08-03 amendment, #1927; it was tier >= 1 and therefore dark 26 of 30
days) UPFRONT and reports an explicit SKIPPED-BY-BUDGET status + CloudWatch metric — the
same honest-pause contract #1440 gave reader_truth_qa, not a per-page "AI-QA error"
from the bedrock_client Tier-3 hard-stop backstop.

Tiered by page (#1428): visual_qa.run_sweep can restrict WHICH captured pages get
handed to assess_results via its `ai_qa_max_tier` param — CI's deploy-time gate passes
tier 1 only (the 6 flagship doors); the weekly standalone schedule passes no filter
(full surface). assess_results itself has no tier logic — it assesses whatever list of
results it's given; the caller does the filtering.

Entry point: `assess_results(results)` — mutates the list in place, returns a status dict.
Called by visual_qa.run_sweep when `--ai-qa` is passed; also runnable standalone on a
report.json.

Second entry point (#1095): `assess_reader_truth(results)` — the PHASE-AWARE truth
pass over the harness's rendered-prose dumps (visual_qa.py --reader-truth). Where
the vision prompt above deliberately judges rendering only, this one judges whether
the words/numbers CAN BE TRUE at the current experiment day (temporal contradictions,
impossible numbers, duplicated narratives across surfaces, audience violations).
The rubric lives in lambdas/reader_truth_qa.py — shared with the nightly qa_smoke
hook (#1096) so the two nets can never drift apart. Verdicts merge exactly like
AI-vision: "high" → FAIL, "med"/"low" → warning. Budget-aware: the gate pauses at
tier 3 only (budget_guard feature "reader_truth_qa" — operator-truth band, ADR-125 as
amended by #1927) with an honest printed/warned skip, never silent green.
"""

import base64
import contextlib
import functools
import io
import json
import math
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import truth_baseline_audit  # the reader-truth debt ledger (#2956) — same dir

# Haiku cross-region profile (vision-capable, cheap). bedrock_client maps the short name.
_VISION_MODEL = os.environ.get("VISUAL_AI_MODEL", "claude-haiku-4-5-20251001")
_MAX_IMAGES_PER_PAGE = int(os.environ.get("VISUAL_AI_MAX_IMAGES", "3"))

# Bedrock/Anthropic vision hard limits (#2973): an image over 8000px in EITHER
# dimension — or over ~5MB decoded — is rejected outright with a
# ValidationException on messages.*.content.*.image.source. Tall full-page
# captures cross the dimension cap routinely: in run 32580634729 home.png was
# 1440x11827 and protocols.png 1440x9200, and both pages went silently
# unevaluated. _prepare_image downscales to fit BEFORE the call; the model's
# own input pipeline resizes far below 8000px anyway, so the downscale loses
# nothing the oracle would have seen.
_BEDROCK_MAX_DIM = 8000
_BEDROCK_MAX_BYTES = 5 * 1024 * 1024

# ── Judge-legibility bound (#3067) ────────────────────────────────────────────
# The caps above are only the REJECT limits. Fitting them does NOT mean the
# judge can read the page: before the model sees an image, Anthropic's own input
# pipeline downscales it to the model's native resolution tier. For the STANDARD
# tier — every model released before Claude 4.7, which includes the Haiku this
# judge runs on — that tier is a 1568px long edge AND a 1568 visual-token
# budget, where one visual token is a 28x28px patch
# (platform.claude.com/docs/en/build-with-claude/vision).
#
# So the Story/build-dispatches capture (1440x17271) reaches the judge at scale
# 1568/17271 = 0.09: body text set at 17px renders ~1.5px, every glyph is mush,
# and the model returns a high "illegibly small text" verdict that describes the
# degraded INPUT, not the page (run 32668047541, and once before that). Sizing
# tiles to _BEDROCK_MAX_DIM would not fix it — a 1440x8000 tile still lands at
# scale 0.20. The bound has to come from the resize the model actually applies.
_MODEL_MAX_LONG_EDGE = 1568
_MODEL_MAX_VISUAL_TOKENS = 1568
_VISUAL_TOKEN_PX = 28

# The two ends of the legibility ratio, both derived rather than invented:
#   - body text ships at --fs-body: 1.0625rem == 17px (site/assets/css/tokens.css)
#   - 11px is the site's own legibility floor — visual_qa.SVG_TEXT_FLOOR_PX (#1210),
#     the same number the deterministic SVG/HTML text-floor audits enforce.
# Both are pinned to their sources by tests/test_visual_ai_qa.py, so neither can
# drift into a magic number.
_BODY_TEXT_PX = 17.0
_MIN_LEGIBLE_TEXT_PX = 11.0
_MIN_LEGIBLE_SCALE = _MIN_LEGIBLE_TEXT_PX / _BODY_TEXT_PX

# Neighbouring tiles share this fraction of their height, so an element sliced at
# a seam still appears whole in one of the two tiles.
_TILE_OVERLAP_FRAC = 0.05

# Ceiling on image blocks in ONE Bedrock message. The API allows 100 per request
# on a 200k-context model like Haiku 4.5; this sits far below that so a
# pathologically tall capture becomes a NAMED failure (→ UNEVALUATED → FAIL,
# #2973) instead of a silently truncated view of the page.
_MAX_IMAGE_BLOCKS_PER_CALL = 40

# budget_guard._FEATURE_CUTOFF key (#1428) — operator-truth band, pauses at tier 3
# only (ADR-125 as amended by #1927), same posture as reader_truth_qa below.
_BUDGET_FEATURE = "visual_ai_qa"

# ── The per-page verdict budget (#3652) ───────────────────────────────────────
# 700 until 2026-09-06, a bare literal with nothing pinning it. It was not enough,
# and the cost was not a warning: #3540 (correctly) turns a truncated reply into an
# UNEVALUATED FAIL, `visual_qa_verdict.py` (before #3652) read that string as a
# site/**-reachable defect, and the site-deploy rollback therefore reverted EVERY
# `site/**` merge (runs 34056404335 / 34057051481, 2026-09-06).
#
# SIZED AGAINST A MEASURED CEILING, not the next round number — the repo's cure for
# this class (`lambdas/ai/ai_calls.py` 200 -> 600 -> 1500) and NOT a retry, because
# #2893 rules a billed truncation is metered, never retried
# (`tests/test_billed_discarded_ai_2893.py`, `lambdas/ai/ai_transport.py`).
#
#   evidence 1 — the distribution. CloudWatch
#   `LifePlatform/AI::AnthropicOutputTokens{LambdaFunction=visual-ai-qa}`,
#   2026-08-26 -> 09-06 (the metric's full retained history), n=752 calls:
#   p50 158, p90 235, p95 434, p99 637, max 700. That max is CENSORED — 700 was the
#   cap — and `TruncatedResponses{visual-ai-qa}` Sum=6 over the same window (0.80%).
#
#   evidence 2 — the largest COMPLETE verdict, and the chars/token ratio.
#   Run 34057051481 (2026-09-06 20:32Z) returned a full `/coaching/` verdict at
#   615 output tokens; the verdict recovered from that run's `report.json`
#   artifact is 1,863 chars of the indented JSON the model actually emits
#   => 3.03 chars/token for this model+prompt+page.
#
#   evidence 3 — WHAT makes `/coaching/` the long one, and its bound. The #2383
#   page rule asks for one `undated_ai_band` issue per AI-authored band. The
#   complete verdict carried exactly 7 — one per coach in
#   `coach.persona_registry.display_map(include=("operational",))` — at 163-185
#   chars each (mean 175 ~= 58 tok), over a 641-char fixed scaffold (~212 tok).
#   The rule's full enumeration is the 7 coach cards + the "where the board
#   disagrees" tensions band + the integrator's call = 9 bands, and generic
#   rendering issues stack on top of the page-rule ones.
#
#   the ceiling: 212 + (9 bands + 3 generic-issue headroom) * 58 = 908 tokens.
#
# 1200 is that ceiling plus 32% margin (and ~2.0x the largest complete verdict ever
# observed). It stays below the reader-truth judge's 1500, which covers a 4-6 page
# BATCH rather than one page, so the two budgets remain ordered the way their
# workloads are. Output tokens bill only when produced, so the raise costs nothing
# on the p50 call; the 6 truncated calls would have cost ~$0.0005 more in total.
#
# `tests/test_visual_ai_qa_max_tokens_3652.py` pins this literal AND re-derives the
# inequality from the LIVE roster, so growing the coaching board without growing the
# budget reds a test instead of reverting a deploy.
_VERDICT_MAX_TOKENS = 1200

_PROMPT = """You are a meticulous UI QA reviewer looking at screenshot(s) of ONE page of a \
personal health dashboard ("{name}", path {path}). The site is data-driven — charts and \
numbers legitimately change every day — so judge whether the page RENDERED CORRECTLY, not \
whether the data matches any baseline.

FLAG as problems: a chart frame drawn but blank/empty; broken or garbled SVG/graphics; \
overlapping, clipped, or truncated text; missing or visually-collapsed sections; raw template \
tokens or the literal text "undefined" / "NaN" / "null" / "[object Object]" visible; obvious \
layout breakage or content overflowing its container; unreadable contrast.

DO NOT flag (these are CORRECT): honest sparse-data states such as "N readings so far", \
"awaiting data", or an empty-but-shaped section; normal data variation; intentionally minimal \
design; or a chart simply having few points. An "as of <date> — refresh paused (budget guard)" \
kicker under a coach's read is CORRECT and REQUIRED honesty (#802/#1971): when the budget \
guard holds AI regeneration, a held board read must carry that paused note (a plain "refresh \
paused" when the operating mode holds it, #6748) — it is a \
deliberate disclosure, never stale-content breakage.

SEPARATELY (advisory lens, #1466 — NOT a rendering issue, never put it in "issues"): note \
whether the page has drifted toward generic AI-template gloss — purple-blue gradients, \
glassmorphism, stock SaaS-template geometry (centered hero over a three-card grid), \
decoration with no data behind it, or "unlock your journey"-style SaaS copy. The site's own \
aesthetic (warm paper/ink, ember accents, mono numbers, editorial type) is CORRECT and is \
not gloss.

Respond with ONLY a JSON object, no prose, no markdown fences:
{{"renders_ok": true|false, "charts_populated": "yes"|"no"|"n/a", \
"issues": [{{"type": "string", "severity": "low"|"med"|"high", "note": "string"}}], \
"template_gloss": {{"flagged": true|false, "note": "string"}}, \
"severity": "ok"|"low"|"med"|"high", "summary": "one sentence"}}
Set top-level "severity" to the maximum of the issue severities, or "ok" if there are none; \
"template_gloss" NEVER counts toward severity."""

# #3067 — appended only when a capture had to be tiled to stay legible. Without
# it the fix trades one false-positive class for another: the judge sees an
# element sliced at a tile boundary and reports it as clipped/truncated content.
_TILED_NOTE = (
    "NOTE ON THE IMAGES: this page is too tall to stay readable in one screenshot, so it is "
    "supplied as consecutive full-width horizontal SECTIONS of the SAME page, in order from top "
    "to bottom, with a small overlap between neighbours. Judge them together as ONE page. A "
    "section boundary is an artifact of how the screenshot was split, NOT a rendering fault: "
    "never report content as clipped, truncated, cut off, or overflowing merely because it "
    "continues into the next section, and never report the page as short, empty, or incomplete "
    "because a section begins or ends mid-element."
)

_ICON = {"ok": "✅", "low": "🔵", "med": "🟡", "high": "🔴"}

# #2383 — per-page semantic rules, appended verbatim to the generic prompt for
# the matching harness path. Written with a "med" ceiling so a model misread can
# warn but never single-handedly block the pipeline (prompt rules alone can't
# guarantee structure — reference_prompt_structural_guarantees; _parse_verdict
# still caps stated severity at what the issues support).
_PAGE_RULES = {
    "/coaching/": (
        "PAGE-SPECIFIC RULE (honest dating, ADR-104): every AI-authored band on this page — each "
        'coach\'s read card, the "where the board disagrees" tensions band (including "the '
        "integrator's call\" inside it), and any narrative attributed to a coach — must carry a "
        'visible as-of date: an "as of <date>" kicker or an equivalent dated stamp (e.g. "held '
        'since <date>", a dated week label). If a band presents AI-authored argument or narrative '
        'prose with NO visible date, add an issue of type "undated_ai_band" at severity "med", '
        'naming the band. Honest empty states ("No live disagreements right now…") need no date.'
    ),
}


def _import_bedrock():
    """Import the shared Bedrock client from lambdas/ (added to sys.path)."""
    try:
        lam = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lambdas")
        if lam not in sys.path:
            sys.path.insert(0, lam)
        from ai import bedrock_client  # noqa: E402

        return bedrock_client
    except Exception as e:  # pragma: no cover
        print(f"  ⚠ AI-QA unavailable — could not import bedrock_client: {e}")
        return None


@contextlib.contextmanager
def _attributed(bedrock, feature):
    """`bedrock.attributed_to(feature)` where available, else a null context.

    `bedrock` is whatever `_import_bedrock()` returned or whatever a test injected,
    so the helper cannot assume the symbol exists. The degradation is safe rather
    than silent: the ONE thing that must not happen — the label going missing on
    the real client — is pinned by `test_ci_gate_call_sites_are_actually_wired`
    plus `test_metric_emit_uses_the_resolved_feature_name`, which exercise the
    real `bedrock_client`.
    """
    ctx = getattr(bedrock, "attributed_to", None)
    if ctx is None:
        yield
        return
    with ctx(feature):
        yield


def _attributed_invoke(bedrock, feature):
    """`bedrock.invoke` with every call inside it metered as `feature` (#2888).

    `reader_truth_qa` is stdlib-only by contract (it is imported by the qa-smoke
    Lambda AND by this harness) and takes its `invoke` injected, so the label has
    to be applied on the injected callable rather than inside the rubric module.
    Inside the qa-smoke Lambda nothing changes: the runtime's own function name
    outranks the label, so that copy stays `life-platform-qa-smoke`.
    """

    def _invoke(body, **kwargs):
        with _attributed(bedrock, feature):
            return bedrock.invoke(body, **kwargs)

    return _invoke


def _png_dims(data):
    """(width, height) from a PNG's IHDR header, or None if `data` isn't a PNG."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", data[16:24])


def _prepare_image(path):
    """Return PNG bytes guaranteed inside Bedrock's per-image limits (#2973).

    A capture over the per-dimension cap (tall full-page screenshots) or the
    byte cap is downscaled via Pillow. Raises RuntimeError with a NAMED reason
    when a valid payload cannot be produced — the caller records the page as
    UNEVALUATED and FAILS it. Silently sending a payload Bedrock will reject,
    or silently skipping the page, is the #2973 defect class.
    """
    with open(path, "rb") as f:
        data = f.read()
    dims = _png_dims(data)
    if dims is None:
        raise RuntimeError(f"{os.path.basename(path)} is not a valid PNG — cannot submit to Bedrock")
    w, h = dims
    if w <= _BEDROCK_MAX_DIM and h <= _BEDROCK_MAX_DIM and len(data) <= _BEDROCK_MAX_BYTES:
        return data
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError(
            f"{os.path.basename(path)} is {w}x{h}px / {len(data) / 1e6:.1f}MB — over the Bedrock image limit "
            f"({_BEDROCK_MAX_DIM}px, {_BEDROCK_MAX_BYTES // (1024 * 1024)}MB) and Pillow is not installed to downscale it"
        )
    scale = min(_BEDROCK_MAX_DIM / w, _BEDROCK_MAX_DIM / h, 1.0)
    for _ in range(4):  # the byte cap can demand more shrink than the dimension cap alone
        with Image.open(io.BytesIO(data)) as im:
            buf = io.BytesIO()
            im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS).save(buf, format="PNG", optimize=True)
        out = buf.getvalue()
        if len(out) <= _BEDROCK_MAX_BYTES:
            return out
        scale *= 0.7
    raise RuntimeError(f"{os.path.basename(path)} still exceeds {_BEDROCK_MAX_BYTES // (1024 * 1024)}MB after repeated downscaling")


def _visual_tokens(w, h):
    """Visual-token cost of a w x h image: ceil(w/28) * ceil(h/28) whole patches."""
    # round() before ceil() so an exact patch multiple can't be pushed up a patch by
    # float representation error (1456/28 landing at 52.000000000000007).
    return math.ceil(round(w / _VISUAL_TOKEN_PX, 9)) * math.ceil(round(h / _VISUAL_TOKEN_PX, 9))


@functools.lru_cache(maxsize=4096)
def _model_scale(w, h):
    """The factor the model's OWN input pipeline applies before the judge looks (#3067).

    The documented rule is the largest scale that keeps BOTH the long edge under the
    tier cap and the *whole-patch* token count within the tier budget; images already
    inside both pass through untouched. The patch count is a ceiling on each axis, so
    a plain area calculation is optimistic — it predicts 1920x1080 survives at
    1478x832 when the real pipeline delivers 1456x819. Being optimistic here would
    silently put tiles under the legibility floor, which is the bug, so this walks
    the candidate patch-height rows and takes the best exactly-feasible scale.

    Text in the delivered image renders at this factor times its CSS size.
    """
    if w <= 0 or h <= 0:
        return 0.0
    cap = min(1.0, _MODEL_MAX_LONG_EDGE / max(w, h))
    if _visual_tokens(w * cap, h * cap) <= _MODEL_MAX_VISUAL_TOKENS:
        return cap
    best = 0.0
    for patch_h in range(1, _MODEL_MAX_VISUAL_TOKENS + 1):
        patch_w = _MODEL_MAX_VISUAL_TOKENS // patch_h
        if patch_w < 1:
            break
        s = min(cap, patch_h * _VISUAL_TOKEN_PX / h, patch_w * _VISUAL_TOKEN_PX / w)
        if s > best and _visual_tokens(w * s, h * s) <= _MODEL_MAX_VISUAL_TOKENS:
            best = s
    return best


@functools.lru_cache(maxsize=256)
def _max_legible_height(w):
    """Tallest slice of a `w`-wide capture whose text survives the model downscale.

    The largest h with _model_scale(w, h) >= _MIN_LEGIBLE_SCALE. _model_scale is
    non-increasing in h, so this is a binary search — exact against the real rule,
    where a closed form would have to re-derive its patch ceilings. At the 1440px
    desktop viewport the token budget binds and the answer is ~2038px, which puts
    17px body text at the 11px floor.
    """
    if w <= 0 or _model_scale(w, 1) < _MIN_LEGIBLE_SCALE:
        return 1
    lo, hi = 1, _BEDROCK_MAX_DIM
    if _model_scale(w, hi) >= _MIN_LEGIBLE_SCALE:
        return hi
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _model_scale(w, mid) >= _MIN_LEGIBLE_SCALE:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _encode_within_byte_cap(im, box, name):
    """PNG bytes for `im` cropped to `box`, split further if the encode busts the byte cap.

    Splitting (rather than downscaling) is deliberate: shrinking a tile to fit the
    byte cap would silently undo the legibility guarantee the tile exists for.
    """
    out, pending = [], [box]
    while pending:
        left, top, right, bottom = pending.pop(0)
        buf = io.BytesIO()
        im.crop((left, top, right, bottom)).save(buf, format="PNG", optimize=True)
        payload = buf.getvalue()
        if len(payload) <= _BEDROCK_MAX_BYTES:
            out.append(payload)
            continue
        if bottom - top <= 1:
            raise RuntimeError(f"{name}: a single-pixel row still exceeds {_BEDROCK_MAX_BYTES // (1024 * 1024)}MB")
        mid = top + (bottom - top) // 2
        pending[:0] = [(left, top, right, mid), (left, mid, right, bottom)]
    return out


def _prepare_tiles(path):
    """PNG payload(s) for one capture, each legible to the judge after its resize (#3067).

    A capture at or under the legibility bound returns exactly ONE payload, byte-identical
    to what _prepare_image produces — normal pages are unchanged and cost no more. A taller
    capture is sliced into overlapping full-width tiles covering the WHOLE page, so the
    judge still sees everything, just at a resolution it can actually read.

    Raises RuntimeError with a NAMED reason when no legible payload can be produced; the
    caller records the page UNEVALUATED and FAILS it (#2973). There is no silent-skip and
    no silent-degrade path — those are the defect classes this function exists to avoid.
    """
    with open(path, "rb") as f:
        data = f.read()
    dims = _png_dims(data)
    if dims is None:
        raise RuntimeError(f"{os.path.basename(path)} is not a valid PNG — cannot submit to Bedrock")
    w, h = dims
    tile_h = _max_legible_height(w)
    if h <= tile_h:
        return [_prepare_image(path)]

    name = os.path.basename(path)
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError(
            f"{name} is {w}x{h}px — taller than the {tile_h}px judge-legibility bound (#3067), so a single "
            f"image reaches the model at scale {_model_scale(w, h):.2f} with unreadable text, and Pillow is "
            f"not installed to tile it"
        )

    step = max(1, tile_h - int(tile_h * _TILE_OVERLAP_FRAC))
    tiles, top = [], 0
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        while top < h:
            bottom = min(h, top + tile_h)
            tiles.extend(_encode_within_byte_cap(im, (0, top, w, bottom), name))
            if bottom >= h:
                break
            top += step
    return tiles


def _png_block(payload):
    b64 = base64.b64encode(payload).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}


def _image_blocks(path):
    """Content blocks for one capture — one image, or a labelled run of tiles (#3067).

    Multiple images in one message is a supported Bedrock/Claude shape; labelling each
    one is the documented way to keep them referable in the verdict.
    """
    payloads = _prepare_tiles(path)
    if len(payloads) == 1:
        return [_png_block(payloads[0])]
    blocks = []
    for i, payload in enumerate(payloads, 1):
        blocks.append({"type": "text", "text": f"Section {i} of {len(payloads)} of this page, top to bottom:"})
        blocks.append(_png_block(payload))
    return blocks


# #3540 — the UNEVALUATED contract, this module's half. Until 2026-09-05 both
# the no-JSON and the JSONDecodeError paths below returned
# `{"severity": "ok", "renders_ok": True, ...}` and `assess_results` counted the
# page in `evaluated` — so a judge that answered with prose, with nothing, or
# with a reply cut off at max_tokens (`TruncatedResponses{visual-ai-qa}` Sum = 5
# over 2026-08-21→09-05, live) certified the page as rendering fine. #2973 made
# the EXCEPTION path a named FAIL; this is the same class one level in, on the
# PARSE path.
#
# The field name and the three kinds are deliberately the SAME vocabulary
# `operational/reader_truth_qa` uses, but they are declared here rather than
# imported: this module reaches `lambdas/` only lazily (after `_import_bedrock()`
# puts it on sys.path) and its own tests run with `operational` stubbed as a
# bare namespace, so an import-time dependency would be a new failure mode in a
# module whose whole point is not having one. The two parsers stay separate for
# the same reason plus a real one — the verdict SCHEMAS differ (findings[]/basis/
# rulings there, issues[]/renders_ok/charts_populated/template_gloss here), and
# only the 3-line "find a JSON object or say why not" step is common.
_UNEVALUATED_FIELD = "unevaluated"
_KIND_NO_VERDICT = "no_verdict"
_KIND_UNPARSEABLE = "unparseable"
_KIND_TRUNCATED = "truncated"
_UNEVALUATED_SUMMARY = {
    _KIND_NO_VERDICT: "(no structured verdict)",
    _KIND_UNPARSEABLE: "(unparseable verdict)",
    _KIND_TRUNCATED: "(verdict truncated at max_tokens)",
}


def _unevaluated_verdict(kind, text):
    """The verdict for a reply that carried no readable judgement (#3540).

    `severity` is "unknown" — not "ok" and not "high": it is not a severity any
    caller can gate or clear on, so a future branch that forgets the
    `unevaluated` field falls out of both the FAIL and the PASS arms rather than
    quietly joining one. `renders_ok` is False for the same reason: no one looked.
    """
    return {
        "severity": "unknown",
        "renders_ok": False,
        "summary": _UNEVALUATED_SUMMARY[kind],
        _UNEVALUATED_FIELD: kind,
        "raw": (text or "")[:200],
    }


def _response_text(resp):
    """Concatenate the text blocks of a Bedrock Messages response; never raises."""
    if not isinstance(resp, dict):
        return ""
    return "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")


def _verdict_unreadable_kind(resp):
    """The UNEVALUATED kind for a RAW judge response, or None if it is readable (#3688).

    The #3540 routing decision lifted out of `_assess_page` so that ONE definition
    both decides whether to re-ask and records the final outcome. `stop_reason`
    still outranks the parse result.
    """
    if isinstance(resp, dict) and (resp.get("stop_reason") or "") == "max_tokens":
        return _KIND_TRUNCATED
    return _parse_verdict(_response_text(resp)).get(_UNEVALUATED_FIELD)


def _verdict_retry():
    """The shared unreadable-verdict retry chokepoint (#3688).

    `lambdas/common/retry_utils.invoke_until_readable_verdict` — the SAME loop
    `operational/reader_truth_qa.assess_prose` uses, not a second copy. Imported
    lazily for the same reason `_import_bedrock` is, and with no try/except: a
    missing chokepoint must be a loud ImportError, never a silent fallback to the
    no-retry path this issue exists to remove.
    """
    lam = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lambdas")
    if lam not in sys.path:
        sys.path.insert(0, lam)
    from common.retry_utils import invoke_until_readable_verdict

    return invoke_until_readable_verdict


def _parse_verdict(text):
    """Pull the JSON verdict out of Claude's reply, tolerating stray prose/fences.

    A reply with no JSON object, or one json.loads rejects, comes back as an
    explicit UNEVALUATED verdict (#3540) — never as a clean "renders_ok" pass.
    """
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return _unevaluated_verdict(_KIND_NO_VERDICT, text)
    try:
        v = json.loads(m.group(0))
    except json.JSONDecodeError:
        return _unevaluated_verdict(_KIND_UNPARSEABLE, text)
    # No isinstance(v, dict) guard on purpose: the regex only yields a span that
    # starts "{" and ends "}", so json.loads returns a dict or raises. A guard
    # that cannot fire is exactly the class this issue is about.
    # #1466: the template-gloss lens is advisory BY CONSTRUCTION — if the model
    # (mis)files it inside issues[], strip it before severity ever computes, so the
    # lens can never flip a page to FAIL (prompt rules alone can't guarantee
    # structure — memory: reference_prompt_structural_guarantees).
    _gloss_markers = ("template_gloss", "template-gloss", "ai-template", "slop")
    v["issues"] = [i for i in v.get("issues", []) if not any(m in str(i.get("type", "")).lower() for m in _gloss_markers)]
    if v.get("severity") not in ("ok", "low", "med", "high"):
        # derive from issue list if the model omitted/garbled the top-level field
        sevs = [i.get("severity") for i in v.get("issues", []) if i.get("severity") in ("low", "med", "high")]
        order = {"low": 1, "med": 2, "high": 3}
        v["severity"] = max(sevs, key=lambda s: order[s]) if sevs else "ok"
    else:
        # never let a stated severity exceed what the (gloss-stripped) issues support
        sevs = [i.get("severity") for i in v.get("issues", []) if i.get("severity") in ("low", "med", "high")]
        order = {"ok": 0, "low": 1, "med": 2, "high": 3}
        supported = max(sevs, key=lambda s: order[s]) if sevs else "ok"
        if order[v["severity"]] > order[supported]:
            v["severity"] = supported
    return v


def _assess_page(bedrock, name, path, shots):
    # Drop zero/near-empty captures (a zero-height element crop produces an
    # empty PNG that Bedrock rejects with a ValidationException — seen on the
    # labs chart crop 2026-06-12). If NOTHING usable remains, that used to
    # return a fabricated "ok" verdict — a page the oracle never saw counted
    # as fine. #2973: it is now a loud, named failure like any other
    # cannot-evaluate condition.
    shots = [s for s in shots if os.path.getsize(s["path"]) > 256]
    if not shots:
        raise RuntimeError("no usable screenshots — every capture for this page is empty/near-empty")
    content = []
    for s in shots:
        content.extend(_image_blocks(s["path"]))
    n_images = sum(1 for b in content if b.get("type") == "image")
    if n_images > _MAX_IMAGE_BLOCKS_PER_CALL:
        # Loud + named rather than "send the first N tiles": a partial view of the
        # page is exactly the silent-coverage defect #2973 closed.
        raise RuntimeError(
            f"{n_images} image blocks are needed to show this page legibly (#3067) — over the "
            f"{_MAX_IMAGE_BLOCKS_PER_CALL}-block per-call ceiling; this page cannot be assessed as captured"
        )
    prompt = _PROMPT.format(name=name, path=path)
    if path in _PAGE_RULES:  # #2383 — page-specific semantic rule (not .format-ed: rules may carry literal braces)
        prompt += "\n\n" + _PAGE_RULES[path]
    if n_images > len(shots):  # #3067 — at least one capture was tiled
        prompt += "\n\n" + _TILED_NOTE
    content.append({"type": "text", "text": prompt})
    body = {"messages": [{"role": "user", "content": content}], "max_tokens": _VERDICT_MAX_TOKENS}
    # #2888 — name this spend. Outside Lambda the cost chokepoint's LambdaFunction
    # dimension is the literal "unknown", and that bucket is the LARGEST row in the
    # per-feature ranking (17.9M input tok / $33.19 trailing 30d, measured
    # 2026-08-27). This gate and the reader-truth gate run in the same process, so
    # only the owning code can split them.
    # #3688: an unreadable verdict gets ONE re-ask at a doubled budget before the
    # page is called UNEVALUATED, and the re-ask prints. #3652 box 1 asked for
    # "retried (or its budget raised)"; PR #3656 shipped only the raise
    # (700 → 1200), and a raised budget is not a retry.
    with _attributed(bedrock, "visual-ai-qa"):
        resp, unread, _attempts = _verdict_retry()(
            bedrock.invoke,
            body,
            unreadable=_verdict_unreadable_kind,
            model_name=_VISION_MODEL,
            label=f"{name} ({path})",
        )
    text = _response_text(resp)
    # #3540: `stop_reason` outranks the parse result. A reply cut off at
    # max_tokens is a partial judgement even in the rare case its prefix closes
    # into valid JSON — the page was not fully assessed, so it is UNEVALUATED
    # rather than "whatever the prefix happened to say". #2893 already meters
    # this class at the bedrock chokepoint as a WARN; here it decides a gate.
    # That ruling is unchanged — it is now taken on the LAST attempt, not the first.
    if unread:
        return _unevaluated_verdict(unread, text)
    return _parse_verdict(text)


def assess_results(results):
    """Run Claude-vision QA over each page's captured screenshots; mutate `results` in place.

    Adds `ai_verdict` per page. High-severity → issue + status FAIL; med/low → warning.

    A page the oracle CANNOT evaluate is a FAILURE, not a warning (#2973): any
    per-page error (Bedrock ValidationException on the payload, no usable
    captures, …) marks the result `ai_unevaluated`, appends a gating issue, and
    flips it to FAIL. Until 2026-08-22 that path was `⚠ AI-QA error` + continue,
    so run 32580634729 reported "91 passed, 2 failed" while Home and the
    Protocols hub — 2 of the 6 tier-1 doors — were never looked at. Same defect
    class as #2938 (`⚠ unavailable` + exit 0), one level down.

    Budget-aware (#1428): checks budget_guard.allow("visual_ai_qa") UPFRONT — the
    operator-truth band pauses at tier 3 only (ADR-125 as amended by #1927), same band
    as reader_truth_qa.
    A paused run emits the QAPausedByBudget CloudWatch metric (shared with #1440's
    reader-truth hook — one alarm catches either) and returns an explicit
    {"status": "skipped_by_budget", "tier": N} so the caller can render SKIPPED-BY-BUDGET
    rather than have the pause surface only as a per-page "AI-QA error" from the
    bedrock_client Tier-3 hard-stop backstop (silent-by-accident before this fix).
    A mid-run BudgetExceeded (tier flipped to 3 while the sweep was running) gets the
    SAME sanctioned-pause treatment — a deliberate budget pause must never red the
    deploy path as fabricated page failures.

    Returns a status dict `{"status": "ok"|"unavailable"|"skipped_by_budget", ...}` —
    mirroring assess_reader_truth's contract; the "ok" form carries the #2973
    accounting: {"status": "ok", "evaluated": E, "unevaluated": U, "no_shots": S}.
    `results` is still mutated in place.
    """
    bedrock = _import_bedrock()
    if not bedrock:
        for r in results:
            r.setdefault("warnings", []).append("AI-QA skipped — bedrock_client unavailable")
        return {"status": "unavailable", "detail": "bedrock_client unavailable"}

    try:
        from ai import budget_guard  # lambdas/ is on sys.path after _import_bedrock()

        if not budget_guard.allow(_BUDGET_FEATURE):
            tier = budget_guard.current_tier()
            try:
                from operational import reader_truth_qa

                reader_truth_qa.emit_budget_pause_metric("visual_ai_qa", tier)
            except Exception:
                pass  # metric emission is best-effort; the pause itself must still be honest
            print(f"  ⏸ SKIPPED-BY-BUDGET — AI-vision QA paused at budget tier {tier} (operator-truth band, ADR-125/#1927)")
            for r in results:
                r.setdefault("warnings", []).append(f"SKIPPED-BY-BUDGET: AI-vision QA — budget tier {tier} (ADR-125)")
            return {"status": "skipped_by_budget", "tier": tier}
    except ImportError:
        pass  # fail-open, same posture as the guard itself

    try:
        from ai.budget_guard import BudgetExceeded as _BudgetExceeded  # lambdas/ on sys.path
    except Exception:  # pragma: no cover — bedrock imported fine, so this should too

        class _BudgetExceeded(Exception):
            pass

    evaluated, unevaluated, no_shots = 0, [], 0
    for r in results:
        shots = [s for s in r.get("screenshots", []) if s.get("kind") in ("page", "chart")][:_MAX_IMAGES_PER_PAGE]
        if not shots:
            # No page/chart capture at all: only synthetic results or pages whose
            # navigation/screenshot already FAILED deterministically land here
            # (an --ai-qa run force-enables screenshots). Counted + printed so
            # partial coverage is visible, never silent.
            no_shots += 1
            continue
        try:
            verdict = _assess_page(bedrock, r["page"], r["path"], shots)
        except _BudgetExceeded:
            # Tier flipped to 3 MID-run — the same sanctioned pause the upfront
            # check reports, discovered late. Honest skip for this + remaining
            # pages, never fabricated page failures on the deploy path (#1440).
            try:
                tier = budget_guard.current_tier()
            except Exception:
                tier = 3
            print(f"  ⏸ SKIPPED-BY-BUDGET (mid-run) — AI-vision QA paused at budget tier {tier} after {evaluated} page(s)")
            for rr in results:
                if "ai_verdict" not in rr and not rr.get("ai_unevaluated"):
                    rr.setdefault("warnings", []).append(f"SKIPPED-BY-BUDGET: AI-vision QA — budget tier {tier} (ADR-125)")
            return {"status": "skipped_by_budget", "tier": tier, "evaluated": evaluated, "unevaluated": len(unevaluated)}
        except Exception as e:
            # #2973: a page the oracle could not look at has NO coverage — that
            # is a gating failure with a named reason, never a ⚠-and-continue.
            msg = str(e)[:200]
            r["ai_unevaluated"] = msg
            r.setdefault("issues", []).append(f"AI-vision UNEVALUATED (#2973): {msg}")
            r["status"] = "FAIL"
            unevaluated.append(r["page"])
            print(f"  ❌ {r['page']}: AI-vision could NOT evaluate this page — {msg}")
            continue

        # #3540: the judge answered with nothing readable. THE RULING FOR THIS
        # CALLER IS FAIL — this pass gates the deploy pipeline on a `high`
        # verdict, so "the judge did not answer" is a failure to evaluate, not a
        # pass; the page joins #2973's existing UNEVALUATED bucket (out of
        # `evaluated`, into the gating count, named in the summary line, red exit
        # code) rather than being counted as looked-at. Note this is NOT the
        # budget-pause path: a deliberate tier-3 pause is caught upfront and
        # mid-run above and returns "skipped_by_budget", which stays a sanctioned
        # skip and is never reddened by this branch.
        unread = verdict.get(_UNEVALUATED_FIELD)
        if unread:
            msg = f"the judge returned no readable verdict ({unread}) — this page was NOT assessed"
            r["ai_unevaluated"] = msg
            r["ai_verdict"] = verdict  # kept for triage: carries `raw`, the first 200 chars of the reply
            r.setdefault("issues", []).append(f"AI-vision UNEVALUATED (#3540): {msg}")
            r["status"] = "FAIL"
            unevaluated.append(r["page"])
            print(f"  ❌ {r['page']}: AI-vision returned NO readable verdict ({unread}) — UNEVALUATED, not a pass")
            continue

        evaluated += 1
        r["ai_verdict"] = verdict
        sev = verdict.get("severity", "ok")
        summary = (verdict.get("summary") or "").strip()
        print(f"  {_ICON.get(sev, '?')} AI · {r['page']}: {summary[:96]}")

        if sev == "high":
            r.setdefault("issues", []).append(f"AI-vision (high): {summary[:140]}")
            r["status"] = "FAIL"
        elif sev in ("med", "low"):
            r.setdefault("warnings", []).append(f"AI-vision ({sev}): {summary[:140]}")

        gloss = verdict.get("template_gloss") or {}
        if gloss.get("flagged"):
            note = (gloss.get("note") or "").strip()[:140]
            r.setdefault("warnings", []).append(f"AI-vision (advisory slop-lens, #1466 — never gating): {note}")
            print(f"  🎭 slop-lens · {r['page']}: {note[:96]}")

    # #2973: the evaluated-page count printed next to the verdicts — a check that
    # measures nothing returns clean, so say out loud how much WAS measured.
    targeted = evaluated + len(unevaluated)
    line = f"  AI-vision: evaluated {evaluated}/{targeted} captured page(s)"
    if unevaluated:
        line += f"; {len(unevaluated)} UNEVALUATED → FAIL: {', '.join(unevaluated[:6])}"
    if no_shots:
        line += f"; {no_shots} result(s) carried no page/chart capture (deterministic-only)"
    print(line)
    return {"status": "ok", "evaluated": evaluated, "unevaluated": len(unevaluated), "no_shots": no_shots}


def _truth_line(f):
    # #3003: the FULL note — this line is stored in report.json (issues/warnings),
    # the artifact a human adjudicates a finding from without re-running the sweep.
    # It used to cut at 140 chars, so the stored evidence for every finding ended
    # mid-word; truncation belongs at print time only (the console prints below
    # slice their own copies).
    return f"Reader-truth ({f['severity']}) [{f['category']}]: {f['note']}"


def _truth_finding_key(f):
    """A (page, category) identity for a reader-truth finding — same coarseness
    as `truth_baseline_audit`'s gate key and #2741's `finding_group` (deliberately
    NOT the note: the model rewords its rationale every run, #2613). Kept local
    rather than importing `operational.qa_check.finding_group` — this module is
    exercised with `operational` fully stubbed in tests (test_truth_baseline_audit's
    TestWire), and a bare-namespace stub has no `__path__` for a real submodule
    import to resolve against."""
    return (f.get("page"), f.get("category"))


def _confirm_new_truth_highs(would_gate, surfaces_by_path, invoke, today_iso, day_by_path=None):
    """#3102: confirm-before-gate for NEW reader-truth highs — the CI deploy-time
    gate's sibling to #2741's `qa_check_reader_truth._confirm_high_findings`
    (the nightly post-deploy check already learned this lesson: the same
    durable-design-copy finding appeared in 2 of 8 runs against byte-identical
    content, at two different severities, because a single non-deterministic
    Bedrock call decided a gating verdict). This surface had no such
    confirmation — three site-deploys rolled back in the 2026-08-23/24 session
    on single-run verdicts, two of which did not reproduce minutes later.

    `would_gate` are findings already filtered to `truth_baseline_audit.gate_finding
    == "new"` (NOT baselined debt, NOT a warning-tier finding) — only a would-gate
    NEW high is re-judged; baselined findings, warnings, and deterministic FAILs
    never reach this function.

    One immediate second judge pass PER DISTINCT PAGE (not per finding — a page
    with two new-high categories costs one extra call, not two) over the SAME
    already-captured prose (`surfaces_by_path`, written once by
    visual_qa.capture_page — never re-rendered; re-rendering would introduce a
    second variable into what is supposed to be a same-content re-judge).
    Historically 0-2 pages per sweep would-gate at all, so the bound is
    0-2 extra Haiku calls per sweep (ADR-105).

    Returns (confirmed, unconfirmed, note_or_None) — `confirmed` + `unconfirmed`
    partition `would_gate` exactly (every finding lands in exactly one).

    FAIL-CLOSED (#2973's rule, restated for this surface): if the re-judge pass
    cannot run for a page — BudgetExceeded, transport error, any exception —
    every would-gate finding on that page is returned as CONFIRMED, i.e. the
    original verdict stands. A missing second opinion can only fail to demote a
    finding, never fail to gate one.
    """
    from operational import reader_truth_qa

    by_page = {}
    for f in would_gate:
        by_page.setdefault(f["page"], []).append(f)

    confirmed, unconfirmed, errors = [], [], []
    for page, page_findings in sorted(by_page.items()):
        surface = surfaces_by_path.get(page)
        if surface is None:
            # A mangled/claimed page with no matching capture can't be re-judged
            # on "the same rendered content" — nothing to re-judge, fail closed.
            confirmed.extend(page_findings)
            continue
        try:
            again, _errs = reader_truth_qa.assess_prose([surface], invoke, today_iso=(day_by_path or {}).get(page) or today_iso)
        except Exception as e:  # noqa: BLE001 — includes BudgetExceeded; any exception fails closed
            confirmed.extend(page_findings)
            errors.append(f"{page}: {str(e)[:120]}")
            continue
        second_pass_highs = {_truth_finding_key(g) for g in again if (g or {}).get("severity") == "high"}
        for f in page_findings:
            (confirmed if _truth_finding_key(f) in second_pass_highs else unconfirmed).append(f)

    notes = []
    if errors:
        notes.append("re-judge unavailable for " + "; ".join(errors) + " — treating those highs as confirmed (fail-closed, #3102)")
    if unconfirmed:
        ids = ", ".join(sorted(f"{p} [{c}]" for p, c in {_truth_finding_key(f) for f in unconfirmed}))
        notes.append(
            f"{len(unconfirmed)} NEW high finding(s) did NOT reproduce on an immediate second judge pass over "
            f"the same content and were NOT gated (#3102 — mirrors #2741's measured 2/8 flake): {ids}"
        )
    return confirmed, unconfirmed, ("; ".join(notes) if notes else None)


def _judge_by_render_day(rubric, surfaces, invoke, today_iso, day_by_path):
    """First-pass judge, one `assess_prose` call per PT render day (#5358).

    #3030 pinned ONE clock at sweep start so a page captured before Pacific midnight is never
    judged against the next day. The mirror case stayed open: a sweep that STARTS before
    midnight renders its later pages after it, and those pages correctly show Day N+1 while the
    judge was told Day N (run 40170579285: /story/theme-river/ and /coaching/qa/ flagged
    "Day 50" against "Day 49"). Each prose capture now carries the PT day it was rendered on
    (visual_qa.capture_page stamps `today_pt`), so every page is judged against the day its own
    pixels were made. A capture with no stamp falls back to the sweep's clock — a sweep that
    never crosses midnight is exactly one group and one call sequence, as before.
    Returns (findings, errors, n_batches).
    """
    groups = {}
    for s in surfaces:
        groups.setdefault(day_by_path.get(s["path"]) or today_iso, []).append(s)
    size = max(1, getattr(rubric, "DEFAULT_BATCH_SIZE", 5))
    findings, errors, n_batches = [], [], 0
    for day in sorted(groups, key=lambda d: d or ""):
        if len(groups) > 1:
            print(f"  Reader-truth: {len(groups[day])} surface(s) rendered on PT day {day} — judged against that day (#5358)")
        f, e = rubric.assess_prose(groups[day], invoke, today_iso=day)
        findings.extend(f)
        errors.extend(e)
        n_batches += -(-len(groups[day]) // size)
    return findings, errors, n_batches


def assess_reader_truth(results, today_iso=None):
    """Phase-aware reader-truth QA (#1095) over the harness's prose captures; mutates `results`.

    `today_iso` (#3030): the PT calendar date the SWEEP started — one run, one
    clock. Without it the phase truth is computed at assess time, and a run whose
    capture starts just before midnight PT judges Day-N screenshots against a
    Day-N+1 phase (measured: run 32622594057 flagged 8+ pages whose chrome was
    correct when the pixels were made). Callers that capture and assess in one
    breath may omit it; visual_qa.run pins it at sweep start.

    Reads each page's rendered-innerText dump (kind == "prose", written by
    visual_qa.capture_page(capture_prose=True)), batches 4-6 surfaces per Bedrock
    call (so duplicated-narrative is checkable), and merges findings like the
    vision pass: high → issue + FAIL, med/low → warning. Fail-soft on every
    dependency (Bedrock, budget tier, missing prose) with an explicit skip.

    #3102: a would-gate NEW high (not baselined debt, #2956) does not gate on a
    single verdict — it must reproduce on one immediate re-judge of the SAME
    rendered content first (`_confirm_new_truth_highs`). A finding that does not
    reproduce is demoted to a visible NON-REPRODUCED warning, never dropped and
    never silently gated. Baselined findings, warnings, and deterministic FAILs
    are unaffected — this only touches the would-gate NEW-high path.

    Returns a status dict `{"status": ..., ...}` — NOT the mutated `results` (no
    caller used the old return value; `results` is still mutated in place exactly
    as before). #1440: `status` is one of "ok" | "unavailable" | "skipped_by_budget" |
    "no_surfaces" so the caller (visual_qa.run_sweep) can report a budget pause as an
    explicit SKIPPED-BY-BUDGET state — never as an indistinguishable pass.
    """
    bedrock = _import_bedrock()
    if not bedrock:
        for r in results:
            r.setdefault("warnings", []).append("Reader-truth QA skipped — bedrock_client unavailable")
        return {"status": "unavailable", "detail": "bedrock_client unavailable"}
    try:
        from operational import reader_truth_qa  # lambdas/ is on sys.path after _import_bedrock()
    except Exception as e:  # pragma: no cover
        print(f"  ⚠ Reader-truth QA unavailable — could not import reader_truth_qa: {e}")
        for r in results:
            r.setdefault("warnings", []).append(f"Reader-truth QA skipped — reader_truth_qa unavailable: {str(e)[:100]}")
        return {"status": "unavailable", "detail": f"reader_truth_qa unavailable: {str(e)[:100]}"}

    # Budget gate — operator-truth band, tier 3 only (ADR-125/#1927). Honest skip, never silent.
    # #1440: emit the QAPausedByBudget metric + tag every warning SKIPPED-BY-BUDGET
    # (not just "skipped") so a paused run can never be mistaken for a clean one.
    try:
        from ai import budget_guard

        if not budget_guard.allow(reader_truth_qa.BUDGET_FEATURE):
            tier = budget_guard.current_tier()
            reader_truth_qa.emit_budget_pause_metric("visual_ai_qa", tier)
            print(f"  ⏸ SKIPPED-BY-BUDGET — Reader-truth QA paused at budget tier {tier} (operator-truth band, ADR-125/#1927)")
            for r in results:
                r.setdefault("warnings", []).append(f"SKIPPED-BY-BUDGET: Reader-truth QA — budget tier {tier} (ADR-125)")
            return {"status": "skipped_by_budget", "tier": tier}
    except ImportError:
        pass  # fail-open, same posture as the guard itself

    surfaces, by_path, day_by_path = [], {}, {}
    for r in results:
        shot = next((s for s in r.get("screenshots", []) if s.get("kind") == "prose"), None)
        if not shot:
            continue
        try:
            with open(shot["path"]) as f:
                prose = f.read()
        except Exception:
            continue
        if not prose.strip():
            continue
        surfaces.append({"name": r["page"], "path": r["path"], "prose": prose})
        by_path[r["path"]] = r
        if shot.get("today_pt"):
            day_by_path[r["path"]] = shot["today_pt"]  # the PT day the pixels were made (#5358)
    if not surfaces:
        print("  ⚠ Reader-truth QA: no prose captures found — run visual_qa.py with --reader-truth")
        return {"status": "no_surfaces"}

    truth_invoke = _attributed_invoke(bedrock, "reader-truth-qa")
    findings, errors, n_batches = _judge_by_render_day(reader_truth_qa, surfaces, truth_invoke, today_iso, day_by_path)

    # ── #3540: batches the judge did not answer ──────────────────────────────
    # THE RULING FOR THIS CALLER IS FAIL. This pass gates the deploy pipeline
    # (a NEW high FAILs the page, the job's exit code reverts the site), so a
    # batch whose verdict was unreadable — no JSON, unparseable JSON, or a reply
    # cut off at max_tokens — is a failure to EVALUATE those surfaces, not
    # evidence they are clean. Before this, `assess_prose` returned nothing at
    # all for that batch and the surfaces in it printed like any other clean
    # page. The nightly qa-smoke sibling rules WARN instead (see
    # operational/qa_check_reader_truth: CONTENT_TRUTH, may not revert a deploy).
    #
    # A TRANSPORT error keeps its existing fail-soft ⚠ — it has always been in
    # `errors` and has always been printed, so it is already visible, and its
    # posture was adjudicated separately (#1440's Bedrock-outage rule). Widening
    # that to gating is its own decision, not a side effect of this fix. It IS
    # now counted in the coverage line below, which it was not before.
    # `reader_truth_qa` is read through getattr with THIS module's own constants as
    # the fallback: test_truth_baseline_audit's TestWire exercises assess_reader_truth
    # with `operational` stubbed as a bare namespace, and the fallback keeps the guard
    # LIVE under that stub instead of quietly inert (an absent attribute must not read
    # as "nothing was unevaluated").
    uneval_kinds = tuple(getattr(reader_truth_qa, "UNEVALUATED_KINDS", (_KIND_NO_VERDICT, _KIND_UNPARSEABLE, _KIND_TRUNCATED)))
    unread = []
    for err in errors:
        if getattr(err, "kind", "transport") in uneval_kinds:
            unread.append(err)
            print(f"  ❌ Reader-truth batch UNEVALUATED (#3540, gating): {err}")
        else:
            print(f"  ⚠ Reader-truth batch error (fail-soft): {err}")
    unread_pages = []
    for err in unread:
        for path in getattr(err, "paths", ()):
            r = by_path.get(path)
            if r is None:
                continue
            r["truth_unevaluated"] = str(err)
            r.setdefault("issues", []).append(
                f"Reader-truth UNEVALUATED (#3540): the judge returned no readable verdict "
                f"({getattr(err, 'kind', 'unknown')}) for this surface's batch"
            )
            r["status"] = "FAIL"
            unread_pages.append(r["page"])
    line = f"  Reader-truth: {n_batches - len(errors)}/{n_batches} batch(es) judged over {len(surfaces)} surface(s)"
    if unread:
        line += f"; {len(unread)} UNEVALUATED → FAIL ({', '.join(unread_pages[:6]) or 'no matching page rows'})"
    if len(errors) - len(unread):
        line += f"; {len(errors) - len(unread)} transport error(s) (fail-soft)"
    print(line)

    # The debt ledger (#2956): a high finding on a baselined (page, category)
    # is standing, triaged debt — surfaced every run with its issue ref, never
    # gating. Only NEW high findings FAIL. See qa/truth_baseline_audit.py
    # for why (the #2941 aftermath: 16 pre-existing content findings blocked
    # every site deploy regardless of its diff).
    truth_baseline = truth_baseline_audit.load_baseline()

    # Resolve (finding, result-row, gate-verdict) once per finding — the path
    # correction below (claimed-page mangling) must happen before either the
    # gate check or the #3102 confirm pass sees the finding.
    resolved = []
    would_gate = []
    for f in findings:
        r = by_path.get(f["page"])
        if r is None:
            # model mangled the path — keep the finding visible on the first surface
            r = by_path[surfaces[0]["path"]]
            f = dict(f, note=f"(claimed page {f['page']!r}) {f['note']}")  # full note — #3003
        verdict = truth_baseline_audit.gate_finding(f, truth_baseline)
        resolved.append((f, r, verdict))
        if verdict == "new":
            would_gate.append(f)

    # #3102: confirm-before-gate — a would-gate NEW high only gates once it
    # reproduces on an immediate second judge pass over the SAME rendered
    # content. Baselined findings, warnings, and deterministic FAILs never
    # enter this path; only NEW highs (verdict == "new") do, and only the
    # pages that actually carry one pay for a re-judge call.
    reproduced_ids = set()
    if would_gate:
        surfaces_by_path = {s["path"]: s for s in surfaces}
        confirmed, _unconfirmed, conf_note = _confirm_new_truth_highs(would_gate, surfaces_by_path, truth_invoke, today_iso, day_by_path)
        reproduced_ids = {_truth_finding_key(f) for f in confirmed}
        if conf_note:
            print(f"  ⟳ reader-truth confirm (#3102): {conf_note}")

    for f, r, verdict in resolved:
        r.setdefault("truth_findings", []).append(f)
        line = _truth_line(f)
        if verdict == "new":
            if _truth_finding_key(f) in reproduced_ids:
                print(f"  {_ICON.get(f['severity'], '?')} truth · {f['page']}: [{f['category']}] {f['note'][:96]}")
                r.setdefault("issues", []).append(line)
                r["status"] = "FAIL"
            else:
                # Did not reproduce on the immediate second judge pass — demoted
                # to a warning, visibly named as non-reproduced (never silent).
                print(f"  {_ICON.get(f['severity'], '?')} truth · {f['page']}: NON-REPRODUCED (#3102) [{f['category']}] {f['note'][:80]}")
                r.setdefault("warnings", []).append(f"NON-REPRODUCED on immediate second judge pass (#3102, not gated): {line}")
        elif verdict == "baselined":
            issue_ref = truth_baseline_audit.baselined_issue(f, truth_baseline)
            print(f"  🟡 truth · {f['page']}: BASELINED debt ({issue_ref}) [{f['category']}] {f['note'][:80]}")
            r.setdefault("warnings", []).append(f"BASELINED truth debt ({issue_ref}): {line}")
        else:
            print(f"  {_ICON.get(f['severity'], '?')} truth · {f['page']}: [{f['category']}] {f['note'][:96]}")
            r.setdefault("warnings", []).append(line)

    # Shrink report (#1990's lesson): baselined entries not observed this run,
    # scoped to the pages this sweep drove so a --page run never claims fixes.
    swept = {s["path"] for s in surfaces}
    shrink = {p: cats for p, cats in truth_baseline_audit.shrink_candidates(findings, truth_baseline).items() if p in swept}
    if shrink:
        n = sum(len(c) for c in shrink.values())
        print(
            f"  📉 truth ledger: {n} shrink candidate(s) — baselined but not observed: "
            + "; ".join(f"{p} ({', '.join(c)})" for p, c in sorted(shrink.items()))
        )

    if not findings and not unread:
        # #3540: "clean" is a claim about surfaces that were JUDGED. With an
        # unevaluated batch in the run it is not available at any count of
        # findings — the coverage line above is the honest statement instead.
        phase = reader_truth_qa.phase_context(today_iso)
        day = f"{phase['days_until_start']}d pre-start" if phase["pre_start"] else f"Day {phase['day_n']}"
        print(f"  ✅ Reader-truth: {len(surfaces)} surfaces clean at {day}")
    return {"status": "ok", "findings": len(findings), "unevaluated": len(unread), "batches": n_batches}


if __name__ == "__main__":
    # Standalone: re-assess an existing qa-screenshots/report.json (paths must still exist).
    report = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "qa-screenshots", "report.json")
    with open(report) as f:
        data = json.load(f)
    print(f"AI-vision QA over {report}\n{'=' * 56}")
    assess_results(data["results"])
    data["failed"] = sum(1 for r in data["results"] if r["status"] == "FAIL")
    data["passed"] = sum(1 for r in data["results"] if r["status"] == "PASS")
    data["unevaluated"] = sum(1 for r in data["results"] if r.get("ai_unevaluated"))
    with open(report, "w") as f:
        json.dump(data, f, indent=2)
    # #2973: unevaluated pages are inside `failed` (they gate) — named separately
    # so the tally never reads as "everything was looked at" when it wasn't.
    print(f"\n{data['passed']} passed, {data['failed']} failed ({data['unevaluated']} of those UNEVALUATED) after AI-vision pass.")
    sys.exit(0 if data["failed"] == 0 else 1)
