"""ER-06 — PII-to-public-surface guarantee (offline, GATING).

Editorial guardrails + docs/DATA_GOVERNANCE.md are *policy*; this is the
structural test that the published static site can't leak them. Runs the same
scanner the deploy uses (deploy/pii_surface_guard.py) over the committed `site/`
tree and fails on any guarded string or PII class. Offline (no AWS) so CI gates.

The scanner runs again, fail-closed, inside `sync_site_to_s3.sh` before the S3
sync — this test is the CI half of the same gate.
"""

import json
import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "deploy"))
import pii_surface_guard as guard  # noqa: E402

_SITE = os.path.join(_ROOT, "site")


def test_live_site_is_clean():
    """The committed public surface must have no guarded strings or PII.
    If this fails, a real leak is about to (or did) ship — fix the artifact,
    do not weaken the guard."""
    res = guard.scan_site(_SITE)
    assert not res["violations"], "PII/guardrail violations on the public surface:\n" + "\n".join(
        f"  {f}: [{arm}] {detail}" for f, arm, detail in res["violations"]
    )


def test_blocked_vice_keyword_is_caught():
    """Load-bearing: a policy-blocked term in a published artifact must fail.
    The literal term is pulled from the policy file, not written here."""
    kw = guard._blocked_vice_keywords()[0]
    hits = guard.scan_text(f"A 30-day challenge about {kw} for good.", vice=[kw], literals=[])
    assert any(arm == "blocked-vice" for arm, _ in hits)


def test_structural_pii_is_caught():
    """Load-bearing: SSN-shaped numbers and foreign emails fail."""
    ssn = guard.scan_text("SSN 123-45-6789 on file.", vice=[], literals=[])
    assert any(arm == "pii-ssn" for arm, _ in ssn)
    email = guard.scan_text("Reach me at someone.personal@gmail.com anytime.", vice=[], literals=[])
    assert any(arm == "pii-email" for arm, _ in email)


def test_allowlisted_email_passes():
    """The site's own contact + placeholders must NOT trip the email arm."""
    ok = guard.scan_text(f"Contact {'@'.join(['security', 'mattsusername.com'])} or type your@email.com.", vice=[], literals=[])
    assert not any(arm == "pii-email" for arm, _ in ok)


def test_literal_denylist_arm_when_provided():
    """When a personal denylist is supplied, a guarded literal fails — and the
    violation never echoes the literal back."""
    hits = guard.scan_text("An aside mentioning Acme Corp in passing.", vice=[], literals=["acme corp"])
    assert any(arm == "literal-denylist" for arm, _ in hits)
    assert all("acme" not in detail.lower() for _, detail in hits)


# ═══ Endpoint arm (#1945) — the /api/* surface, offline half ═══════════════════
#
# The static walk above never touched the ~130 live /api/* payloads (the #1943
# genome finding shipped through exactly that gap). These tests are the CI wiring
# for the guard's endpoint arm: same file, same job, gating.


def test_endpoint_arm_offline_scan_is_clean_and_covers_the_route_set():
    """The gate itself: every committed shape snapshot is key-tell clean, AND every
    AST-discovered route is either scanned or carries a reasoned exemption — an
    endpoint never scanned is a violation, not a silent pass (#1935 honesty class).
    A newly registered route with neither a snapshot nor an exemption fails HERE."""
    res = guard.scan_schema_snapshots()
    assert res["files"] >= 50, f"suspiciously few shape snapshots scanned ({res['files']}) — a vacuous scan is not a pass"
    assert not res["violations"], "PII tells (or unscanned routes) on the /api/* surface:\n" + "\n".join(
        f"  {w}: [{arm}] {detail}" for w, arm, detail in res["violations"]
    )


def test_endpoint_arm_coverage_check_fires_on_uncovered_routes(tmp_path):
    """Negative proof of the coverage direction: scanning a snapshot dir that
    covers almost nothing must report the real router's routes as
    endpoint-not-scanned — the check cannot go vacuous."""
    (tmp_path / "api_stub.json").write_text(json.dumps({"path": "/api/vitals", "shape": {"type": "object", "keys": {}}}))
    (tmp_path / "_exemptions.json").write_text("{}")
    res = guard.scan_schema_snapshots(snapshot_dir=str(tmp_path))
    not_scanned = [w for w, arm, _ in res["violations"] if arm == "endpoint-not-scanned"]
    assert len(not_scanned) > 50, "expected the uncovered real route set to red the offline arm"


