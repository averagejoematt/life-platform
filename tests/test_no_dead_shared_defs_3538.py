"""tests/test_no_dead_shared_defs_3538.py — #3538: nothing dead rides in every bundle.

THE COST. Under the one-bundle rule (#781, CONVENTIONS §1) ``deploy/build_bundle.py``'s
``stage_tree()`` copies the ENTIRE ``lambdas/`` tree into EVERY Lambda zip — ~104 of them
(ADR-146, #1653: "the bundle stages the tree at the zip root"). A public function nothing
calls is not merely clutter, it is carried ~104 times, appears in every reader's grep, and
reads as API — for ANY package under ``lambdas/``, not just ``common/`` and ``ai/``.
#1239 established the discipline and deleted eight such functions, but scoped its guard to
the word "intelligence" (a fixed list of 8 named symbols, not a general scan); #3538 added
a general AST scan but still hard-typed its package list to ``("lambdas/common",
"lambdas/ai")`` — 2 of the ~15 packages actually staged. #3609 box 2 (the forensic RCA's
principal ROW4, docs/reviews/FORENSIC_RCA_2026-09-05.md) closes that gap: the package list
below is DERIVED from ``build_bundle.stage_tree()``'s own output rather than hand-typed, so
a new package under ``lambdas/`` is covered the day it is created, with zero code change
here. Widening the scan from 2 packages to ~15 surfaced 101 previously-invisible
unreferenced defs (recorded below, dated 2026-09-19) — each is either a genuinely orphaned
function (0 references anywhere, not even a test) or a test-only helper with no production
caller yet. None are deleted in this PR: this is a STRUCTURAL fix (the scan's own reach),
and a bulk deletion campaign across a dozen packages — several owned by other concurrent
lanes the night this landed — is its own scoped follow-up, not a side effect of fixing the
package list. The registry entries below say so explicitly and name the evidence.

WHAT IS FLAGGED. A top-level, non-underscore ``def``/``async def`` in any package
``build_bundle.stage_tree()`` stages (i.e. any top-level ``lambdas/<pkg>``) with ZERO
references across the live surface:

    lambdas/  mcp/  deploy/  scripts/  cdk/  and the harnesses in tests/ that are
    not themselves tests (qa/visual_qa.py, qa/visual_ai_qa.py, …)

``tests/test_*.py`` is deliberately NOT live surface — a function whose only caller is
its own unit test is the thing this guard exists to find. The harnesses ARE live: they
run in CI as gates, and excluding them would have made this guard delete working code
(see ``attributed_to`` below).

HOW A REFERENCE IS COUNTED — both ways, because either alone is wrong:
  * AST (``Name`` load, attribute access, ``import``/``from`` alias). A mention inside a
    COMMENT is not a reference; a text scan counts it and calls dead code live.
    ``budget_guard.hard_stopped`` is the live specimen: its only non-test "reference" in
    the repo is a sentence in scripts/gate_census_enforcement.py's prose.
  * String literals. ``getattr(mod, "name")`` is invisible to AST, and this repo does it:
    ``qa/visual_ai_qa.py`` reaches ``bedrock_client.attributed_to`` by string. An
    AST-only scan calls that function dead, and deleting it breaks the visual-QA gate —
    the exact "string/getattr dispatch is invisible to the scan" caveat #3538 carries.

THE ALLOWLIST IS SHRINK-ONLY. An entry for a def the scan no longer flags fails, so it
can only get smaller. Prefer deletion; an entry has to say what would call the function
— or, for the #3609 widen's batch, honestly say that NOTHING does (see above).
"""

import ast
import os
import pathlib
import sys
import tempfile

_TESTS = pathlib.Path(__file__).resolve().parent
_REPO = _TESTS.parent

_DEPLOY_DIR = str(_REPO / "deploy")
if _DEPLOY_DIR not in sys.path:
    sys.path.insert(0, _DEPLOY_DIR)
import build_bundle  # noqa: E402

if str(_REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(_REPO / "scripts"))
import repo_walk  # noqa: E402 — the one shared exclusion (#5273)


def _staged_package_names() -> tuple[str, ...]:
    """The scan's package list, read from ``build_bundle.stage_tree()``'s OWN output —
    not a hand-typed tuple (#3609 box 2). Actually invoking ``stage_tree()`` (into a
    scratch dir, same pattern as tests/test_deploy_bundle_paths.py) means a change to
    what the bundle excludes (``build_bundle.EXCLUDE_DIRS``) or a brand-new package
    dropped under ``lambdas/`` changes this list automatically, with no edit here.
    Non-Python staged directories (``config/``, ``fonts/``) fall out on their own: they
    carry no top-level ``def`` for ``_public_top_level_defs()`` to find."""
    with tempfile.TemporaryDirectory() as td:
        out = build_bundle.stage_tree(os.path.join(td, "stage"))
        names = sorted(p.name for p in pathlib.Path(out).iterdir() if p.is_dir())
    return tuple(f"lambdas/{name}" for name in names)


SCAN_PACKAGES = _staged_package_names()
LIVE_DIRS = ("lambdas", "mcp", "deploy", "scripts", "cdk")

