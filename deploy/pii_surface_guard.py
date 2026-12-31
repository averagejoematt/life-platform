#!/usr/bin/env python3
"""ER-06 — PII-to-public-surface guard.

Editorial guardrails (no employer/role/industry; partner unnamed; only the two
allowed vice categories named publicly) and docs/DATA_GOVERNANCE.md exist as
*policy*. Nothing structurally stops a prompt/template change from surfacing a
guarded string — `generated/` is Lambda-written daily. This is the missing gate:
scan the about-to-be-published static site BEFORE `sync_site_to_s3.sh` ships it,
fail-closed on a hit.

Four arms:
  1. Blocked-vice leakage — no blocked-category keyword appears in published
     text. The vocabulary is channel-derived (#2370: env CONTENT_FILTER_JSON /
     gitignored config/content_filter.local.json / the private S3 copy — NEVER a
     tracked file); absent → skipped with a notice offline, REQUIRED on the
     deploy path (--require-vice).
  0. Repo-hygiene (--tracked, #2370) — the same vocabulary scanned over every
     git-tracked *.json: a tracked config/seed file carrying a category keyword
     is itself the leak. Output never echoes the keyword.
  2. Structural PII (always-on) — US SSN, 16-digit card-like numbers, and
     non-allowlisted email addresses (the PII classes in DATA_GOVERNANCE.md).
  3. Literal denylist (best-effort) — partner name / employer / role / industry
     tokens loaded from a NON-committed source: env `PII_DENYLIST_JSON` (a JSON
     array, e.g. a CI secret) or the gitignored `config/pii_denylist.local.json`.
     Skipped with a notice when absent — the repo is PUBLIC, so these literals
     never live in git; the always-on arms still gate in public CI.

Usage:  python3 deploy/pii_surface_guard.py [site_dir] [--require-vice]   # exit 1 on any violation
        python3 deploy/pii_surface_guard.py --tracked [--require-vice]     # repo-hygiene arm (#2370)
        python3 deploy/pii_surface_guard.py --snapshots            # offline endpoint arm (#1945)
        python3 deploy/pii_surface_guard.py --endpoints [base_url] # live endpoint arm (#1945)

Endpoint arm (#1945 — the structural sibling of the #1943 genome finding): the
static-site walk above never touched the ~130 live `/api/*` JSON payloads, so the
entire dynamic public surface was ungated. The endpoint arm closes that:

  - The route set is DERIVED, never hand-enumerated: deploy/endpoint_registry.py's
    AST walk of lambdas/web/site_api_lambda.py (the same single source of truth the
    doc-sync count and the #1436 schema-completeness gate consume), filtered through
    deploy/capture_api_schemas.build_plan()'s write-path/param exemptions.
  - Offline half (CI-gating, no network): every committed shape snapshot in
    tests/api_schemas/ has its key paths scanned for genetic tells (rsid/genotype/
    allele/... — the #1943 class) and chronological-age/birth-year tells (PhenoAge
    Option A: bio-age is public, chronological age NEVER). Coverage is asserted
    fail-closed: a route with neither a snapshot nor a reasoned exemption is a
    violation, not a silent skip — an endpoint never scanned is neither a pass nor
    a finding (#1935 honesty class).
  - Live half (QA/manual, GET-only): fetches every derivable GET payload and runs
    the full scan_text arms PLUS the value/key tell arms over the real values.
    A fetch that fails is reported as `endpoint-not-scanned` — fail-closed.
    #5947: it also reads every payload against the owner-only clinical vocabulary
    (channel key `blocked_clinical_keywords`), REQUIRED — a channel that carries no
    such list raises, so the scheduled sweep is red until the screen is armed.

The genetic/age tell arms are deliberately NOT wired into scan_site(): public
build-beat prose legitimately narrates the #1943 fix with the word "genotype" —
on a static page that word is copy about the class; inside an /api/* payload it
is a leak tell.

Pure stdlib at import, no AWS SDK required — importable by
tests/test_public_surface_pii_guard.py (offline; the channel's S3 fallback is lazy).
"""

import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# Text artifacts that actually ship to the public surface.
_SCAN_EXT = (".html", ".json", ".txt", ".xml", ".webmanifest", ".svg")
# No skip dirs (#1905): /legacy used to be excluded as "the private rollback
# copy", but it is publicly reachable (HTTP 200 — unlinked + noindex are not
# access controls), so the exclusion silently created a 170-file zone of the
# public surface no privacy gate inspected. The whole published tree is in
# scope; the decision of record is in tests/test_legacy_real_person_attributions_1905.py.
_SKIP_DIRS: tuple = ()