def test_endpoint_arm_fires_on_a_planted_genetic_tell():
    """Regression guard (#1945 AC4): a payload carrying the #1943 leak class must
    red — both as a value tell and as a key tell."""
    payload = json.dumps({"snps": [{"rsid": "rs0000000", "genotype": "X/Y", "note": "heterozygous"}]})
    arms = {arm for arm, _ in guard.scan_endpoint_payload(payload, vice=[], literals=[])}
    assert "pii-genetic" in arms, "value-level genetic tell (rsID/genotype) must fire"
    assert "pii-genetic-key" in arms, "key-level genetic tell (rsid field) must fire"


def test_endpoint_arm_fires_on_a_planted_birth_year_field():
    """PhenoAge Option A: bio-age is public, chronological age NEVER. A payload
    that starts carrying a birth-year/DOB field must red."""
    hits = guard.scan_endpoint_payload(json.dumps({"profile": {"birth_year": 1985}}), vice=[], literals=[])
    assert any(arm == "pii-age-key" for arm, _ in hits)
    hits = guard.scan_endpoint_payload('{"bio": "date of birth: 1985-03-02"}', vice=[], literals=[])
    assert any(arm == "pii-age" for arm, _ in hits)


def test_endpoint_arm_allows_aggregate_genetic_counts_and_public_age_scores():
    """The sanctioned shapes must NOT trip: aggregate SNP counts (facts about the
    analysis, #1943) and the public fitness/bio-age scores (Option A keeps those)."""
    ok = json.dumps({"genome": {"total_snps": 111, "snp_count": 8}, "vitals": {"fitness_age": 44, "bio_age": 39.2, "phenoage": None}})
    hits = [
        h for h in guard.scan_endpoint_payload(ok, vice=[], literals=[]) if h[0].startswith("pii-genetic") or h[0].startswith("pii-age")
    ]
    assert hits == [], f"sanctioned aggregate/public-age shapes must pass, got {hits}"


def test_endpoint_arm_fires_on_a_figure_of_his_phenotypic_age():
    """Owner ruling 2026-11-14: the Levine formula is linear in age and its inputs are public, so a served phenotypic
    age IS the chronological age to about a year. A number under the key reds at any depth; null and the snapshot's
    reference object are the sanctioned shapes."""
    for leak in ({"phenoage": 39}, {"journey": {"phenoage": {"phenotypic_age": 39.2}}}, {"x": [{"pheno_age": 39}]}):
        hits = guard.scan_endpoint_payload(json.dumps(leak), vice=[], literals=[])
        assert any(arm == "pii-age-derived" for arm, _ in hits), leak
    for ok in (
        {"phenoage": None, "withheld": "derived_from_chronological_age"},
        {"journey": {"phenoage": {"as_of": "2026-04-03", "reference": {"slope": 0.892}}}},
    ):
        hits = guard.scan_endpoint_payload(json.dumps(ok), vice=[], literals=[])
        assert not any(arm == "pii-age-derived" for arm, _ in hits), ok


def test_card_arm_ignores_float_mantissas_but_still_catches_a_card():
    """#1945 field finding: /api/character_receipt's xp_delta float carries 16
    consecutive mantissa digits — a number's tail, not a card. The tightened
    regex must skip it while a bare 16-digit number still fires."""
    clean = guard.scan_text('{"xp_delta": 1.5714285714285714}', vice=[], literals=[])
    assert not any(arm == "pii-card" for arm, _ in clean)
    dirty = guard.scan_text("card 4111111111111111 on file", vice=[], literals=[])
    assert any(arm == "pii-card" for arm, _ in dirty)


