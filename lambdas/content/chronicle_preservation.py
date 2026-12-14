"""content/chronicle_preservation.py — what the writer saw, and the original kept before a regeneration (#6664).

Owner decisions 2026-12-13 ("Original article preservation"): record the original generation's source fingerprint, the
relevant source identifiers, the model ids and the quality findings, keep that metadata private, and keep append-only
historical editions so a regeneration never silently overwrites the only original. A failure to preserve the original
must prevent the destructive write. No new content-management system: this module adds one private row attribute and
one sibling record per replaced edition, inside the chronicle partition the generator already writes.

TWO THINGS LIVE HERE

1. GENERATION PROVENANCE — ``PROVENANCE_ATTR`` on the installment row, a JSON string written in the same put as the row:
   ``source_fingerprint`` (SHA-256 over the CANONICAL serialisation of the dossier/data the writer was handed: sorted keys,
   numbers normalised so ``Decimal("1.50")``, ``1.5`` and ``Decimal("1.5")`` hash alike; stored key order never reaches
   the hash), ``sources`` (the window, a digest and a record count per input section, the per-source export watermarks —
   dates only, never a reading), ``models`` (the model id each call site passes, resolved through the one resolver),
   ``prompts`` (a content hash of the prompt/rubric text the calls carry — there is no prompt version, so the hash is
   the version) and ``quality`` (the checks that today exist only in logs: AI-3 warnings, residual grounding findings,
   envelope schema errors). Private: TIER_INTERNAL in ``privacy.field_tiers``; no public route, publisher or email
   reads it (tests/test_chronicle_original_preservation_6664.py).

2. PRIOR EDITIONS — before any write replaces an existing ``DATE#`` row, the whole existing item is copied, verbatim, as
   the ``preserved_item`` map of a sibling record ``PRIOR_EDITION#<date>#<generated_at>#<sha16>`` in the same partition
   (content-addressed: written once under ``attribute_not_exists(sk)``, then read back and compared by its canonical
   SHA-256). Only then is the new row written, conditionally on the row still being the one that was copied; the new
   row's ``revisions`` list carries the old records plus one ``{at, reason, backup_ref, fields, prior_status,
   prior_generated_at}`` pointing at the copy. If the copy cannot be written or does not read back equal,
   ``PreservationFailed`` is raised and nothing is written over the row.

   WHY A SIBLING RECORD. A desk-written row measured ~120-128 KB on the live table (2026-12-13); a copy inside the
   row's own ``revisions`` list would cross DynamoDB's 400 KB item limit by the second regeneration. The revision tool's
   S3 backup prefix is not writable by the generator's role, and widening it is an IAM change. The sibling sk sorts
   after ``DATE#`` and every reader of installments keys on ``DATE#`` (begins_with / BETWEEN), so it lists nowhere; the
   copy is nested one level down, so a restart tagger that stamps top-level ``phase``/``tombstone`` never edits it.

3. THE EVIDENCE PACK — owner decision 2026-12-14 ("Chronicle evidence packs: approved"): the fingerprint above proves
   WHICH input an edition was written from; it cannot give the input back. So the input itself is kept, once, as a
   sibling record ``EVIDENCE#<week end>#<sha16>``: for a desk week the canonical JSON of the dossier the writer was
   handed (its SHA-256 IS ``source_fingerprint.sha256``), for a legacy week the exact user message that was sent (its
   SHA-256 IS ``prompts.user_message``). Content-addressed and written under ``attribute_not_exists(sk)``: a
   regeneration from a changed input writes a second record beside the first and never replaces it; a re-run from the
   same input finds its record already kept. The row carries ``evidence_ref`` (where the pack is, its hash and size,
   or why it was not kept), and a prior edition's copy carries its own, so each edition points at what IT saw.

   WHAT IS IN IT. Only what the writer was already given: weekly aggregates, per-day figures, the plan, the roster and
   the watermarks (a desk dossier measured ~21 KB canonical on 2026-12-14). The journal never enters either writer's
   input, so it is not here; previous installments are their own rows and are not copied. Nothing is fetched for it.

   NEVER A HELD WEEK. A pack that cannot be written, does not read back equal, or is over ``MAX_EVIDENCE_BYTES`` is
   logged and the row is written with ``evidence_ref.stored = false`` — the installment is the record that must not
   be lost. Same partition, same role, same weekly table export as the row: no new store and no IAM change.

Pure functions except ``preserve_prior_edition`` and ``keep_evidence`` (which take the table). No text is constructed here.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

SCHEMA = "chronicle-provenance/v1"
CANONICAL = "json/sorted-keys/numbers-normalised/v1"
PROVENANCE_ATTR = "generation_provenance_json"
PRIOR_EDITION_PREFIX = "PRIOR_EDITION#"
PRIOR_EDITION_SOURCE = "chronicle_prior_edition"
PRESERVED_ITEM_ATTR = "preserved_item"
REVISIONS_ATTR = "revisions"
DIGEST_CHARS = 16  # per-section digests: enough to tell a changed input, short enough to keep the row small
MAX_FINDINGS = 50  # a pathological run's finding list must not push the row toward the item limit
MAX_FINDING_CHARS = 400
EVIDENCE_PREFIX = "EVIDENCE#"
EVIDENCE_SOURCE = "chronicle_evidence"
EVIDENCE_SCHEMA = "chronicle-evidence/v1"
EVIDENCE_ATTR = "evidence_json"  # the pack's text: canonical JSON (desk) or the user message as sent (legacy)
EVIDENCE_REF_ATTR = "evidence_ref"  # on the installment row: where its pack is, or why there is none
KIND_DESK = "desk_dossier"
KIND_LEGACY = "legacy_user_message"
KIND_LEGACY_REBUILT = "legacy_user_message_rebuilt"  # the week's text came from the raw cache; this run rebuilt the message
MAX_EVIDENCE_BYTES = 250_000  # DynamoDB's item limit is 400 KB; a pack that large is a defect to look at, not to store


class PreservationFailed(Exception):
    """The existing edition could not be kept. Nothing was written over it."""


# ── canonical form ──────────────────────────────────────────────────────────────────────


def _num(v: Any) -> Any:
    """One number, one form: integral values as int, the rest as the float the decimal digits name. NaN/inf as text."""
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v))
    except (InvalidOperation, ValueError):
        return str(v)
    if not d.is_finite():
        return str(d)
    if d == d.to_integral_value():
        return int(d)
    return float(d.normalize())


def canonical(v: Any) -> Any:
    """``v`` as plain JSON values whose serialisation does not depend on key order, Decimal vs float, tuple vs list or
    set order. Unknown types fall to ``str`` (a datetime, a date)."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, (float, Decimal)):
        return _num(v)
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if hasattr(v, "value") and isinstance(getattr(v, "value"), (bytes, bytearray)):  # boto3 Binary
        return bytes(v.value).hex()
    if isinstance(v, Mapping):
        return {str(k): canonical(x) for k, x in v.items()}
    if isinstance(v, (set, frozenset)):
        return sorted((canonical(x) for x in v), key=lambda x: json.dumps(x, sort_keys=True, default=str))
    if isinstance(v, (list, tuple)):
        return [canonical(x) for x in v]
    return str(v)