# Emails allowed to appear publicly: the RFC 9116 security.txt contact and obvious form placeholders. The site's
# own contact address is NOT here: pages assemble it on click, so a plain copy is a finding like any other
# (scripts/check_contact_addresses.py holds the same rule for the tracked tree and the v9 build).
_ALLOWED_EMAILS = {
    "@".join(["security", "mattsusername.com"]),
    # placeholders that are not real addresses
    "your@email.com",
    "you@example.com",
    "name@example.com",
    "email@example.com",
}
_ALLOWED_EMAIL_DOMAINS = ("example.com",)

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# The dot-lookarounds keep float precision out of the card arm: a JSON payload's
# `1.5714285714285714` carries 16 consecutive mantissa digits, which is a number's
# tail, not a card (#1945 — found live on /api/character_receipt).
_CARD_RE = re.compile(r"(?<![\d.])\d{16}(?![\d.])")
# Same class of structural false positive, second instance (#1983): a DOI suffix is an
# opaque publisher-assigned string that can be exactly 16 digits — Sage's
# `doi.org/10.1177/0265407512453827` is one, and it is a citation, not a card. Masking
# only text that is *syntactically a DOI* (the `10.NNNN/` registrant prefix is
# mandatory) keeps the arm's teeth: a bare 16-digit run anywhere else still fires.
_DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|\bdoi:\s*)10\.\d{4,9}/\S+", re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def _blocked_vice_keywords(require: bool = False) -> list:
    """The canonical public-content denylist, loaded ONLY through the ER-06
    non-committed channel (lambdas/privacy/content_filter_channel.py: env
    CONTENT_FILTER_JSON → config/content_filter.local.json → the private S3
    copy) — never hardcoded and never committed, because the category names
    themselves are the guarded data (#2370).

    require=False returns [] when no channel source is available, and callers
    MUST then mark the vice arm 'skipped' VISIBLY (never a silent pass — #2203
    class). require=True is the deploy-path fail-closed form: raise rather than
    ship with the vice arm disabled (sync_site_to_s3.sh passes --require-vice)."""
    lambdas_dir = os.path.join(_ROOT, "lambdas")
    if lambdas_dir not in sys.path:
        sys.path.insert(0, lambdas_dir)
    from privacy import content_filter_channel  # noqa: PLC0415 — deliberate lazy import

    return content_filter_channel.blocked_keywords(require=require)


def _clinical_pattern(require: bool = False):
    """The owner-only clinical vocabulary as ONE compiled pattern (#5947), from the same
    non-committed channel — `privacy.clinical_screen`, the matcher the serving path itself
    uses, so the sweep and the wire guard cannot disagree about what a term matches.
    Returns None when the channel carries no clinical list; require=True raises
    ContentFilterUnavailable instead (the live arm: an unarmed screen is a red, not a pass)."""
    lambdas_dir = os.path.join(_ROOT, "lambdas")
    if lambdas_dir not in sys.path:
        sys.path.insert(0, lambdas_dir)
    from privacy import clinical_screen  # noqa: PLC0415 — deliberate lazy import

    return clinical_screen.pattern(require=require)


def _literal_denylist() -> list:
    """Personal guarded literals (partner name, employer, role, industry) from a
    NON-committed source. Returns [] (and the arm self-skips) when absent."""
    raw = os.environ.get("PII_DENYLIST_JSON")
    if raw:
        try:
            data = json.loads(raw)
            return [str(t).lower() for t in (data if isinstance(data, list) else data.get("terms", []))]
        except Exception:
            return []
    local = os.path.join(_ROOT, "config", "pii_denylist.local.json")
    if os.path.exists(local):
        try:
            with open(local) as f:
                return [str(t).lower() for t in json.load(f).get("terms", [])]
        except Exception:
            return []
    return []