def test_card_arm_ignores_doi_suffixes_but_not_a_card_beside_one():
    """#1983: publisher DOI suffixes can be exactly 16 digits (Sage's
    10.1177/0265407512453827). A DOI is a citation, and citations are the point of
    the experiment library — but the masking is syntactic (`10.NNNN/` required), so
    a real card sitting in the same document still fires."""
    doi = '{"source_url": "https://doi.org/10.1177/0265407512453827"}'
    assert not any(arm == "pii-card" for arm, _ in guard.scan_text(doi, vice=[], literals=[]))
    both = doi + " card 4111111111111111 on file"
    assert any(arm == "pii-card" for arm, _ in guard.scan_text(both, vice=[], literals=[]))
    # A bare 16-digit run that merely LOOKS DOI-adjacent is not masked.
    assert any(arm == "pii-card" for arm, _ in guard.scan_text("doi 0265407512453827", vice=[], literals=[]))


# ═══ #4164 — the envelope request_id false positive ═══════════════════════════
#
# `_meta.request_id` (lambdas/web/site_api_common.py, from `_uuid.uuid4().hex[:16]`)
# lands as all-decimal ~0.09% of the time, which tripped `pii-card` on a scheduled
# sweep while a same-instant local re-run came up non-digit and passed. The fix is a
# JSON-PATH allowlist on the endpoint arm, not a `_CARD_RE` change — a card anywhere
# ELSE in the payload, including right beside `_meta`, must still fire.

_SIXTEEN_DIGITS = "4111111111111111"


def test_card_arm_ignores_meta_request_id_but_not_a_sibling_card():
    """The exact #4164 shape: a 16-digit `_meta.request_id` passes; the same 16
    digits sitting in a content field right beside it reds — the mutation control
    proving the allowlist is scoped by PATH, not by "seen a `_meta` object once"."""
    clean = json.dumps({"_meta": {"request_id": _SIXTEEN_DIGITS, "served_at": "now"}, "cadence": {"streak": 4}})
    assert not any(arm == "pii-card" for arm, _ in guard.scan_endpoint_payload(clean, vice=[], literals=[]))

    dirty = json.dumps({"_meta": {"request_id": _SIXTEEN_DIGITS}, "cadence": {"note": _SIXTEEN_DIGITS}})
    hits = [d for arm, d in guard.scan_endpoint_payload(dirty, vice=[], literals=[]) if arm == "pii-card"]
    assert hits, "a 16-digit run OUTSIDE the envelope id must still fire even when the envelope id is also present"


def test_card_arm_ignores_an_embedded_sub_responses_envelope_id_and_nothing_else():
    """#6272: /api/snapshot embeds sub-responses, each with its own `_meta.request_id`. A 16-digit envelope id
    at `$.journey._meta.request_id` passes; a `request_id` outside `_meta`, another key under a nested `_meta`,
    and a content field beside the nested envelope all still fire."""
    clean = json.dumps({"journey": {"_meta": {"request_id": _SIXTEEN_DIGITS}}, "character": {"_meta": {"request_id": _SIXTEEN_DIGITS}}})
    assert not any(arm == "pii-card" for arm, _ in guard.scan_endpoint_payload(clean, vice=[], literals=[]))
    for dirty in (
        {"journey": {"request_id": _SIXTEEN_DIGITS}},  # not under _meta
        {"journey": {"_meta": {"note": _SIXTEEN_DIGITS}}},  # another key under the envelope
        {"journey": {"_meta": {"request_id": "abc"}, "note": _SIXTEEN_DIGITS}},  # beside it
        {"items": [{"_meta": {"request_id": _SIXTEEN_DIGITS}}]},  # inside a list: not an embedded sub-response
    ):
        hits = [d for arm, d in guard.scan_endpoint_payload(json.dumps(dirty), vice=[], literals=[]) if arm == "pii-card"]
        assert hits, dirty


def test_card_arm_ignores_the_error_envelopes_top_level_request_id():
    """`_error()`'s envelope carries `request_id` at the TOP level (not under
    `_meta`) — the second of the two shapes the census found."""
    clean = json.dumps({"error": "not found", "request_id": _SIXTEEN_DIGITS})
    assert not any(arm == "pii-card" for arm, _ in guard.scan_endpoint_payload(clean, vice=[], literals=[]))