# "package/module.py:name" -> what actually calls it. Deletion is the default; an entry
# here is a claim about a live caller the AST+string scan cannot see.
#
# Three shared defs whose only callers are deploy-time tools are NOT flagged and need no
# entry, because deploy/ and scripts/ are live surface here: token_alarm_window
# .window_for_genesis (deploy/restart_pipeline.py, deploy/restart_verify.py),
# record_text.coach_output_text (deploy/backfill_recall_embeddings.py) and
# request_validator.validate_source (deploy/dedup_source_records.py). That they ride in
# the bundle unused at RUNTIME is a packaging question (#781), not a dead-code one.
ALLOWED_UNREFERENCED_SHARED_DEFS: dict[str, str] = {
    "lambdas/common/structured_prediction_policy.py:method_version_of": (
        "the read-time method label of a prediction row (no stamp reads '1'). #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the record and calibration producers when they split the two records at cut-over; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when a producer calls it."
    ),
    "lambdas/coach/structured_resolver.py:file_erratum": (
        "the append-only correction of a data or code fault on a resolved row. #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/coach/structured_scoring.py:block_bootstrap_skill": (
        "the by-round bootstrap interval of a family's skill. #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/coach/structured_scoring.py:evidence_level": (
        "what a family's result may be called (too_early / exploratory / undefined). #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/coach/structured_scoring.py:family_pairs": (
        "the loss pairs of one family in one version segment. #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/coach/structured_scoring.py:scored_rounds": (
        "the number of scored rounds (the evidence size). #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/common/structured_prediction_policy.py:verify_commitment": (
        "the check of a released blinded answer against its filing-day commitment. #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/web/site_api_structured.py:public_record": (
        "the unrouted public read the method 2 presentation will use (off: PUBLIC_LIVE). #6408, built dark (owner direction 2026-11-29: no live filing, no public page yet). Called by the method 2 report and page build that follows his final approval; until then pinned by tests/test_structured_predictions_6408.py. Delete this entry when that build calls it."
    ),
    "lambdas/health/grounded_intake_facts.py:build_facts": (
        "#6212/#6291: the all-three-facts entry point of the grounded nutrition and body-composition facts. #6291 wires the module through ONE importer (coach/personal_context.py, behind the coach-context switch, still off), which calls intake_fact and scan_fact directly because the home-scale fact (scale_fact) has no stored series read yet. Pinned by tests/test_grounded_intake_facts_6212.py. Delete this entry when a reader calls build_facts (or delete build_facts if scale_fact stays unread)."
    ),
    "lambdas/research/hypotheses.py:prompt_interpretations": (
        "#6292 (owner ruling 2026-11-26, 'Later, explicitly reviewed hypotheses may be made available as attributed, uncertain interpretations - not facts'): the default-off prompt seam. NOTHING may call it until that ruling gets its own reviewed change; tests/test_personal_hypotheses_6292.py asserts it returns [] and that no module in lambdas/, mcp/ or scripts/ calls it. Delete this entry when that change wires a caller."
    ),
    "lambdas/content/private_call_check.py:ledger_findings": (
        "#6199 G2 (owner ruling 2026-11-22 §1): the live invariant tying the ledger's withheld_paths annotation to the private-call detector, run read-only by the driver after the annotation data step (no Lambda calls it until the qa-smoke dead-man leg the PROPORTIONALITY row names); pinned by tests/test_story_ledger_public_view_6199.py. Delete this entry when that leg calls it."
    ),
    "lambdas/content/elena_canon.py:verify_anchors": (
        "#6178 (owner ruling 2026-11-22 §7, 'only eligible, verified voice examples'): the voice-anchor re-verification, run by hand against the live site whenever VOICE_ANCHORS changes (its fetch is injected, so no Lambda calls it); pinned by tests/test_elena_canon_refinements_6178.py. Delete this entry if the check moves into a script."
    ),
    "lambdas/common/goals_field_privacy.py:is_named": (
        "Owner ruling 2026-11-10 (6): the coverage guard's predicate - every config/user_goals.json field is named by the field review (tests/test_goals_field_privacy.py). Delete this entry if the guard moves into a script."
    ),
    "lambdas/coach/grade_corrections.py:apply_baseline_correction": (
        "Owner ruling 2026-11-09 (third, A): the one writer, called only by the owner-authorised, dry-run-by-default apply driver kept with its backup and plan off-repo (~/Documents/Claude/coaching-room-2026-11/writes_2026-11-09b/tools/apply_A.py); pinned by tests/test_baseline_corrections_and_families.py. Delete this entry when an in-repo caller lands."
    ),
    "lambdas/coach/repeat_family.py:plan_family": (
        "Owner ruling 2026-11-09 (third, B): the one writer, called only by the owner-authorised, dry-run-by-default apply driver kept with its backup and plan off-repo (~/Documents/Claude/coaching-room-2026-11/writes_2026-11-09b/tools/apply_B.py); pinned by tests/test_baseline_corrections_and_families.py. Delete this entry when an in-repo caller lands."
    ),
    "lambdas/coach/repeat_family.py:write_marker": (
        "Owner ruling 2026-11-09 (third, B): the one writer, called only by the owner-authorised, dry-run-by-default apply driver kept with its backup and plan off-repo (~/Documents/Claude/coaching-room-2026-11/writes_2026-11-09b/tools/apply_B.py); pinned by tests/test_baseline_corrections_and_families.py. Delete this entry when an in-repo caller lands."
    ),
    "lambdas/health/fulfillment_index.py:attach_resolution": (
        "The fulfillment index's PRIVATE method-1 resolution layer (journal-enrichment components). The owner ruling of 2026-11-03 "
        "took it off the public route (method 2) and kept the private calculation for authorized analysis; pinned by "
        "tests/test_fulfillment_index_1404.py. Delete this entry when an owner-only reader (MCP) calls it, or delete the function if the owner retires method 1."
    ),
    "lambdas/training/hevy_note_grammar.py:sets_today_clause": (
        "#5428 note grammar builder, fixture-tested in tests/test_hevy_note_lint_5428.py; lane A landed its own clause builder, `session_block.applied_clause` (the same `N sets today: …` text). "
        "Point that producer at this builder (the #5428 notes follow-up lane), then delete this entry."
    ),
    "lambdas/training/hevy_note_grammar.py:cardio_line1": (
        "#5428 note grammar builder, fixture-tested in tests/test_hevy_note_lint_5428.py; lane C landed its own line-1 composer in `cardio_note` (it shares the grammar's TALK_WORDS, CLOCK_PREFIX and AFTER_LINE). "
        "Point that producer at this builder (the #5428 notes follow-up lane), then delete this entry."
    ),
    "lambdas/training/cardio_menu.py:performed_movement_minutes": (
        "#5076's performed side of `movement_minutes` (the gym cardio minutes a performed day adds to the "
        "steps/movement goal, charter `steps.gym_cardio_minutes_count_toward_movement`), landed fixture-tested "
        "in tests/test_cardio_menu_dose_5076.py for the #5056 steps-floor lane to read. The first live caller "
        "is #5056; delete this entry when it lands."
    ),
    # Epic #5861 lane L4 (cardio on its own model, built behind the library switch and deliberately wired into no
    # live drafting path; fixture-tested in tests/test_cardio_model_5861.py). Each names its first live caller.
    "lambdas/training/cardio_model.py:conditioning_session": (
        "#5861 L4: the conditioning-day seam a 4+1 split needs (the audit: no conditioning-day prescription path "
        "existed). Deliberately not wired into live drafting; the first caller is the 4+1 day once the owner rules on "
        "the split; delete this entry when it lands."
    ),
    "lambdas/training/cardio_menu.py:place_week": (
        "#5076's week-whole reading of the cardio placement rule (`choose_kind` iterated over a week), the "
        "7-day placement proof in tests/test_cardio_menu_dose_5076.py. The draft path places one day at a "
        "time through `choose_kind`; the first live caller is a weekly plan surface (the #5073 tracker or the "
        "#5079 block retro); delete this entry when one lands."
    ),
    "lambdas/training/workout_identity.py:identity_totals": (
        "#4973's one-workout-identity resolver, landed fixture-tested and deliberately wired into no live "
        "reader: no Apple Watch workout exists in the store yet (#4968 configures the watch), and the one "
        "reader that already de-dups workouts in time (training/walking_volume.py, the #4068 rule) keeps "
        "its ruled partial-overlap arithmetic and is cross-checked against this resolver in "
        "tests/test_workout_identity_4973.py instead. The first live caller is #4973 box 1 (full Apple "
        "workout capture); delete this entry when it lands."
    ),
    "lambdas/training/workout_identity.py:public_projection": (
        "#4973's one-workout-identity resolver, landed fixture-tested and deliberately wired into no live "
        "reader: no Apple Watch workout exists in the store yet (#4968 configures the watch), and the one "
        "reader that already de-dups workouts in time (training/walking_volume.py, the #4068 rule) keeps "
        "its ruled partial-overlap arithmetic and is cross-checked against this resolver in "
        "tests/test_workout_identity_4973.py instead. The first live caller is #4973 box 1 (full Apple "
        "workout capture); delete this entry when it lands."
    ),
    # `workout_identity.resolve_workout_identities` was allowlisted here until its first live caller;
    # #5369 wired it into `training.zone2_minutes.counted_sessions`, so the entry is gone.
    # `ai_calls.call_training_coach_v2` was allowlisted here as one seat of the ADR-153 coach
    # family, kept until retiring the seat was a coaching-team decision. #5071 box 3 is that
    # decision: the wrapper is deleted and the entry with it.
    "lambdas/common/email_identity.py:is_verified_sender": (
        "the predicate half of #3568's sending-vocabulary registry, and the thing its gate "
        "asserts with. Runtime code consumes the registry's CONSTANTS (CHRONICLE_SENDER et al. "
        "are read by five senders and, at synth time, by email_stack/web_stack/role_policies_base); "
        "the FUNCTIONS exist so tests/test_email_sender_identity_3568.py can decide whether an "
        "arbitrary From address is on an SES-verified domain — which is the whole check. Deleting "
        "it does not shrink the surface, it moves the flag: with is_verified_sender gone, "
        "sender_domain becomes the unreferenced def (verified by removing it and re-running this "
        "test). Half of a live contract test, not a leftover."
    ),
    # `structured_output_config` was allowlisted here as half of #1385's contract test. #4276
    # gave it a production caller (ai/structured_json.py -> the coach quality gate's verdict
    # schema), so the scan no longer flags it and the entry is deleted.
    # `guarded_send_raw_email` was allowlisted here as an unreferenced member of a SAFETY
    # SET — kept deliberately so the next raw-email sender would find a sanctioned gate
    # waiting rather than reach for boto3. It had no caller from the day it was written.
    # #3741's recap card is that sender: the card is a MIME message with a PNG attachment,
    # so it must go through send_raw_email, and it goes through the guard. The entry is
    # deleted rather than reworded because the scan no longer flags the def at all — the
    # allowlist is for definitions nothing references, and something references it now.
    "lambdas/common/input_manifest.py:reset_run_manifests": (
        "test-support for a LIVE contract class. tests/test_input_manifest_contract_3049.py"
        "::TestChokepoint calls it to clear the per-run manifest cache between cases; "
        "without it the whole class errors at setup and DIL-025's chokepoint contract goes "
        "dark. Same misplacement as prompt_cache's helpers — it belongs on the test side "
        "rather than in ~104 bundles, and moving it is its own change."
    ),
    "lambdas/common/quarter_utils.py:quarter_key": (
        "the INVERSE half of a round-trip contract: tests/test_quarter_utils.py"
        "::test_quarter_bounds_round_trip asserts quarter_key(quarter_bounds(q)[0]) == q and "
        "that the exclusive end lands in the NEXT quarter. quarter_bounds IS live "
        "(lambdas/compute/coach_memoir_lambda.py), so deleting its inverse would leave the "
        "live function's boundary math asserted only against hand-typed dates."
    ),
    # `clears_floor` was allowlisted here as the #3085 gate's computation; #4778's
    # `decision_drift` now calls it, so the scan no longer flags it and its entry is gone.
    "lambdas/ai/prompt_cache.py:decision_drift": (
        "the COMPUTATION of a live gate, not a leftover (#4778). "
        "tests/test_prompt_cache_floor_derivation_4778.py runs it for every "
        "CACHING_DECISIONS caller under the env the CDK stack sets, and under a hypothetical "
        "5.5 move — deleting it deletes the only check that a caching decision still matches "
        "the floor of the model its caller RESOLVES to. Kept beside the register it reads "
        "(and beside clears_floor, its #3085 predecessor) rather than on the test side."
    ),
    "lambdas/common/subscriber_cadence.py:delivery_weekdays": (
        "the DERIVATION half of #3564's cadence contract, arriving with the merge of "
        "origin/main. tests/test_subscriber_cadence_promise_3564.py"
        "::test_promise_names_every_delivery_weekday_and_the_derived_count iterates it to "
        "assert the rendered promise names every day a subscriber can actually hear from "
        "the platform on — the exact disagreement #3564 was filed for. `promise_sentence` "
        "IS live (email_subscriber_lambda, subscriber_onboarding_lambda, "
        "qa_check_subscriber_promise); deleting the set the promise is checked AGAINST "
        "would leave the promise asserted only against itself."
    ),
    # ── #3609 box 2: the widened-scan batch (101 entries, dated 2026-09-19). ────────
    #
    # SCAN_PACKAGES went from 2 hand-typed packages (common, ai) to ~15 derived from
    # build_bundle.stage_tree()'s own output (ADR-146: the bundle stages the WHOLE
    # lambdas/ tree, so every package ships in every one of the ~104 zips, not just
    # its own handler's). Every entry below was found by that widen and is registered
    # (not deleted) in this structural PR — each states the actual evidence a repo-wide
    # grep found (a specific test, a comment-only mention, or nothing at all). The
    # ~19 entries reading "zero references ANYWHERE" are the strongest deletion
    # candidates; deleting them is a separate, scoped follow-up (named in the #3609 PR
    # body) rather than bundled into the guard-mechanism fix itself.
    "lambdas/coach/board_loader.py:build_panel_prompt": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/coach/board_loader.py:get_matthew_context": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/coach/board_loader.py:get_member_color": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/coach/coach_checkin.py:recent_checkins_block": (
        "#3609 box 2 widen: exercised by tests/test_coach_checkin_tools.py; named only in a COMMENT in lambdas/ai/platform_memory.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/coach/coach_corrections.py:stale_cycle_corrections": (
        "#3609 box 2 widen: exercised only by tests/test_coach_corrections.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/coach_register.py:compose_coach_prompt": (
        "#3609 box 2 widen: exercised by tests/test_coach_register_1390.py; named only in a COMMENT in scripts/v4_build_tone.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/coach/coach_register.py:extract_deterministic_slice": (
        "#3609 box 2 widen: exercised only by tests/test_coach_register_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/coach_register.py:is_register": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/coach/coach_sim_scoreboard.py:read_limitations": (
        "#3609 box 2 widen: exercised only by tests/test_coach_sim_scoreboard_2539.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/critics.py:with_notes_block": (
        "#3609 box 2 widen: exercised only by tests/test_plan_critics_3752.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/persona_registry.py:board_personas": (
        "#3609 box 2 widen: exercised only by tests/test_persona_registry.py (also named in docs/ADD_A_COACH.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/persona_registry.py:by_coach_config_key": (
        "#3609 box 2 widen: exercised only by tests/test_persona_registry.py (also named in docs/ADD_A_COACH.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/coach/spiral_breaker.py:is_suppressed": (
        "#3609 box 2 widen: exercised only by tests/test_spiral_breaker.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/compute/adaptive_mode_lambda.py:fetch_recent_dates": (
        "#3609 box 2 widen: exercised only by tests/test_adaptive_mode_behavior.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/content/journal_quotes.py:is_markable": (
        "#3609 box 2 widen: exercised only by tests/test_journal_quotes_1568.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/content/recap_deliver.py:caption_for": (
        "#3609 box 2 widen: exercised only by tests/test_recap_deliver_3747.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/emails/panelcast_ident.py:render_ident": (
        "#3609 box 2 widen: exercised only by tests/test_panelcast_ident.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/emails/panelcast_ident.py:render_outro": (
        "#3609 box 2 widen: exercised only by tests/test_panelcast_ident.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/emails/partner_email_lambda.py:weight_sentence": (
        "#3609 box 2 widen: exercised only by tests/test_partner_email_lambda.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/calibration_core.py:classify_calibration_rows": (
        "#3609 box 2 widen: exercised only by tests/test_calibration_core_parity.py (also named in oss/calibration-core/src/calibration_core.py); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/canonical_facts.py:numeric_facts": (
        "#3609 box 2 widen: exercised only by tests/test_canonical_facts.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/config_anchor_registry.py:anchors_for_treatment": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/experiment/eyeball_calibration.py:build_estimate_item": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:build_grade_item": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:estimate_from_photo": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:estimated_monthly_cost": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:grade_against_truth": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:list_estimates": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/experiment/eyeball_calibration.py:write_estimate": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/eyeball_calibration.py:write_grade": (
        "#3609 box 2 widen: exercised only by tests/test_eyeball_isolation_1390.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/methods_registry.py:get_registry": (
        "#3609 box 2 widen: exercised only by tests/test_methods_registry.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/methods_registry.py:get_stat": (
        "#3609 box 2 widen: exercised only by tests/test_conversation_enrichment_1577.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/methods_registry.py:verify_fingerprints": (
        "#3609 box 2 widen: exercised only by tests/test_methods_registry.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/experiment/phase_taxonomy.py:is_wipeable": (
        "#3609 box 2 widen: exercised by tests/test_phase_taxonomy.py; named only in a COMMENT in deploy/reconcile_provenance_2026_09.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/experiment/phase_taxonomy.py:never_touch": (
        "#3609 box 2 widen: exercised only by tests/test_mcp_tools_labs_behavior.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/health/adherence_calc.py:find_alias_candidates": (
        "#3609 box 2 widen: exercised by tests/test_adherence_calc.py; named only in a COMMENT in deploy/config_ownership_audit.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/health/sick_day_checker.py:write_sick_day": (
        "#3609 box 2 widen: exercised by tests/test_shared_modules.py; named only in a COMMENT in mcp/layer_status.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/health/vocal_metrics.py:vocal_metrics_state": (
        "#3609 box 2 widen: exercised only by tests/test_vocal_metrics.py (also named in docs/SCHEMA.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/ingestion_validator.py:list_supported_sources": (
        "#3609 box 2 widen: exercised only by tests/test_shared_modules.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/ingestion_validator.py:validate_and_write": (
        "#3609 box 2 widen: exercised by tests/test_ddb_patterns.py; named only in a COMMENT in lambdas/compute/daily_metrics_compute_lambda.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/ingestion/source_registry.py:day_key_frame_consequence_for": (
        "#3609 box 2 widen: exercised only by tests/test_ingestion_day_key_derivation_3666.py (also named in docs/audits/TD-19_DATE_PARTITION_AUDIT.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/source_registry.py:manual_hae_datatype_keys": (
        "#3609 box 2 widen: exercised only by tests/test_manual_source_reliability_746.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/source_registry.py:manual_method_source_ids": (
        "#3609 box 2 widen: exercised by tests/test_source_registry_coverage_3669.py; named only in a COMMENT in lambdas/ingestion/source_registry_closed_social.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/ingestion/source_registry.py:oauth_digest_only_source_ids": (
        "#3609 box 2 widen: exercised by tests/test_oauth_alarm_coverage.py; named only in a COMMENT in cdk/stacks/monitoring_stack.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/ingestion/source_registry.py:provider_reconcile_source_ids": (
        "#3609 box 2 widen: named in docs/DECISIONS.md. No production caller found; registered pending owner triage."
    ),
    "lambdas/ingestion/source_registry.py:qa_required_oauth_source_ids": (
        "#3609 box 2 widen: exercised only by tests/test_oauth_alarm_coverage.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/source_registry.py:retired_source_ids": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/ingestion/source_registry.py:unregistered_source_partitions": (
        "#3609 box 2 widen: exercised only by tests/test_source_registry_coverage_3669.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/ingestion/source_registry.py:utc_day_key_source_ids": (
        "#3609 box 2 widen: exercised by tests/test_freshness_age_frame_3257.py; named only in a COMMENT in lambdas/ingestion/whoop_lambda.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/ingestion/strava_population.py:is_decided": (
        "#3609 box 2 widen: exercised only by tests/test_strava_population.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/intelligence/intelligence_common.py:complete_action": (
        "#3609 box 2 widen: exercised only by tests/test_intelligence_common_behavior.py (also named in docs/MCP_TOOL_AUDIT.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/intelligence/intelligence_common.py:compute_credibility": (
        "#3609 box 2 widen: exercised by tests/test_coach_intelligence.py; named only in a COMMENT in lambdas/experiment/calibration_core.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/intelligence/intelligence_common.py:get_action_history": (
        "#3609 box 2 widen: exercised only by tests/test_intelligence_common_behavior.py (also named in docs/archive/intelligence-layer/INTELLIGENCE_LAYER_V2_SPEC.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/intelligence/intelligence_common.py:get_open_actions": (
        "#3609 box 2 widen: exercised only by tests/test_intelligence_common_behavior.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/intelligence/intelligence_common.py:update_prediction_status": (
        "#3609 box 2 widen: exercised only by tests/test_intelligence_common_behavior.py (also named in docs/CHANGELOG.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/operational/continuity_watch.py:liveness_role": (
        "#3609 box 2 widen: exercised only by tests/test_continuity_watch_1400.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/operational/continuity_watch.py:watched_sources": (
        "#3609 box 2 widen: exercised only by tests/test_continuity_watch_1400.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/operational/reader_truth_qa.py:check_midword_truncation": (
        "#3609 box 2 widen: exercised only by tests/test_reader_truth_qa.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/operational/reader_truth_qa.py:check_vitals_freshness": (
        "#3609 box 2 widen: exercised only by tests/test_reader_truth_qa.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/broadcast_sensitivity_gate.py:cleared_filter_expression": (
        "#3609 box 2 widen: exercised by tests/test_broadcast_sensitivity_gate_1673.py; named only in a COMMENT in lambdas/web/site_api_social.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/privacy/broadcast_sensitivity_gate.py:filter_cleared": (
        "#3609 box 2 widen: exercised by tests/test_broadcast_sensitivity_gate_1673.py; named only in a COMMENT in lambdas/web/site_api_social.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/privacy/broadcast_sensitivity_gate.py:held_filter_expression": (
        "#3609 box 2 widen: exercised only by tests/test_broadcast_sensitivity_gate_1673.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/broadcast_sensitivity_gate.py:is_held": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/privacy/broadcast_sensitivity_gate.py:review_record": (
        "#3609 box 2 widen: exercised only by tests/test_broadcast_sensitivity_gate_1673.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/content_filter_channel.py:last_channel_errors": (
        "#3609 box 2 widen: exercised only by tests/test_content_filter_channel_errors_2655.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/training/training_charter.py:reset_cache": (
        "The charter loader's cache reset (#5068, ADR-164) — the same shape as content_filter_channel.reset_cache "
        "above: called by tests/test_training_charter_loader_5068.py between channel fixtures (env -> local -> S3) and "
        "by nothing live on purpose; the 15-min TTL is the production reset. Mirrors the content-filter precedent."
    ),
    "lambdas/privacy/content_filter_channel.py:reset_cache": (
        "#3609 box 2 widen: exercised by tests/test_between_chronicle_scrub_2654.py; named only in a COMMENT in lambdas/privacy/privacy_guard.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/privacy/diary_claims.py:is_gradable_record": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/privacy/diary_publish.py:engagement_by_entry": (
        "#3609 box 2 widen: exercised only by tests/test_diary_publish_1845.py (also named in docs/SCHEMA.md); no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/diary_publish.py:format_publish_log_row": (
        "#3609 box 2 widen: exercised only by tests/test_diary_publish_1845.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/field_tiers.py:source_tier_of": (
        "#3609 box 2 widen: exercised only by tests/test_privacy_tier_wiring_2803.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/privacy_guard.py:reset_vocabulary_cache": (
        "#3609 box 2 widen: exercised only by tests/test_between_chronicle_scrub_2654.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/social_consent.py:is_reactable": (
        "#3609 box 2 widen: exercised only by tests/test_social_coach_reaction_1675.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/social_provenance.py:filter_human": (
        "#3609 box 2 widen: exercised only by tests/test_social_provenance_1670.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/privacy/social_provenance.py:human_origin_filter_expression": (
        "#3609 box 2 widen: exercised by tests/test_social_provenance_1670.py; named only in a COMMENT in lambdas/privacy/broadcast_sensitivity_gate.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/reading/horizons_calibration.py:is_publishable_reaction": (
        "#3609 box 2 widen: exercised by tests/test_horizons_calibration_1708.py; named only in a COMMENT in lambdas/web/site_api_reading.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/reading/reading_store.py:current_horizon_pick": (
        "#3609 box 2 widen: exercised only by tests/test_horizons.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/reading/reading_store.py:get_note": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/exercise_history.py:load_recent_history": (
        "a deliberate backward-compat shim, not a leftover — landed WITH the split it "
        "postdates (#3700, merged into this branch): load_history_indexes() now returns a "
        "(weighted, cardio) TUPLE so a cardio ride's duration-bearing sets no longer vanish "
        "from the weighted index's reps>0 filter; load_recent_history()'s own docstring says "
        "why it still exists — 'kept as the public name every existing caller and test "
        "already uses, with an unchanged return shape ON PURPOSE... the load-floor machinery "
        "(routine_generator.band_matched_best) can never start counting zero-weight cycling "
        "blocks among a movement's sessions.' tests/test_cardio_progression_3700.py's own "
        "test_load_recent_history_still_returns_the_weighted_index_alone pins the exact "
        "contract with a mutation control (return the tuple instead -> reds). The one "
        "PRODUCTION caller migrated to load_history_indexes() directly in the same PR "
        "(routine_generator.py), which is why the AST+string scan finds it live only in "
        "tests — deleting it would break the compatibility promise the docstring makes, not "
        "clean up dead code."
    ),
    "lambdas/training/hevy_common.py:fetch_events_since": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/hevy_common.py:ingest_workout_by_id": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/hevy_common.py:load_cursor": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/hevy_common.py:save_cursor": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/hevy_write_client.py:get_workout_events": (
        "#3609 box 2 widen: exercised only by tests/test_hevy_write_client.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/training/routine_repo.py:get_version": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/training/routine_repo.py:lookup_hevy_id": (
        "#3609 box 2 widen: exercised only by tests/test_routine_repo.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/card_engine.py:draw_uncertainty": (
        "#3609 box 2 widen: exercised by tests/test_card_engine.py; named only in a COMMENT in scripts/doc_facts_og.py (not an actual call — the AST scan correctly ignores prose mentions, same caveat as hard_stopped above). No production caller found; registered pending owner triage."
    ),
    "lambdas/web/card_engine.py:registered_types": (
        "#3609 box 2 widen: exercised only by tests/test_card_engine.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/fingerprint.py:fingerprint_svg": (
        "#3609 box 2 widen: exercised only by tests/test_fingerprint.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/recap_canvas.py:render_card": (
        "#3609 box 2 widen: exercised only by tests/test_recap_render_3744.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/recap_charts.py:draw_kv_row": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
    "lambdas/web/recap_templates.py:all_strings": (
        "#3609 box 2 widen: exercised only by tests/test_recap_templates_3745.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/recap_templates.py:copy_for": (
        "#3609 box 2 widen: exercised only by tests/test_recap_render_3744.py; no production caller found on the live surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + live tests/ harnesses) as of 2026-09-19. Registered pending owner triage (wire it in or retire it with its test) rather than deleted in this structural PR."
    ),
    "lambdas/web/site_api_common.py:get_request_route": (
        "#3609 box 2 widen (SCAN_PACKAGES now derives from build_bundle.stage_tree()'s own output, not a common/ai-only literal): zero references ANYWHERE in the repo for this def — not a test, not a doc, not even a comment. The strongest deletion candidate this widen surfaced; registered rather than deleted so the package-list fix stays a structural change and a follow-up owns the delete decision by name."
    ),
}


def _py_files(rel_dir: str, repo: pathlib.Path = _REPO):
    """#5273: walked through `scripts/repo_walk.py`. LIVE_DIRS includes `cdk/`, and
    `cdk/_*_staging` holds (possibly stale) byte copies of `lambdas/` — a caller deleted
    from the source but still in a staging copy kept a dead def "live" on any machine that
    had run a deploy. `repo` is the planted-copy seam."""
    yield from repo_walk.rglob(repo / rel_dir, "*.py", repo=repo, skip_dirs={"node_modules"})


def _live_surface() -> list[pathlib.Path]:
    """Every file whose reference to a shared def counts as a live use. tests/test_*.py
    is excluded on purpose; the tests/ HARNESSES are included because CI runs them."""
    files: list[pathlib.Path] = []
    for rel in LIVE_DIRS:
        files += list(_py_files(rel))
    files += [p for p in _py_files("tests") if not p.name.startswith("test_")]
    files += list(_py_files("qa"))  # #4270: the QA harnesses moved out of tests/
    return files


def _public_top_level_defs() -> dict[str, tuple[str, int, int]]:
    """ "<module rel path>:<name>" -> (rel, first line, last line)."""
    out: dict[str, tuple[str, int, int]] = {}
    for rel_dir in SCAN_PACKAGES:
        for path in _py_files(rel_dir):
            rel = str(path.relative_to(_REPO))
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                    out[f"{rel}:{node.name}"] = (rel, node.lineno, node.end_lineno or node.lineno)
    return out


def _referenced_names(path: pathlib.Path) -> set[str]:
    """Every name this file references — AST loads/attributes/imports, PLUS string
    literals (getattr dispatch).

    A `def` statement is NOT a reference (ast.FunctionDef carries its name as a plain
    string, not a Name node), so a function is never kept alive by its own definition.
    An intra-module CALL is: if `run_or_fallback` calls `submit_batch`, submit_batch is
    referenced. That under-reports a wholly-dead cluster and never over-reports, which
    is the right direction for a guard whose remedy is deletion.
    """
    src = path.read_text(encoding="utf-8", errors="replace")
    refs: set[str] = set()
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError:
        return refs
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            refs.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            refs.add(node.value)  # getattr(mod, "name") / a dispatch table key
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                refs.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                refs.add(alias.name.split(".")[0])
    return refs


def scan_dead_shared_defs() -> dict[str, str]:
    """ "<module>:<name>" -> a human-readable size, for every unreferenced public def."""
    defs = _public_top_level_defs()
    wanted = {key.split(":", 1)[1] for key in defs}
    referenced: set[str] = set()
    for path in _live_surface():
        referenced |= _referenced_names(path) & wanted
    return {
        key: f"{end - start + 1} lines at {rel}:{start}"
        for key, (rel, start, end) in defs.items()
        if key.split(":", 1)[1] not in referenced
    }


def test_no_dead_public_def_ships_in_every_bundle():
    """A public def in lambdas/common or lambdas/ai that nothing outside its own unit
    test calls is dead weight in ~104 bundles — delete it, or register a caller."""
    dead = scan_dead_shared_defs()
    unregistered = {k: v for k, v in dead.items() if k not in ALLOWED_UNREFERENCED_SHARED_DEFS}
    assert not unregistered, (
        "Public def(s) in the every-bundle packages with no reference anywhere on the live\n"
        "surface (lambdas/ mcp/ deploy/ scripts/ cdk/ + the tests/ harnesses). Under the\n"
        "one-bundle rule these ship in ~104 Lambda zips and read as API. Delete them (with\n"
        "their unit tests), or add an entry to ALLOWED_UNREFERENCED_SHARED_DEFS naming what\n"
        "calls them:\n" + "\n".join(f"  {k}  ({v})" for k, v in sorted(unregistered.items()))
    )


def test_the_allowlist_has_no_dead_entries():
    dead = scan_dead_shared_defs()
    stale = sorted(k for k in ALLOWED_UNREFERENCED_SHARED_DEFS if k not in dead)
    assert not stale, f"ALLOWED_UNREFERENCED_SHARED_DEFS lists entr(ies) the scan no longer flags; delete them: {stale}"


def test_the_scan_counts_a_string_dispatch_as_a_reference():
    """The caveat that makes this guard safe to act on. ``qa/visual_ai_qa.py`` reaches
    ``bedrock_client.attributed_to`` through ``getattr(bedrock, "attributed_to", None)``.
    An AST-only scan reports it dead; deleting it breaks the visual-QA gate. Pin the
    live specimen, not a synthetic one — a synthetic proves the code path, this proves
    the repo still contains the hazard the code path exists for."""
    harness = _REPO / "qa" / "visual_ai_qa.py"
    assert (
        'getattr(bedrock, "attributed_to"' in harness.read_text()
    ), "the live string-dispatch specimen moved; re-verify this guard's string-literal branch against its replacement"
    assert "lambdas/ai/bedrock_client.py:attributed_to" not in scan_dead_shared_defs()


def test_the_scan_ignores_a_mention_in_a_COMMENT():
    """The inverse caveat. A grep-based scan counts prose. ``hard_stopped`` was named
    only in a sentence in scripts/gate_census_enforcement.py, which is why a text scan
    called it live while it had no caller at all."""
    src = "# hard_stopped is mentioned here in prose only\nx = 1\n"
    tree_refs = _referenced_names_from_source(src)
    assert "hard_stopped" not in tree_refs


def _referenced_names_from_source(src: str) -> set[str]:
    refs: set[str] = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Name):
            refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            refs.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            refs.add(node.value)
    return refs


# ─────────────────────────────────────────────────────────────────────────────
# The second half of #3538: no module may FORK a common.* symbol behind ImportError.
#
# Seven modules carried `try: from common.numeric import floats_to_decimal / except
# ImportError: def floats_to_decimal(obj): ...`. Under the one-bundle rule the import
# ALWAYS resolves, so the fallback is unreachable — and it had silently diverged from
# the canonical implementation, which since #1656 maps NaN/Inf to None. If the import
# path ever did break, six of the seven would have written NaN into DynamoDB instead of
# raising. A fork that cannot run is not a safety net; it is a second definition nobody
# tests and nobody updates.


def _import_error_redefinitions() -> dict[str, list[str]]:
    """ "<rel path>" -> the names re-defined inside an `except ImportError:` handler
    whose matching `try:` imported them from a `common.*` module."""
    found: dict[str, list[str]] = {}
    for rel_dir in ("lambdas", "mcp"):
        for path in _py_files(rel_dir):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Try):
                    continue
                imported = {
                    alias.asname or alias.name
                    for stmt in node.body
                    if isinstance(stmt, ast.ImportFrom) and (stmt.module or "").split(".")[0] == "common"
                    for alias in stmt.names
                }
                if not imported:
                    continue
                for handler in node.handlers:
                    names = {n.id for n in ast.walk(handler.type) if isinstance(n, ast.Name)} if handler.type else set()
                    if "ImportError" not in names and "ModuleNotFoundError" not in names:
                        continue
                    for sub in ast.walk(handler):
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name in imported:
                            found.setdefault(str(path.relative_to(_REPO)), []).append(sub.name)
    return found


def test_no_module_forks_a_common_symbol_behind_an_import_error():
    """A `common.*` symbol has exactly one definition. See the block comment above."""
    forks = _import_error_redefinitions()
    assert not forks, (
        "Module(s) re-define a `common.*` symbol inside `except ImportError:`. The\n"
        "one-bundle rule (#781) means that import always resolves, so the fork is dead —\n"
        "and it drifts: the seven floats_to_decimal forks removed at #3538 had all lost\n"
        "the canonical NaN/Inf -> None branch, so if the import path ever DID break they\n"
        "would have written NaN to DynamoDB rather than failed. Import it, and let a\n"
        "broken import break loudly:\n" + "\n".join(f"  {rel}: {', '.join(names)}" for rel, names in sorted(forks.items()))
    )


def test_the_import_error_fork_scan_fires_on_the_shape_it_removed(tmp_path):
    """Mutation proof against a scanner that silently matches nothing — in the exact
    shape the seven removed forks had, TYPE_CHECKING guard and all."""
    import ast as _ast

    forked = (
        "from typing import TYPE_CHECKING\n"
        "try:\n"
        "    from common.numeric import floats_to_decimal  # noqa: F401\n"
        "except ImportError:\n"
        "    if not TYPE_CHECKING:\n"
        "\n"
        "        def floats_to_decimal(obj):\n"
        "            return obj\n"
    )
    tree = _ast.parse(forked)
    hits = []
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Try):
            imported = {
                a.name for s in node.body if isinstance(s, _ast.ImportFrom) and (s.module or "").split(".")[0] == "common" for a in s.names
            }
            for h in node.handlers:
                for sub in _ast.walk(h):
                    if isinstance(sub, _ast.FunctionDef) and sub.name in imported:
                        hits.append(sub.name)
    assert hits == ["floats_to_decimal"], "the detection shape itself must match the removed fork"

    # ...and the prescribed replacement — a bare import — must not be flagged.
    plain = _ast.parse("from common.numeric import floats_to_decimal\n")
    assert not [n for n in _ast.walk(plain) if isinstance(n, _ast.Try)]


# premerge-gate: 3538: AST + string-literal sweep of lambdas/common + lambdas/ai. Verdict is pure repo shape — a public def landing in the every-bundle packages with no caller must red BEFORE the merge, because after it the dead code is already riding ~104 Lambda zips and reads as API to the next reader.