def _iter_files(site_dir: str):
    for root, dirs, files in os.walk(site_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            if name.endswith(_SCAN_EXT) and name != "sw.js":
                yield os.path.join(root, name)


def _word_hits(text_low: str, terms: list) -> set:
    hits = set()
    for t in terms:
        if not t:
            continue
        if re.search(r"\b" + re.escape(t) + r"\b", text_low):
            hits.add(t)
    return hits


def scan_text(text: str, vice=None, literals=None, clinical=None) -> list:
    """Return a list of (arm, detail) violations for one document's text.

    `clinical` is the compiled clinical pattern (`_clinical_pattern`); None leaves the
    arm off, which is every caller but the endpoint arm (#5947)."""
    low = text.lower()
    out = []
    for kw in _word_hits(low, vice if vice is not None else _blocked_vice_keywords()):
        out.append(("blocked-vice", kw))
    if clinical is not None and clinical.search(text):
        out.append(("clinical-record", "clinical-record term (masked — #5947: never echoed)"))
    if _SSN_RE.search(text):
        out.append(("pii-ssn", "SSN-shaped number"))
    if _CARD_RE.search(_DOI_RE.sub(" ", text)):
        out.append(("pii-card", "16-digit number"))
    for m in _EMAIL_RE.findall(text):
        e = m.lower()
        if e in _ALLOWED_EMAILS or any(e.endswith("@" + d) for d in _ALLOWED_EMAIL_DOMAINS):
            continue
        out.append(("pii-email", m))
    for lit in _word_hits(low, literals if literals is not None else _literal_denylist()):
        out.append(("literal-denylist", "guarded literal"))  # never echo the literal itself
    return out


def scan_site(site_dir: str, require_vice: bool = False) -> dict:
    """Scan the published site. Returns {violations: [(file, arm, detail)],
    vice_arm: 'on'|'skipped', literal_arm: 'on'|'skipped', files: N}.

    require_vice=True (the deploy path) refuses to run without the vice
    vocabulary; the default reports the arm 'skipped' so offline callers
    surface the gap loudly instead of red-walling public CI (#2370)."""
    vice = _blocked_vice_keywords(require=require_vice)
    literals = _literal_denylist()
    violations, n = [], 0
    for path in _iter_files(site_dir):
        n += 1
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except Exception:
            continue
        rel = os.path.relpath(path, site_dir)
        for arm, detail in scan_text(text, vice=vice, literals=literals):
            violations.append((rel, arm, detail))
    return {
        "violations": violations,
        "vice_arm": "on" if vice else "skipped",
        "literal_arm": "on" if literals else "skipped",
        "files": n,
    }


# ═══ Repo-hygiene arm (#2370) ══════════════════════════════════════════════════
#
# The tracked tree itself is a public surface: this repo is PUBLIC, so a tracked
# config/seed JSON that carries a blocked-category keyword *is* the leak (the
# denylist inversion #2370 scrubbed). This arm scans every git-TRACKED *.json in
# the repo — config/seed files, review artifacts, schema snapshots — for
# whole-word category-keyword hits. The vocabulary is channel-derived (never
# committed); when no channel source is available the arm reports itself
# 'skipped' so the caller surfaces the gap loudly (CI arms it via the
# CONTENT_FILTER_JSON secret; the deploy path requires it).
# site/legacy/** is excluded (private rollback copy, runtime-screened, no UI links).

_TRACKED_SKIP_PREFIXES = ("site/legacy/",)

# Zero-width / invisible characters that can smuggle a blocked term past a
# literal scan (same set the runtime scrub strips — site_api_common).
_ZERO_WIDTH_CHARS = dict.fromkeys((0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF), None)


def _tracked_json_files() -> list:
    """Every git-tracked *.json path (relative), minus _TRACKED_SKIP_PREFIXES."""
    import subprocess  # noqa: PLC0415 — only the repo-hygiene arm shells out

    out = subprocess.run(  # nosec B603/B607 — fixed argv, no shell
        ["git", "ls-files", "*.json"],
        capture_output=True,
        cwd=_ROOT,
        check=True,
    )
    files = out.stdout.decode("utf-8").split()
    return [f for f in files if not f.startswith(_TRACKED_SKIP_PREFIXES)]


def scan_tracked_json(files=None, vocab=None, require_vice: bool = False) -> dict:
    """Repo-hygiene arm: whole-word category-keyword scan over tracked JSON.

    `files` (paths relative to repo root) and `vocab` are injectable so tests can
    mutation-prove the arm fires; both default to the real tree + the channel.
    Violations NEVER echo the keyword (public CI logs) — only file + hit count.
    Returns {violations: [(file, arm, detail)], vice_arm: 'on'|'skipped', files: N}.
    """
    vocab = vocab if vocab is not None else _blocked_vice_keywords(require=require_vice)
    if not vocab:
        return {"violations": [], "vice_arm": "skipped", "files": 0}
    file_list = files if files is not None else _tracked_json_files()
    low_vocab = [v.lower() for v in vocab]
    # Long terms also get an obfuscation-resistant pass on a normalized
    # (zero-width-stripped, non-alphanumeric-stripped) copy — the same fail-safe
    # layer the runtime scrub applies; short terms are too substring-prone.
    long_vocab = [re.sub(r"[^a-z0-9]", "", v) for v in low_vocab]
    long_vocab = [v for v in long_vocab if len(v) >= 7]
    violations, n = [], 0
    for rel in file_list:
        path = rel if os.path.isabs(rel) else os.path.join(_ROOT, rel)
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except OSError:
            continue
        n += 1
        low = text.translate(_ZERO_WIDTH_CHARS).lower()
        hits = set(_word_hits(low, low_vocab))
        norm = re.sub(r"[^a-z0-9]", "", low)
        hits |= {v for v in long_vocab if v in norm}
        if hits:
            violations.append((rel, "tracked-blocked-vice", f"{len(hits)} blocked-category keyword(s) in a tracked file (masked — #2370)"))
    return {"violations": violations, "vice_arm": "on", "files": n}


# ═══ Endpoint arm (#1945) ══════════════════════════════════════════════════════
#
# Value-level tells, scanned over the serialized payload body (endpoint arm ONLY —
# see module docstring for why these never run on the static site walk).
# Genetic vocabulary kept deliberately in sync with the platform's one definition
# (lambdas/web/site_api_vitals._GENETIC_TEXT_RE and
# tests/test_public_genetic_privacy_absolute._GENETIC_KEY_RE) — asserted by
# tests/test_public_surface_pii_guard.py, not trusted to stay aligned by hand.
_GENETIC_VALUE_RE = re.compile(r"\brs\d{3,}\b|\bgenotype\b|\ballele\b|\bheterozygous\b|\bhomozygous\b", re.IGNORECASE)
_BIRTH_VALUE_RE = re.compile(
    r"\bborn\s+(?:on|in)\s+(?:19|20)\d\d\b|\bdate\s+of\s+birth\b|\bbirth\s?date\b|\bbirth\s?year\b",
    re.IGNORECASE,
)

# Key-level tells (underscore-aware boundaries: `\b` treats `_` as a word char, so
# `\bgene\b` would miss `gene_name` — these patterns don't).
_GENETIC_KEY_RE = re.compile(r"genotype|allele|zygosity|snp_id|rsid|(?:^|_)rs\d+(?:_|$)|(?:^|_)genes?(?:_|$)", re.IGNORECASE)
# Aggregate COUNTS of genetic material identify the analysis, not the person — the
# sanctioned public shape (#1943 / PRE-13). Allowlist of shapes, not of routes.
_GENETIC_AGGREGATE_KEYS = {"total_snps", "snp_count", "n_snps"}
_CHRON_AGE_KEY_RE = re.compile(
    r"(?:^|_)(?:birth_?year|birth_?date|birthday|date_of_birth|year_of_birth|dob|chronological_age)(?:_|$)",
    re.IGNORECASE,
)

# #4980: the watch's private readings. Owner ruling 2026-10-17 (c): heart-rhythm data is
# owner-only; SpO2, wrist temperature, breathing disturbances and the watch's own sleep are
# owner-only in lambdas/privacy/field_tiers.py, and its resting HR / HRV are internal. A payload
# KEY naming one of them is the leak tell, whatever its value — the 2026-10-25 finding was
# /api/device_agreement serving the watch's resting HR per night as `apple_rhr_bpm`, an alias
# no DynamoDB-name check could see. Underscore-aware like the genetic arm; `rhythm` alone is
# not a tell (`meal_rhythm`, `sentence_rhythm` are copy), only the rhythm channel's prefix is.
_WATCH_PRIVATE_KEY_RE = re.compile(
    r"^rhythm_|heart_rhythm|(?:^|_)ecg(?:_|$)|afib|spo2|blood_oxygen|wrist_temp|breathing_disturb|apple_rhr|apple_hrv|hrv_sdnn|(?:^|_)sleep_\w*_apple$",
    re.IGNORECASE,
)


def _restricted_field_names() -> frozenset:
    """Every field name `lambdas/privacy/field_tiers.py` declares NOT publishable (owner-only or
    internal), read from the registry — never restated here. Lazy, stdlib-only import."""
    lam = os.path.join(_ROOT, "lambdas")
    if lam not in sys.path:
        sys.path.insert(0, lam)
    from privacy.field_tiers import FIELD_TIERS, is_publishable  # noqa: E402 — lazy by design

    return frozenset(f for fields in FIELD_TIERS.values() for f, t in fields.items() if not is_publishable(t))


_SNAPSHOT_DIR = os.path.join(_ROOT, "tests", "api_schemas")


def _import_endpoint_tools():
    """Lazy import of the shared route-enumeration machinery. Lazy so the static
    site path (sync_site_to_s3.sh) keeps zero dependencies beyond this file."""
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import capture_api_schemas as cas  # noqa: PLC0415 — deliberate lazy import
    import endpoint_registry as er  # noqa: PLC0415

    return er, cas


def iter_payload_keys(node, path="$"):
    """Yield (json_path, key) for every dict key in a parsed JSON payload."""
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{path}.{k}"
            yield p, str(k)
            yield from iter_payload_keys(v, p)
    elif isinstance(node, list):
        for v in node:
            yield from iter_payload_keys(v, path + "[]")


def iter_payload_leaves(node, path="$"):
    """Yield (json_path, text) for every scalar leaf in a parsed JSON payload —
    `text` is the same characters a whole-document `json.dumps` would have
    produced for that leaf (numbers included), so a leaf-level regex match is
    identical to the pre-#4164 whole-text scan for anything NOT in
    `_ENVELOPE_ID_PATHS`."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from iter_payload_leaves(v, f"{path}.{k}")
    elif isinstance(node, list):
        for v in node:
            yield from iter_payload_leaves(v, path + "[]")
    elif isinstance(node, bool) or node is None:
        return
    elif isinstance(node, str):
        yield path, node
    elif isinstance(node, (int, float)):
        yield path, json.dumps(node)


# #4164: the site-api response envelope stamps ONE opaque per-request id —
# `_uuid.uuid4().hex[:16]` (lambdas/web/site_api_lambda.py `lambda_handler`) —
# landing at `_meta.request_id` on every `_ok`/`_envelope` response and at the
# top-level `request_id` on every `_error` response (lambdas/web/site_api_common.py).
# 16 random hex characters land as all-decimal ~(10/16)**16 ≈ 0.09% of the time,
# which is exactly the scheduled-sweep-red / clean-local-rerun split #4164 reported.
#
# A census of every captured shape in tests/api_schemas/*.json (2026-09-25) turned up
# no OTHER field that is both full-width random hex/digits AND reachable at a fixed
# path: `run_id` (lambdas/common/compute_metadata.py) is a dashed uuid4 str — its
# longest single digit run is 12 chars (the final group), structurally short of 16;
# `record_id` is a DynamoDB sort key (`DATE#...`); `entry_uid`/`uid` is a 12-hex-char
# derived suffix (lambdas/coach/coach_diary_reaction.py); `coach_id`/`hypothesis_id`/
# `challenge_id`/etc. are short slugs. `request_id` is the only entry.
#
# This is a JSON-PATH allowlist, not a regex change: `_CARD_RE` itself is untouched,
# and a bare 16-digit run at any OTHER path — including inside a content field that
# merely happens to sit next to `_meta` — still fires
# (test_card_arm_ignores_meta_request_id_but_not_a_sibling_card, tests/test_public_
# surface_pii_guard.py). The skip lives in `_scan_fragment`, the one per-leaf/per-key
# scan every endpoint-arm violation now flows through.
_ENVELOPE_ID_PATHS = frozenset({"$.request_id", "$._meta.request_id"})
# #6272 (2026-11-29): /api/snapshot embeds whole sub-responses (journey, character, ...), each with ITS OWN
# `_meta.request_id` envelope — `$.journey._meta.request_id` — which reached the same ~0.09%-per-id card false
# positive on a live sweep (two in one payload). The envelope id is matched at any object depth, but ONLY as
# `<object>._meta.request_id`: a `request_id` outside a `_meta` object, or any other key under `_meta`, still fires.
_NESTED_ENVELOPE_ID = re.compile(r"\$(?:\.[A-Za-z0-9_]+)+\._meta\.request_id")


def _is_envelope_id(path: str) -> bool:
    return path in _ENVELOPE_ID_PATHS or bool(_NESTED_ENVELOPE_ID.fullmatch(path))


def iter_shape_keys(node, path="$"):
    """Yield (json_path, key) for every payload key in a captured json_shape tree
    (tests/api_schemas/*.json — shape metadata words like 'type'/'keys'/'items'/
    'length_sample'/'optional' are structure, not payload keys — 'optional' is
    the #3354 array-union per-key optionality marker, a list of key NAMES, not
    a shape node)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("keys", "items", "type", "length_sample", "optional"):
                yield from iter_shape_keys(v, path)
            else:
                p = f"{path}.{k}"
                yield p, str(k)
                yield from iter_shape_keys(v, p)
    elif isinstance(node, list):
        for v in node:
            yield from iter_shape_keys(v, path)


def _scan_keys(key_iter) -> list:
    """The genetic-tell, chronological-age and (#4980) restricted-field key arms over any
    (json_path, key) stream."""
    out = []
    restricted = _restricted_field_names()
    for jp, key in key_iter:
        if key in restricted or _WATCH_PRIVATE_KEY_RE.search(key):
            out.append(("pii-restricted-field-key", f"{jp} ({key})"))
        if _GENETIC_KEY_RE.search(key) and key.lower() not in _GENETIC_AGGREGATE_KEYS:
            out.append(("pii-genetic-key", f"{jp} ({key})"))
        if _CHRON_AGE_KEY_RE.search(key):
            out.append(("pii-age-key", f"{jp} ({key})"))
    return out


# Owner ruling 2026-11-14: a figure of HIS phenotypic age is his chronological age to about a year — the Levine formula
# is public and linear in age, and its nine inputs are public lab values (qa/age_inversion_lib.py is the attack).
# So a NUMBER under one of these keys, anywhere in a public payload, is an age disclosure. The key holding null (the
# endpoint's own "withheld" shape) or an object (the snapshot's markers-only reference) is the sanctioned form.
_DERIVED_AGE_KEYS = {"phenoage", "phenotypic_age", "pheno_age", "phenoage_years"}


def _derived_age_hits(node, path: str = "$") -> list:
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            here = f"{path}.{k}"
            if str(k).lower() in _DERIVED_AGE_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(("pii-age-derived", f"{here} (a figure of his phenotypic age: invertible to the chronological age)"))
            out.extend(_derived_age_hits(v, here))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.extend(_derived_age_hits(v, f"{path}[{i}]"))
    return out


def _derived_age_shape_hits(node, path: str = "$") -> list:
    """The same rule over a committed shape snapshot (tests/api_schemas/*.json): a derived-age key whose captured
    type is a number. The offline, CI-gating half — a recapture of an endpoint that serves the figure again reds here."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("keys", "items"):
                out.extend(_derived_age_shape_hits(v, path))
            elif k not in ("type", "length_sample", "optional"):
                here = f"{path}.{k}"
                types = v.get("type") if isinstance(v, dict) else None
                types = types if isinstance(types, list) else [types]
                if str(k).lower() in _DERIVED_AGE_KEYS and any(t in ("integer", "number") for t in types):
                    out.append(("pii-age-derived", f"{here} (a figure of his phenotypic age: invertible to the chronological age)"))
                out.extend(_derived_age_shape_hits(v, here))
    elif isinstance(node, list):
        for v in node:
            out.extend(_derived_age_shape_hits(v, path))
    return out


def _masked(arm: str, detail: str) -> str:
    """The endpoint arm's violation details never carry the matched value (#4164 box 3):
    the scheduled sweep's log is a PUBLIC GitHub Actions run, so an echoed
    blocked-category keyword or a leaked address in the red line would be a second
    leak. scan_text's remaining details are already value-free."""
    if arm == "blocked-vice":
        return "blocked-category keyword (masked — #2370)"
    if arm == "pii-email":
        return "non-allowlisted email address"
    return detail


def _scan_fragment(path: str, text: str, vice, literals, clinical=None) -> list:
    """Every value arm over ONE payload fragment — a scalar leaf or a key name —
    each violation carrying the fragment's JSON path and a masked detail. The
    pii-card arm alone skips the response envelope's own opaque per-request id
    (`_ENVELOPE_ID_PATHS`, #4164); `_CARD_RE` itself is untouched."""
    out = []
    for arm, detail in scan_text(text, vice=vice, literals=literals, clinical=clinical):
        if arm == "pii-card" and _is_envelope_id(path):
            continue
        out.append((arm, f"{path} ({_masked(arm, detail)})"))
    if _GENETIC_VALUE_RE.search(text):
        out.append(("pii-genetic", f"{path} (genetic identifier tell)"))
    if _BIRTH_VALUE_RE.search(text):
        out.append(("pii-age", f"{path} (birth-date/chronological-age tell)"))
    return out


def scan_endpoint_payload(text: str, vice=None, literals=None, clinical=None) -> list:
    """All arms over one /api/* payload body: the scan_text value arms PLUS the
    endpoint-only value tells, PLUS the key tells when the body parses as JSON.

    #4164: when the body parses, every arm runs JSON-PATH scoped — each scalar leaf
    and each key name scanned as its own fragment (`_scan_fragment`), so every
    violation names the path of the match and never the matched value, and the
    pii-card arm skips the envelope's own `request_id` by path rather than by
    relaxing `_CARD_RE`. Leaves + keys cover every character a whole-document
    `json.dumps` would have carried except the structural punctuation none of the
    patterns can match across, so nothing the pre-#4164 whole-text scan caught goes
    uncaught — it just arrives with a path. A body that fails to parse as JSON has no
    path to scope by, so every arm falls back to the whole-text scan annotated
    `(path=non-json)`, masked the same way — the arm cannot be scoped and must still
    fire."""
    vice = vice if vice is not None else _blocked_vice_keywords()
    literals = literals if literals is not None else _literal_denylist()
    try:
        data = json.loads(text)
    except Exception:
        data = None
    if data is None:
        out = [
            (arm, f"{_masked(arm, detail)} (path=non-json)")
            for arm, detail in scan_text(text, vice=vice, literals=literals, clinical=clinical)
        ]
        if _GENETIC_VALUE_RE.search(text):
            out.append(("pii-genetic", "genetic identifier tell (path=non-json)"))
        if _BIRTH_VALUE_RE.search(text):
            out.append(("pii-age", "birth-date/chronological-age tell (path=non-json)"))
        return out
    out = []
    for path, leaf_text in iter_payload_leaves(data):
        out.extend(_scan_fragment(path, leaf_text, vice, literals, clinical))
    for path, key in iter_payload_keys(data):
        # A key name that matches a VALUE pattern is itself the value, and its path
        # would echo it — so the key fragment reports its parent's path + a mask.
        out.extend(_scan_fragment(f"{path[: -len(key) - 1]}.<key masked>", key, vice, literals, clinical))
    out.extend(_scan_keys(iter_payload_keys(data)))
    out.extend(_derived_age_hits(data))
    return out


def scan_schema_snapshots(snapshot_dir: str = _SNAPSHOT_DIR) -> dict:
    """Offline endpoint arm (CI-gating): key-tell scan of every committed shape
    snapshot, with route coverage asserted fail-closed against the AST-derived
    route set. Returns {violations: [(where, arm, detail)], scanned_paths: set,
    files: N}. `violations` includes one `endpoint-not-scanned` entry per route
    with neither a snapshot nor a reasoned exemption (#1935: never a silent pass).
    Raises (fail-closed) if the snapshot dir or route enumeration is unusable."""
    er, _cas = _import_endpoint_tools()
    discovered = set(er.discover_endpoint_paths())
    if len(discovered) < er.SANITY_FLOOR:
        raise RuntimeError(f"endpoint enumerator returned suspiciously few routes ({len(discovered)}) — refusing to scan")

    exemptions_path = os.path.join(snapshot_dir, "_exemptions.json")
    with open(exemptions_path) as f:
        exempt = set(json.load(f).keys())

    violations, scanned_paths, files = [], set(), 0
    snap_files = sorted(f for f in os.listdir(snapshot_dir) if f.endswith(".json") and f != "_exemptions.json")
    if not snap_files:
        raise RuntimeError(f"no shape snapshots in {snapshot_dir} — a vacuous scan is not a pass")
    for name in snap_files:
        fpath = os.path.join(snapshot_dir, name)
        try:
            with open(fpath) as f:
                snap = json.load(f)
        except Exception as e:
            violations.append((name, "endpoint-not-scanned", f"unreadable snapshot: {e}"))
            continue
        files += 1
        path = snap.get("path") or name
        scanned_paths.add(path)
        for arm, detail in _scan_keys(iter_shape_keys(snap.get("shape") or {})) + _derived_age_shape_hits(snap.get("shape") or {}):
            violations.append((path, arm, detail))

    for path in sorted(discovered - scanned_paths - exempt):
        violations.append((path, "endpoint-not-scanned", "no shape snapshot and no reasoned exemption — run deploy/capture_api_schemas.py"))
    return {"violations": violations, "scanned_paths": scanned_paths, "files": files}


# Routes that are deliberately DARK (built, flag-off, unlaunched): they answer 404 until the
# launch flips, so a 404 here is the intended state, not an unscanned surface (#5976). ONLY a
# 404 on a listed route is classified; a 200 is scanned like any other route, and any other
# status (5xx, 403, timeout) on a dark route still reds. Remove the entry when the route
# launches — a 404 on a launched route must red again.
DARK_ROUTES = {
    "/api/coach_brief": "Coaching Room CR1 brief — 404 while POL.PUBLICATION_LIVE is off (since 2026-11-09)",
    "/api/coach_room_words": "Coaching Room CR2 historical words — 404 while dark (since 2026-11-09)",
}


def scan_endpoints(base_url: str, fetcher=None, sleep_seconds: float = 0.25) -> dict:
    """Live endpoint arm (QA/manual, GET-only, serial): fetch every derivable GET
    payload from `base_url` and run scan_endpoint_payload over the real values.
    `fetcher(fetch_path) -> (status, parsed_json_or_None, err_or_None)` is
    injectable for tests; defaults to capture_api_schemas._fetch against base_url.
    Fail-closed: a route the arm planned to scan but could not read is reported as
    an `endpoint-not-scanned` violation, never folded into the pass tally (#1935)."""
    import time as _time

    er, cas = _import_endpoint_tools()
    cas.SITE_URL = base_url.rstrip("/")  # dynamic-param lookups must hit the same host
    plan = cas.build_plan()
    records = er.discover_endpoint_records()
    vice = _blocked_vice_keywords(require=True)  # live arm is owner/QA-run — fail-closed
    # #5947: the owner-only clinical record has no public projection, so every live payload is
    # read against its vocabulary too. Fail-closed the same way: a channel with no clinical
    # list raises here — the sweep goes red rather than report a surface it could not screen.
    clinical = _clinical_pattern(require=True)
    literals = _literal_denylist()
    fetch = fetcher or cas._fetch

    violations, scanned, skipped = [], [], {}
    for p in plan:
        path = p["path"]
        if p["action"] != "capture":
            skipped[path] = p["category"]
            continue
        # Write-path skip DERIVED from the router's own method declarations (the
        # AST walk), not from a hand-list: a future POST-only route is skipped
        # here automatically instead of red-ing the sweep with a 405.
        rec = records.get(path)
        if rec is not None and rec.methods == {"POST"}:
            skipped[path] = "write-path (POST-only, AST-derived)"
            continue
        fetch_path = p["fetch_path"]
        if path in cas.DYNAMIC_PARAM_LOOKUP:
            spec = cas.DYNAMIC_PARAM_LOOKUP[path]
            val = cas._resolve_dynamic_param(spec) if fetcher is None else None
            if val:
                fetch_path = f"{path}?{spec['query_param']}={val}"
        status, data, err = fetch(fetch_path)
        if fetcher is None and sleep_seconds:
            _time.sleep(sleep_seconds)
        if status == 404 and path in DARK_ROUTES:
            skipped[path] = f"dark route (404 expected): {DARK_ROUTES[path]}"
            continue
        if err or status != 200 or data is None:
            violations.append((path, "endpoint-not-scanned", f"HTTP {status}: {err or 'non-200/empty'}"))
            continue
        body = json.dumps(data)
        for arm, detail in scan_endpoint_payload(body, vice=vice, literals=literals, clinical=clinical):
            violations.append((path, arm, detail))
        scanned.append(path)
    return {"violations": violations, "scanned": scanned, "skipped": skipped, "literal_arm": "on" if literals else "skipped"}


def _report_endpoint_results(res: dict, what: str) -> int:
    if res["violations"]:
        print(f"[pii-guard] ❌ {len(res['violations'])} violation(s) on the {what}:", file=sys.stderr)
        for where, arm, detail in res["violations"]:
            print(f"    {where}: [{arm}] {detail}", file=sys.stderr)
        return 1
    print(f"[pii-guard] ✅ clean — no PII tells on the {what}")
    return 0


def main(argv) -> int:
    if len(argv) > 1 and argv[1] == "--tracked":
        require = "--require-vice" in argv[2:]
        res = scan_tracked_json(require_vice=require)
        if res["vice_arm"] == "skipped":
            print(
                "[pii-guard] NOTE: repo-hygiene arm SKIPPED — no content-filter channel source "
                "(env CONTENT_FILTER_JSON / config/content_filter.local.json / S3). "
                "Inject the CI secret to arm this gate (#2370)."
            )
            return 0
        print(f"[pii-guard] repo-hygiene arm: scanned {res['files']} tracked JSON files")
        return _report_endpoint_results(res, "tracked config/seed JSON surface")
    if len(argv) > 1 and argv[1] == "--snapshots":
        res = scan_schema_snapshots()
        print(f"[pii-guard] endpoint arm (offline): scanned {res['files']} shape snapshots covering {len(res['scanned_paths'])} routes")
        return _report_endpoint_results(res, "captured /api/* surface")
    if len(argv) > 1 and argv[1] == "--endpoints":
        base_url = argv[2] if len(argv) > 2 else "https://averagejoematt.com"
        res = scan_endpoints(base_url)
        print(
            f"[pii-guard] endpoint arm (live): scanned {len(res['scanned'])} payloads from {base_url} "
            f"({len(res['skipped'])} exempt: write-path/param) — literal arm {res['literal_arm']}"
        )
        return _report_endpoint_results(res, "live /api/* surface")
    args = [a for a in argv[1:] if a != "--require-vice"]
    require_vice = "--require-vice" in argv[1:]
    site_dir = args[0] if args else os.path.join(_ROOT, "site")
    if not os.path.isdir(site_dir):
        print(f"[pii-guard] site dir not found: {site_dir}", file=sys.stderr)
        return 2
    res = scan_site(site_dir, require_vice=require_vice)
    print(f"[pii-guard] scanned {res['files']} files in {site_dir} — vice arm {res['vice_arm']}, literal arm {res['literal_arm']}")
    if res["vice_arm"] == "skipped":
        print(
            "[pii-guard] NOTE: no content-filter channel source (env CONTENT_FILTER_JSON / "
            "config/content_filter.local.json / S3) — vice arm skipped; structural arms still enforced (#2370)."
        )
    if res["literal_arm"] == "skipped":
        print(
            "[pii-guard] NOTE: no personal denylist present (env PII_DENYLIST_JSON / "
            "config/pii_denylist.local.json) — literal arm skipped; structural + vice arms still enforced."
        )
    if res["violations"]:
        print(f"[pii-guard] ❌ {len(res['violations'])} violation(s) — blocking publish:", file=sys.stderr)
        for rel, arm, detail in res["violations"]:
            shown = detail if arm != "blocked-vice" else "blocked-category keyword (masked — #2370: never echoed)"
            print(f"    {rel}: [{arm}] {shown}", file=sys.stderr)
        return 1
    print("[pii-guard] ✅ clean — no guarded strings or PII on the public surface")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