def test_card_violation_output_carries_the_path_and_never_the_digits():
    """Triage-from-the-log-alone contract: the violation detail names the JSON
    path of the match and never echoes the matched digits."""
    payload = json.dumps({"cadence": {"note": _SIXTEEN_DIGITS}})
    hits = [d for arm, d in guard.scan_endpoint_payload(payload, vice=[], literals=[]) if arm == "pii-card"]
    assert hits, "expected a pii-card violation on the planted content field"
    assert any("$.cadence.note" in d for d in hits), hits
    assert all(_SIXTEEN_DIGITS not in d for d in hits), f"violation detail leaked the matched value: {hits}"


def test_card_arm_non_json_body_falls_back_and_still_fires_without_a_path():
    """A body that is not JSON has no path to scope by — the arm cannot be
    scoped and must still fire, marked non-json rather than a fabricated path."""
    hits = [
        d for arm, d in guard.scan_endpoint_payload("not json, card 4111111111111111 on file", vice=[], literals=[]) if arm == "pii-card"
    ]
    assert hits, "a non-JSON body with a bare card number must still fire"
    assert any("non-json" in d for d in hits), hits
    assert all(_SIXTEEN_DIGITS not in d for d in hits), f"violation detail leaked the matched value: {hits}"


def test_every_endpoint_violation_names_its_path_and_never_its_value():
    """#4164 box 3, the CLASS behind the request_id red: the scheduled sweep's log is a
    PUBLIC Actions run, so every endpoint-arm line must be triageable from its JSON
    path alone and must never echo the matched value — not the vocabulary the vice
    arm guards, not an address, not an SSN. One payload plants every value arm at a
    distinct path (plus a tell hiding in a KEY name, and the envelope id that must
    stay silent); each arm must name its path and the joined output must carry none
    of the planted values."""
    kw, email, ssn = "zzzguardedword", "someone.personal@gmail.com", "123-45-6789"
    payload = json.dumps(
        {
            "_meta": {"request_id": _SIXTEEN_DIGITS},
            "a": {"note": f"an aside about {kw} here"},
            "b": [{"contact": email}],
            "c": ssn,
            "d": "born in 1985",
            "e": "rs0000000",
            email: 1,
        }
    )
    hits = guard.scan_endpoint_payload(payload, vice=[kw], literals=[])
    by_arm: dict = {}
    for arm, detail in hits:
        by_arm.setdefault(arm, []).append(detail)
    expected = {"blocked-vice": "$.a.note", "pii-email": "$.b[].contact", "pii-ssn": "$.c", "pii-age": "$.d", "pii-genetic": "$.e"}
    for arm, path in expected.items():
        assert any(d.startswith(path + " ") for d in by_arm.get(arm, [])), f"{arm} must name {path}: {by_arm}"
    assert any(
        d.startswith("$.<key masked> ") for d in by_arm["pii-email"]
    ), f"a tell in a KEY must fire at its parent's path, masked: {by_arm}"
    assert "pii-card" not in by_arm, f"the envelope's request_id must stay silent among real findings: {by_arm}"
    joined = " ".join(d for _, d in hits)
    for value in (kw, email, ssn, _SIXTEEN_DIGITS):
        assert value not in joined, f"a violation line echoed a matched value: {joined}"


def test_clinical_arm_names_the_path_masks_the_term_and_is_off_unless_handed_a_pattern():
    """#5947: the endpoint arm reads a payload against the owner-only clinical vocabulary when handed its
    compiled pattern (synthetic term here). The violation names the JSON path and never the term; a phrase
    matches across a hyphen; and without a pattern the arm is off — every other caller is unchanged."""
    import re

    pattern = re.compile(r"(?<!\w)(?:zzzclinicalterm|zzz[\s\-]+phrase)(?!\w)", re.IGNORECASE)
    payload = json.dumps({"items": [{"pitch": "a week after the ZzzClinicalTerm finding"}], "note": "the zzz-phrase again"})
    hits = guard.scan_endpoint_payload(payload, vice=[], literals=[], clinical=pattern)
    assert sorted(d.split(" ")[0] for arm, d in hits if arm == "clinical-record") == ["$.items[].pitch", "$.note"], hits
    assert all("zzz" not in d.lower() for _, d in hits), f"a violation line echoed the term: {hits}"
    assert guard.scan_endpoint_payload(payload, vice=[], literals=[]) == []
    fallback = guard.scan_endpoint_payload("plain text with zzzclinicalterm", vice=[], literals=[], clinical=pattern)
    assert [arm for arm, _ in fallback] == ["clinical-record"] and "zzz" not in fallback[0][1]