def canonical_json(v: Any) -> str:
    return json.dumps(canonical(v), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(v: Any) -> str:
    """SHA-256 of the canonical serialisation."""
    return hashlib.sha256(canonical_json(v).encode("utf-8")).hexdigest()


def text_sha(text: Optional[str]) -> Optional[str]:
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if isinstance(text, str) and text else None


# ── provenance ──────────────────────────────────────────────────────────────────────────


def _records(v: Any) -> Optional[int]:
    return len(v) if isinstance(v, (list, tuple, dict, set, frozenset)) else None


def source_record(inputs: Mapping[str, Any], *, window: Any = None, extra: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """What fed the writer, without a single value: the fingerprint of the whole input, and per section a digest and a
    record count. ``export_watermarks`` (the desk dossier's per-source landing dates) is kept as dates so a later backfill
    is visible as a moved watermark. ``extra`` sections (the ledger read, the previous posts) are digested only."""
    sections = {
        str(k): {"sha256": fingerprint(v)[:DIGEST_CHARS], **({"records": _records(v)} if _records(v) is not None else {})}
        for k, v in sorted(inputs.items(), key=lambda kv: str(kv[0]))
    }
    out: Dict[str, Any] = {
        "source_fingerprint": {"sha256": fingerprint(inputs), "canonical": CANONICAL},
        "window": canonical(window) if window is not None else None,
        "sections": sections,
    }
    wm = inputs.get("export_watermarks")
    if isinstance(wm, Mapping):
        out["export_watermarks"] = {
            str(s): {k: w.get(k) for k in ("kind", "last_covered_date", "last_batch_landed") if isinstance(w, Mapping) and w.get(k)}
            for s, w in sorted(wm.items(), key=lambda kv: str(kv[0]))
        }
    if extra:
        out["context"] = {str(k): fingerprint(v)[:DIGEST_CHARS] for k, v in sorted(extra.items(), key=lambda kv: str(kv[0]))}
    return out


def resolved(model_name: Optional[str]) -> Optional[str]:
    """The Bedrock id the one resolver maps a call site's model name to (the name itself if it cannot be resolved)."""
    if not model_name:
        return None
    try:
        from ai import bedrock_client

        return bedrock_client.resolve_model_id(model_name)
    except Exception:  # noqa: BLE001 — provenance records what it can; an unresolvable name is still a name
        return str(model_name)


def desk_models(editor: Optional[Mapping[str, Any]] = None) -> Dict[str, Optional[str]]:
    """The model each Story Desk call site passes: the module attributes the calls read, at the time of the run."""
    from content import story_desk, story_writers

    return {
        "desk": resolved(getattr(story_desk, "DESK_MODEL", None)),
        "writer": resolved(getattr(story_writers, "WRITER_MODEL", None)),  # the post and the episode
        "fact_read": resolved(getattr(story_writers, "FACT_MODEL", None)),
        # the editor's own record names the model it ran on; None when STORY_EDITOR is off
        "editor": resolved((editor or {}).get("model")) if editor else None,
    }


def desk_prompts() -> Dict[str, Optional[str]]:
    """A content hash per prompt/rubric text the desk's calls carry (none of them is versioned; the hash is the version)."""
    from content import story_craft, story_desk, story_writers

    try:
        from content import story_editor

        editor_brief = getattr(story_editor, "EDITOR_BRIEF", None)
    except Exception:  # noqa: BLE001
        editor_brief = None
    return {
        "desk_rubric": text_sha(getattr(story_desk, "RUBRIC", None)),
        "writer_voice": text_sha(getattr(story_writers, "ELENA_VOICE", None)),
        "season_brief": text_sha(getattr(story_writers, "SEASON_BRIEF", None)),
        "chronicle_brief": text_sha(getattr(story_craft, "CHRONICLE_BRIEF", None)),
        "episode_voice": text_sha(getattr(story_writers, "EPISODE_VOICE", None)),
        "fact_rubric": text_sha(getattr(story_writers, "FACT_RUBRIC", None)),
        "editor_brief": text_sha(editor_brief),
    }


def _clip(items: Iterable[Any]) -> List[str]:
    return [str(f)[:MAX_FINDING_CHARS] for f in list(items or [])[:MAX_FINDINGS]]


def quality_record(quality: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """The quality checks' findings as lists of strings (bounded), flags as they are."""
    out: Dict[str, Any] = {}
    for k, v in sorted((quality or {}).items()):
        if isinstance(v, (list, tuple, set)):
            out[k] = _clip(v)
        elif isinstance(v, (bool, int)) or v is None:
            out[k] = v
        else:
            out[k] = str(v)[:MAX_FINDING_CHARS]
    return out


def build(
    *,
    writer: str,
    sources: Mapping[str, Any],
    models: Mapping[str, Optional[str]],
    prompts: Mapping[str, Optional[str]],
    quality: Optional[Mapping[str, Any]] = None,
    generated_at: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "writer": writer,
        "recorded_at": generated_at or datetime.now(timezone.utc).isoformat(),
        **dict(sources),
        "models": dict(models),
        "prompts": dict(prompts),
        "quality": quality_record(quality),
    }


def generation_provenance(
    desk: Optional[Mapping[str, Any]],
    data: Optional[Mapping[str, Any]],
    elena_prompt: Optional[str],
    user_message: Optional[str],
    archive_text: Optional[str],
    quality: Optional[Mapping[str, Any]],
    *,
    reused_cache: bool = False,
    margaret_model: Optional[str] = None,
    log=print,
) -> Optional[Dict[str, Any]]:
    """The provenance record for one edition. The desk path fingerprints the dossier the desk's writer was handed
    (``desk["source_record"]``, computed in story_pipeline.live_week); the legacy path fingerprints the gathered data its
    packet was built from and hashes the exact system prompt and user message it sent. Models are the ones each call
    site passes: the legacy writer's ``call_anthropic_api`` default (``retry_utils.AI_MODEL``) and the red-pen pass's
    ``margaret_model``. None (and a log line) when the record cannot be built — never a held week."""
    try:
        if desk:
            return build(
                writer="story_desk",
                sources=desk.get("source_record") or {},
                models=desk_models(desk.get("editor")),
                prompts=desk_prompts(),
                quality=quality,
            )
        from common import retry_utils

        sources = source_record({k: v for k, v in (data or {}).items() if k != "dates"}, window=(data or {}).get("dates"))
        return build(
            # a reused cache text was written by an earlier run of this same week; its models are this deploy's routes
            writer="legacy_cached_text" if reused_cache else "legacy",
            sources=sources,
            models={"writer": resolved(getattr(retry_utils, "AI_MODEL", None)), "margaret_editor": resolved(margaret_model)},
            prompts={"system": text_sha(elena_prompt), "user_message": text_sha(user_message), "archive": text_sha(archive_text)},
            quality=quality,
        )
    except Exception as e:  # noqa: BLE001 — provenance is a record, never a reason to lose the week
        log(f"[#6664] generation provenance could not be built (row written without it): {type(e).__name__}: {e}")
        return None


def row_attributes(provenance: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """The attribute(s) a row write adds for ``provenance`` — ``{}`` when there is none to record."""
    if not provenance:
        return {}
    return {PROVENANCE_ATTR: json.dumps(canonical(provenance), sort_keys=True, ensure_ascii=False)}


# ── the evidence pack ───────────────────────────────────────────────────────────────────


def dossier_evidence(dossier: Any) -> Dict[str, str]:
    """The desk week's pack: the dossier in the same canonical form ``fingerprint`` hashes, so the pack's SHA-256 is the
    row's ``source_fingerprint.sha256`` and anyone holding both can prove the one is the other."""
    return {"kind": KIND_DESK, "encoding": CANONICAL, "text": canonical_json(dossier)}


def evidence_pack(
    desk: Optional[Mapping[str, Any]], user_message: Optional[str], *, reused_cache: bool = False, log=print
) -> Optional[Dict[str, str]]:
    """What this edition's writer was handed, ready to keep — None (and a log line) when there is nothing to keep."""
    try:
        if desk:
            pack = desk.get("evidence")
            if isinstance(pack, Mapping) and isinstance(pack.get("text"), str) and pack["text"]:
                return {
                    "kind": str(pack.get("kind") or KIND_DESK),
                    "encoding": str(pack.get("encoding") or CANONICAL),
                    "text": pack["text"],
                }
            log("[#6664] the desk returned no evidence pack — the row will say none was kept")
            return None
        if isinstance(user_message, str) and user_message:
            return {"kind": KIND_LEGACY_REBUILT if reused_cache else KIND_LEGACY, "encoding": "text/utf-8", "text": user_message}
        return None
    except Exception as e:  # noqa: BLE001 — the pack is a record, never a reason to lose the week
        log(f"[#6664] evidence pack could not be assembled (row written without it): {type(e).__name__}: {e}")
        return None


def evidence_sk(date_str: str, sha256: str) -> str:
    """Content-addressed: one record per (week, input). A changed input is a new record beside the old one."""
    return f"{EVIDENCE_PREFIX}{date_str}#{sha256[:DIGEST_CHARS]}"


def keep_evidence(
    table: Any,
    pk: str,
    date_str: str,
    pack: Optional[Mapping[str, str]],
    *,
    week_number: Any = None,
    now: Optional[str] = None,
    log=print,
) -> Optional[Dict[str, Any]]:
    """Write ``pack`` once beside the installment and prove it reads back equal. Returns the reference the row carries
    (``stored`` true with the record's sk, or false with the reason) — None only when there was no pack. Never raises:
    an installment is written whether or not its evidence could be kept."""
    if not pack:
        return None
    ref: Dict[str, Any] = {"stored": False, "kind": str(pack.get("kind") or "")}
    try:
        text = pack["text"]
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        size = len(text.encode("utf-8"))
        ref.update(sha256=digest, bytes=size)
        if size > MAX_EVIDENCE_BYTES:
            ref["reason"] = f"over the {MAX_EVIDENCE_BYTES}-byte limit"
            log(f"[#6664] evidence pack for {date_str} NOT kept: {size} bytes is {ref['reason']}")
            return ref
        sk = evidence_sk(date_str, digest)
        item: Dict[str, Any] = {
            "pk": pk,
            "sk": sk,
            "source": EVIDENCE_SOURCE,
            "schema": EVIDENCE_SCHEMA,
            "evidence_of_sk": f"DATE#{date_str}",
            "week_end": date_str,
            "kind": ref["kind"],
            "encoding": str(pack.get("encoding") or ""),
            "sha256": digest,
            "bytes": size,
            "kept_at": now or datetime.now(timezone.utc).isoformat(),
            EVIDENCE_ATTR: text,
        }
        if week_number is not None:
            item["week_number"] = week_number
        try:
            from experiment.phase_taxonomy import experiment_stamp_for

            item.update(experiment_stamp_for(pk, sk))  # #3599/#6591: the class-gated write-time stamp
        except Exception:  # noqa: BLE001 — an unstamped pack is still the pack
            pass
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        except Exception as e:  # noqa: BLE001
            if not _is_conditional_failure(e):
                raise
            # this exact input was already kept by an earlier run of the week: verified below, never rewritten
        back = (table.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True) or {}).get("Item") or {}
        kept = back.get(EVIDENCE_ATTR)
        if not isinstance(kept, str) or hashlib.sha256(kept.encode("utf-8")).hexdigest() != digest:
            ref["reason"] = "the record did not read back equal"
            log(f"[#6664] evidence pack for {date_str} NOT kept: {ref['reason']} ({sk})")
            return ref
        ref.update(stored=True, sk=sk)
        return ref
    except Exception as e:  # noqa: BLE001 — every failure is the same outcome: the row says no pack was kept
        ref["reason"] = type(e).__name__
        log(f"[#6664] evidence pack for {date_str} NOT kept: {type(e).__name__}: {e}")
        return ref


def evidence_attributes(ref: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """The attribute a row write adds for its pack reference — ``{}`` when there was no pack at all."""
    return {EVIDENCE_REF_ATTR: dict(ref)} if ref else {}


# ── prior editions ──────────────────────────────────────────────────────────────────────


def _date_of(row: Mapping[str, Any]) -> str:
    sk = str(row.get("sk") or "")
    return sk[len("DATE#") :] if sk.startswith("DATE#") else (str(row.get("date") or "") or "unknown")


def prior_edition_sk(row: Mapping[str, Any]) -> str:
    """Content-addressed: the same edition always maps to the same record, so a re-run cannot write a second copy."""
    return f"{PRIOR_EDITION_PREFIX}{_date_of(row)}#{row.get('generated_at') or 'unknown'}#{fingerprint(row)[:DIGEST_CHARS]}"


def _is_conditional_failure(exc: BaseException) -> bool:
    code = ""
    try:
        code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code", "")
    except Exception:  # noqa: BLE001
        code = ""
    return code == "ConditionalCheckFailedException" or type(exc).__name__ == "ConditionalCheckFailedException"


def preserve_prior_edition(table: Any, row: Mapping[str, Any], *, reason: str, now: Optional[str] = None) -> Tuple[str, str]:
    """Copy ``row`` whole into its write-once sibling record and prove it reads back equal. Returns ``(sk, sha256)``.

    Raises ``PreservationFailed`` on any failure — the caller must then not write over the row."""
    try:
        sk = prior_edition_sk(row)
        digest = fingerprint(row)
        item: Dict[str, Any] = {
            "pk": row["pk"],
            "sk": sk,
            "source": PRIOR_EDITION_SOURCE,
            "edition_of_sk": row["sk"],
            "preserved_at": now or datetime.now(timezone.utc).isoformat(),
            "preserved_reason": reason,
            "preserved_sha256": digest,
            PRESERVED_ITEM_ATTR: dict(row),
        }
        try:
            from experiment.phase_taxonomy import experiment_stamp_for

            item.update(experiment_stamp_for(item["pk"], sk))  # #3599/#6591: the class-gated write-time stamp
        except Exception:  # noqa: BLE001 — an unstamped copy is still the copy
            pass
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        except Exception as e:  # noqa: BLE001
            if not _is_conditional_failure(e):
                raise
            # this exact edition (same content hash) was already kept by an earlier run: verified below, never rewritten
        back = (table.get_item(Key={"pk": row["pk"], "sk": sk}, ConsistentRead=True) or {}).get("Item")
        if not back or fingerprint(back.get(PRESERVED_ITEM_ATTR) or {}) != digest:
            raise PreservationFailed(f"the copy at {sk} did not read back equal to the edition it keeps")
        return sk, digest
    except PreservationFailed:
        raise
    except Exception as e:  # noqa: BLE001 — every failure is the same outcome: no destructive write
        raise PreservationFailed(f"{type(e).__name__}: {e}") from e


def revision_record(
    prior: Mapping[str, Any], new_item: Mapping[str, Any], *, backup_sk: str, reason: str, now: Optional[str] = None
) -> Dict[str, Any]:
    """The ``revisions`` entry the new row carries: the revision tool's shape plus where the old edition stands."""
    keys = sorted(set(prior) | set(new_item))
    skip = {"pk", "sk", REVISIONS_ATTR}
    changed = [k for k in keys if k not in skip and canonical(prior.get(k)) != canonical(new_item.get(k))]
    return {
        "at": now or datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "backup_ref": f"ddb:{backup_sk}",
        "fields": changed,
        "prior_status": prior.get("status"),
        "prior_generated_at": prior.get("generated_at"),
    }


def with_revision(new_item: Dict[str, Any], prior: Mapping[str, Any], record: Mapping[str, Any]) -> Dict[str, Any]:
    """``new_item`` carrying the prior row's revision history plus ``record`` (append-only)."""
    out = dict(new_item)
    out[REVISIONS_ATTR] = list(prior.get(REVISIONS_ATTR) or []) + [dict(record)]
    return out


def unchanged_condition(prior: Mapping[str, Any]) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    """A condition true only while the row is still ``prior``: same status, generated_at, text and revision count.
    Guards against a concurrent approve, revision or regeneration landing between the copy and the write."""
    names = {"#ps": "status", "#pg": "generated_at", "#pm": "content_markdown", "#pr": REVISIONS_ATTR}
    values: Dict[str, Any] = {}
    parts = []
    for tag, attr in (("ps", "status"), ("pg", "generated_at"), ("pm", "content_markdown")):
        if prior.get(attr) is None:
            parts.append(f"attribute_not_exists(#{tag})")
        else:
            parts.append(f"#{tag} = :{tag}")
            values[f":{tag}"] = prior[attr]
    if prior.get(REVISIONS_ATTR) is None:
        parts.append("attribute_not_exists(#pr)")
    else:
        parts.append("size(#pr) = :pr")
        values[":pr"] = len(prior[REVISIONS_ATTR])
    return " AND ".join(parts), names, values
