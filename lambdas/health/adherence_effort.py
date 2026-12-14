"""health/adherence_effort.py — the cardio effort evidence on the adherence grade (#6477, owner ruling 5, 2026-11-30).

`health.adherence_calc` grades a cardio block's intensity from the RPE he logs (`grade_sets`); with no RPE the cardio
verdict was `unknown`. Ruling 5 makes the block's ride-scoped heart rate and the machine settings he writes effort
evidence too, with a note RPE overriding. The judgement is `training.cardio_effort.evidence` — the SAME predicate the
week's conditioning count reads (`cardio_menu.swap_counts`); this module only gathers its inputs from the performed
workout and folds its answer into the cardio verdict:

  * `ride_hr_by_exercise` — the block's ride-scoped heart rate from the stored cardio-HR join (`cardio_hr.ride_hr`,
    keyed by the exercise's position in the workout, which the raw and normalized records share);
  * `Reference` — the anchor the band steps from (`cardio_effort.hr_reference` over the cardio-index sessions dated
    before the workout), read lazily: only a block with heart rate and no RPE pays for the read;
  * `fold_verdict` — an `unknown` cardio verdict (no RPE on a block) becomes `yes` when every unlogged block's evidence
    is met, `no` when any is under (heart rate under the band, settings under the dose); a block with no evidence keeps
    the verdict `unknown`, exactly as before.
"""

from __future__ import annotations

from typing import Any, Mapping

from training.cardio_effort import MET, NOT_MET


def ride_hr_by_exercise(performed: Mapping[str, Any], cardio_hr: Mapping[str, Any] | None) -> dict[int, dict[str, Any]]:
    """{id(performed exercise dict): its stored ride-scoped heart rate} for every block the join placed with a value."""
    blocks = (cardio_hr or {}).get("blocks") if isinstance(cardio_hr, Mapping) else None
    by_index = {}
    for b in blocks or []:
        ride = b.get("ride_hr") if isinstance(b, Mapping) else None
        if isinstance(ride, Mapping) and ride.get("avg_hr") is not None:
            try:
                hr = {"avg_hr": float(ride["avg_hr"]), "scope": ride.get("scope"), "modality": b.get("modality")}
                by_index[int(b.get("exercise_index"))] = hr
            except (TypeError, ValueError):
                continue
    return {id(ex): by_index[i] for i, ex in enumerate(performed.get("exercises") or []) if i in by_index}


def block_hr(exs: list[dict[str, Any]], hr_by_ex: Mapping[int, dict[str, Any]]) -> dict[str, Any] | None:
    return next((hr_by_ex[id(ex)] for ex in exs if id(ex) in hr_by_ex), None)


class Reference:
    """The heart-rate anchors for one workout, read once and only when asked (`cardio_effort.load_reference_sessions`),
    one per modality (`cardio_effort.hr_reference`)."""

    def __init__(self, as_of: str | None):
        self.as_of = as_of
        self._sessions: list[dict[str, Any]] | None = None
        self._read = False

    def get(self, modality: str | None) -> dict[str, Any] | None:
        from training import cardio_effort

        if not self._read:
            self._read = True
            self._sessions = cardio_effort.load_reference_sessions()
        return cardio_effort.hr_reference(self._sessions, self.as_of, modality) if self._sessions else None


def in_place(
    p: Mapping[str, Any],
    exs: list[dict[str, Any]],
    note: str,
    minutes: int | None,
    hr: dict[str, Any] | None,
    reference: Reference,
) -> dict[str, Any]:
    """`cardio_effort.evidence` for a programmed cardio block he did on its own machine: his RPE, else the block's heart
    rate, else his settings against the served block's line 1 (`cardio_note.read_line1`)."""
    from training import cardio_effort, cardio_menu, cardio_note

    rpes = [float(st["rpe"]) for ex in exs for st in ex.get("sets") or [] if st.get("rpe") is not None]
    unlogged = not rpes and cardio_menu.logged_rpe(note) is None
    return cardio_effort.evidence(
        p.get("served_kind"),
        note=note,
        set_rpe=max(rpes) if rpes else None,
        hr=hr,
        reference=reference.get(hr.get("modality")) if hr and unlogged else None,
        performed_minutes=minutes,
        served_minutes=p.get("minutes"),
        served_settings=cardio_note.read_line1(p.get("notes")),
        machine_key=p.get("movement_key"),
    )


def summary(rule: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("state", "source", "logged_rpe", "rpe_source", "rpe_floor", "hr_floor", "hr_label", "reason")
    out = {k: rule.get(k) for k in keys}
    ref = rule.get("hr_reference") or {}
    out["hr_reference_source"] = ref.get("source") if ref else None
    return out


def fold_verdict(entry: dict[str, Any], mine: list[dict[str, Any]]) -> None:
    """Fold the effort evidence into an `unknown` cardio verdict, in place (see the module docstring)."""
    if entry.get("verdict") != "unknown":
        return
    blind = [m for m in mine if m.get("performed_sets") and not (m.get("intensity") or {}).get("sets_graded")]
    efforts = {m["movement_key"]: m.get("effort") or {} for m in blind}
    if not efforts or any(e.get("state") not in (MET, NOT_MET) for e in efforts.values()):
        return
    under = {k: e for k, e in efforts.items() if e["state"] == NOT_MET}
    entry["effort_evidence"] = {k: {"state": e["state"], "source": e.get("source"), "label": e.get("hr_label")} for k, e in efforts.items()}
    if under:
        entry["verdict"] = "no"
        entry["reasons"] = [f"effort: {k} — {e.get('reason')}" for k, e in under.items()]
        return
    entry["verdict"] = "yes"
    entry["reasons"] = [f"effort: {k} met by {e.get('source')} — {e.get('reason')}" for k, e in efforts.items()]