def test_non_json_body_violations_are_masked_too():
    """The non-JSON fallback has no path to give, but it still never gives the value."""
    hits = guard.scan_endpoint_payload("plain text: someone.personal@gmail.com and 123-45-6789", vice=[], literals=[])
    assert {"pii-email", "pii-ssn"} <= {arm for arm, _ in hits}, hits
    assert all("non-json" in d for _, d in hits), hits
    assert all("gmail" not in d and "123-45" not in d for _, d in hits), hits


def test_live_arm_unreachable_endpoint_is_a_violation_never_a_pass():
    """#1935: an endpoint the arm planned to scan but could not read must land as
    an endpoint-not-scanned violation — fail-closed, no silent pass tally."""
    res = guard.scan_endpoints("https://unit-test.invalid", fetcher=lambda p: (None, None, "connection refused (unit stub)"))
    assert res["scanned"] == []
    assert res["violations"], "an unreadable surface must red, not pass"
    assert all(arm == "endpoint-not-scanned" for _, arm, _ in res["violations"])


def test_live_arm_classifies_a_dark_route_404_but_still_reds_everything_else(monkeypatch):
    """#5976: a 404 on a registered DARK route is skipped with its reason; a 404 on any
    other route, a 5xx on a dark route, and a leak in a dark route's 200 all still red."""

    dark = set(guard.DARK_ROUTES)

    def run(dark_status, other_status=200, dark_body=None):
        def stub(fetch_path):
            path = fetch_path.split("?")[0]
            if path in dark:
                return dark_status, dark_body, None
            if path == "/api/vitals":
                return other_status, ({"ok": 1} if other_status == 200 else None), None
            return 200, {"ok": 1}, None

        return guard.scan_endpoints("https://unit-test.invalid", fetcher=stub)

    res = run(404)
    assert not [v for v in res["violations"] if v[0] in guard.DARK_ROUTES], res["violations"]
    assert all(r in res["skipped"] and "dark route" in res["skipped"][r] for r in guard.DARK_ROUTES)
    # must-fail controls
    assert [v for v in run(500)["violations"] if v[0] in guard.DARK_ROUTES], "5xx on a dark route must red"
    leak = run(200, dark_body={"user": {"birth_year": 1985}})
    assert any(arm == "pii-age-key" for _, arm, _ in leak["violations"]), "a launched dark route is scanned"
    monkeypatch.setattr(guard, "DARK_ROUTES", {})
    assert [v for v in run(404)["violations"] if v[0] in ("/api/coach_brief", "/api/coach_room_words")], "undeclared 404 must red"


def test_live_arm_skips_a_token_only_door_and_still_reds_a_seeded_leak(monkeypatch):
    """#6272: the brief door answers a token-less GET with its by-design HTML 404. The live arm
    must skip it as auth-gated (its refusal is asserted by the QA API sweep instead), while
    a seeded leak on a scanned route and an undeclared non-JSON 404 both still red."""
    sys.path.insert(0, os.path.join(_ROOT, "deploy"))
    import capture_api_schemas as cas  # noqa: PLC0415

    door = "/api/brief_response"
    fetched = []

    def stub(fetch_path, *, leak_on=None, html_404_on=door):
        path = fetch_path.split("?")[0]
        fetched.append(path)
        if path == html_404_on:
            return 404, None, "non-JSON body: Expecting value: line 1 column 1 (char 0)"
        if path == leak_on:
            return 200, {"user": {"birth_year": 1985}}, None
        return 200, {"ok": 1}, None

    res = guard.scan_endpoints("https://unit-test.invalid", fetcher=stub)
    assert door not in fetched, "a token-only door must never be probed"
    assert res["skipped"].get(door) == "auth-gated"
    assert not [v for v in res["violations"] if v[0] == door], res["violations"]
    assert res["violations"] == [], res["violations"]
    # must-fail controls: a seeded leak on a scanned route reds; an undeclared HTML 404 reds
    leak = guard.scan_endpoints("https://unit-test.invalid", fetcher=lambda p: stub(p, leak_on="/api/vitals"))
    assert ("/api/vitals", "pii-age-key") in {(w, a) for w, a, _ in leak["violations"]}, leak["violations"]
    broken = guard.scan_endpoints("https://unit-test.invalid", fetcher=lambda p: stub(p, html_404_on="/api/vitals"))
    assert [v for v in broken["violations"] if v[0] == "/api/vitals" and v[1] == "endpoint-not-scanned"]
    # and without the planner row the door reds exactly as it did on the live sweep
    monkeypatch.setattr(cas, "AUTH_GATED_EXEMPT", {})
    regressed = guard.scan_endpoints("https://unit-test.invalid", fetcher=stub)
    assert [v for v in regressed["violations"] if v[0] == door and v[1] == "endpoint-not-scanned"]


def test_every_auth_gated_ledger_row_is_a_planner_row():
    """#6272 set guard: an auth-gated row written into the committed ledger by hand, with no
    planner row, is the exact drift that red-ed the daily sweep (and a full recapture would
    rewrite it as capture-failed). The two sets must be equal, with the same reason."""
    sys.path.insert(0, os.path.join(_ROOT, "deploy"))
    import capture_api_schemas as cas  # noqa: PLC0415

    ledger = json.load(open(os.path.join(_ROOT, "tests", "api_schemas", "_exemptions.json"), encoding="utf-8"))
    gated = {k: v["reason"] for k, v in ledger.items() if isinstance(v, dict) and v.get("category") == "auth-gated"}
    assert gated == cas.AUTH_GATED_EXEMPT


def test_live_arm_fires_on_a_planted_payload_and_never_fetches_post_only_routes(monkeypatch):
    """Two properties through one stubbed sweep: (a) a planted tell in a fetched
    payload reds; (b) POST-only routes — derived from the router's own AST method
    sets, not a hand-list — are never fetched, even when NEITHER carries an explicit
    WRITE_PATH_EXEMPT entry (the fallback this branch exists for).

    #3324 closed the exemption gap `/api/cohort_submit` and `/api/replicate_certify`
    used to sit in (both now have an explicit deploy/capture_api_schemas.py
    WRITE_PATH_EXEMPT entry, restoring their proper "write-path" reason text) — so
    this test no longer has a naturally-occurring uncovered example to prove the
    AST-derived FALLBACK with. Monkeypatching WRITE_PATH_EXEMPT empty for the
    duration of this one test forces both routes through the fallback branch
    regardless of which real routes happen to carry an explicit entry, so the
    assertion keeps proving the mechanism rather than depending on a coincidental
    gap that a future PR (rightly) closes."""
    sys.path.insert(0, os.path.join(_ROOT, "deploy"))
    import capture_api_schemas as cas  # noqa: PLC0415

    monkeypatch.setattr(cas, "WRITE_PATH_EXEMPT", {})

    fetched = []

    def stub_fetch(fetch_path):
        fetched.append(fetch_path)
        return 200, {"user": {"birth_year": 1985}, "snp": "rs0000000"}, None

    res = guard.scan_endpoints("https://unit-test.invalid", fetcher=stub_fetch)
    arms = {arm for _, arm, _ in res["violations"]}
    assert "pii-age-key" in arms and "pii-genetic" in arms
    post_only_skips = [p for p, cat in res["skipped"].items() if "AST-derived" in cat]
    assert "/api/cohort_submit" in post_only_skips and "/api/replicate_certify" in post_only_skips
    assert not (set(post_only_skips) & {f.split("?")[0] for f in fetched}), "a POST-only route must never be probed"


def test_guard_genetic_vocabulary_covers_the_platform_definition():
    """One definition of 'genetic identifier' for the platform: the guard's tell
    regexes must keep matching the canonical probe set that
    lambdas/web/site_api_vitals._GENETIC_TEXT_RE and
    tests/test_public_genetic_privacy_absolute._GENETIC_KEY_RE encode — drift here
    means the arms silently diverged from the labs/genome absolutes."""
    for probe in ("genotype", "rs0000000", "allele"):
        assert guard._GENETIC_VALUE_RE.search(probe), f"value tell must match {probe!r}"
    for key in ("rsid", "genotype", "snp_id", "allele", "gene", "genes", "gene_name", "rs123"):
        assert guard._GENETIC_KEY_RE.search(key), f"key tell must match key {key!r}"
    for key in ("total_snps", "snp_count", "n_snps"):
        assert key in guard._GENETIC_AGGREGATE_KEYS
    for benign in ("generated_at", "genesis", "risk_summary", "hours", "first_seen"):
        assert not guard._GENETIC_KEY_RE.search(benign), f"benign key {benign!r} must not trip the genetic arm"
    for benign in ("fitness_age", "bio_age", "phenoage", "average", "message_age_seconds"):
        assert not guard._CHRON_AGE_KEY_RE.search(benign), f"benign key {benign!r} must not trip the age arm"


def test_denylist_is_not_committed_in_cleartext():
    """The repo is PUBLIC: the personal denylist must never be tracked by git.
    Only a values-free example template may be committed."""
    tracked = subprocess.run(
        ["git", "ls-files", "config/pii_denylist.local.json"], cwd=_ROOT, capture_output=True, text=True
    ).stdout.strip()
    assert tracked == "", "config/pii_denylist.local.json must be gitignored, never committed"
    example = os.path.join(_ROOT, "config", "pii_denylist.example.json")
    assert os.path.exists(example), "ship a values-free config/pii_denylist.example.json template"
    with open(example) as f:
        terms = [t for t in json.load(f).get("terms", []) if not t.startswith("<")]
    assert terms == [], "the example denylist must contain no real values (placeholders only)"


# ═══ Repo-hygiene arm (#2370) — tracked JSON is itself a public surface ═════════
#
# The repo is PUBLIC, so a tracked config/seed JSON that carries a blocked-category
# keyword IS the leak (the denylist inversion #2370 scrubbed). The unit suite runs
# on the NEUTRAL fixture vocabulary conftest injects; the real-vocabulary scans
# below re-resolve the channel (pre-conftest CI secret value, local file, or S3)
# and SKIP VISIBLY when no source exists — they run armed in ci-lint (secret) and
# on owner machines (content_filter.local.json), plus fail-closed at deploy time
# (sync_site_to_s3.sh --require-vice).

import conftest as _conftest  # noqa: E402 — REAL_CONTENT_FILTER_ENV preserved pre-injection
import pytest  # noqa: E402


def _real_channel_vocab(monkeypatch):
    """Resolve the REAL vocabulary (not the neutral fixture): restore the
    pre-conftest env value, else fall through to local file / S3. Returns [] when
    no real source exists (caller skips visibly)."""
    sys.path.insert(0, os.path.join(_ROOT, "lambdas"))
    from privacy import content_filter_channel

    if _conftest.REAL_CONTENT_FILTER_ENV:
        monkeypatch.setenv("CONTENT_FILTER_JSON", _conftest.REAL_CONTENT_FILTER_ENV)
    else:
        monkeypatch.delenv("CONTENT_FILTER_JSON", raising=False)
    content_filter_channel.reset_cache()
    try:
        return content_filter_channel.blocked_keywords(require=False)
    finally:
        pass


@pytest.fixture
def _restore_channel_cache():
    yield
    sys.path.insert(0, os.path.join(_ROOT, "lambdas"))
    from privacy import content_filter_channel

    content_filter_channel.reset_cache()


def test_tracked_json_surface_is_clean_with_real_vocabulary(monkeypatch, _restore_channel_cache):
    """The gate itself (#2370 AC): no git-tracked JSON file carries a
    blocked-category keyword. Runs with the REAL vocabulary when a channel source
    exists; otherwise skips visibly (armed in ci-lint via the secret)."""
    vocab = _real_channel_vocab(monkeypatch)
    if not vocab:
        pytest.skip("no real content-filter channel source — armed in ci-lint (secret) / locally (local.json)")
    res = guard.scan_tracked_json(vocab=vocab)
    assert res["vice_arm"] == "on"
    assert res["files"] > 100, f"suspiciously few tracked JSON files scanned ({res['files']})"
    assert not res["violations"], "tracked JSON carries blocked-category keyword(s):\n" + "\n".join(
        f"  {f}: [{arm}] {detail}" for f, arm, detail in res["violations"]
    )


def test_live_site_is_vice_clean_with_real_vocabulary(monkeypatch, _restore_channel_cache):
    """The committed site/ tree scanned against the REAL vocabulary (the neutral
    fixture scan in test_live_site_is_clean covers the structural arms)."""
    vocab = _real_channel_vocab(monkeypatch)
    if not vocab:
        pytest.skip("no real content-filter channel source — armed in ci-lint (secret) / locally (local.json)")
    res = guard.scan_site(_SITE)
    vice_hits = [v for v in res["violations"] if v[1] == "blocked-vice"]
    assert res["vice_arm"] == "on"
    assert not vice_hits, f"{len(vice_hits)} blocked-category hit(s) on the committed site tree (terms masked)"


def test_tracked_arm_fires_on_a_seeded_violation(tmp_path):
    """Mutation proof (#2370 AC: 'a screen whose suite passes with the screen
    deleted guards nothing'): seed a JSON file with a (neutral) vocabulary term
    and prove the arm actually fires — and that the violation never echoes the
    term back (public CI logs)."""
    dirty = tmp_path / "seed.json"
    dirty.write_text(json.dumps({"habit": "No fizzlewick"}))
    clean = tmp_path / "clean.json"
    clean.write_text(json.dumps({"habit": "No sugar"}))
    vocab = ["fizzlewick", "zzq"]

    res = guard.scan_tracked_json(files=[str(dirty)], vocab=vocab)
    assert res["violations"], "the repo-hygiene arm did not fire on a seeded violation — the screen guards nothing"
    for _f, arm, detail in res["violations"]:
        assert arm == "tracked-blocked-vice"
        assert "fizzlewick" not in detail.lower(), "violation output must never echo the term"

    res_clean = guard.scan_tracked_json(files=[str(clean)], vocab=vocab)
    assert res_clean["violations"] == [], "the arm fired on a clean file — false positive"


def test_tracked_arm_catches_zero_width_and_spaced_obfuscation(tmp_path):
    """The obfuscation classes the runtime scrub defends against must not slip
    a tracked file past the repo-hygiene arm either: zero-width-split and
    punctuation-split long terms are caught on the normalized pass."""
    zwsp = tmp_path / "zwsp.json"
    # ensure_ascii=False keeps the REAL zero-width char in the file (the escaped
    # \\u form is a different, out-of-scope obfuscation — a human pasting a term
    # into a config produces the raw char).
    zwsp.write_text(json.dumps({"note": "about fizz​lewick today"}, ensure_ascii=False), encoding="utf-8")
    spaced = tmp_path / "spaced.json"
    spaced.write_text(json.dumps({"note": "f-i-z-z-l-e-w-i-c-k is the topic"}))
    for seeded in (zwsp, spaced):
        res = guard.scan_tracked_json(files=[str(seeded)], vocab=["fizzlewick"])
        assert res["violations"], f"obfuscated seeded term not caught in {seeded.name}"


def test_tracked_arm_skips_visibly_without_vocabulary():
    """No vocabulary → the arm reports itself SKIPPED (never an empty-vocabulary
    'pass' — #2203 class)."""
    res = guard.scan_tracked_json(files=["does-not-matter.json"], vocab=[])
    assert res["vice_arm"] == "skipped"
    assert res["violations"] == []


def test_site_scan_requires_vice_arm_on_the_deploy_path(monkeypatch, _restore_channel_cache):
    """--require-vice fail-closed proof: with NO channel source, the deploy-path
    form raises instead of shipping with the vice arm dark."""
    sys.path.insert(0, os.path.join(_ROOT, "lambdas"))
    from privacy import content_filter_channel

    monkeypatch.delenv("CONTENT_FILTER_JSON", raising=False)
    monkeypatch.setattr(content_filter_channel, "_from_local_file", lambda: None)
    monkeypatch.setattr(content_filter_channel, "_from_s3_boto", lambda bucket: None)
    monkeypatch.setattr(content_filter_channel, "_from_s3_cli", lambda bucket: None)
    content_filter_channel.reset_cache()
    with pytest.raises(content_filter_channel.ContentFilterUnavailable):
        guard.scan_site(_SITE, require_vice=True)
    # The permissive form reports the arm skipped instead (offline CI posture).
    res = guard.scan_site(_SITE, require_vice=False)
    assert res["vice_arm"] == "skipped"


# premerge-gate: privacy — the one most costly to catch late
