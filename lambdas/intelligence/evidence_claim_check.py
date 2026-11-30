"""evidence_claim_check.py — the deterministic check of a model output against its evidence package (#6407).

The "semantic grounding" check, built once for every lane that lets a model read a package. The
model returns its claims in a structured form — each with the item ids it cites, the numbers it
states and, for a relationship, the direction it asserts — and this module answers, with no model
and no judgement, whether the package supports them:

  * `unknown_id`              a cited id is not in the package;
  * `number_not_in_package`   a stated number is not a number of the cited items (to the precision
                              it was stated at); with no cited item, of the whole package;
  * `cites_excluded`          a cited item is excluded from interpretation or was not judged;
  * `cites_insufficient`      a cited item has insufficient evidence (it cannot carry a claim);
  * `cites_weak`              a cited relationship failed correction (`weak_uncorrected`) and the
                              claim does not say so (`hedged` is not set);
  * `direction_mismatch`      the asserted direction of a relationship is not the package's sign;
  * `direction_unsupported`   a direction is asserted for a relationship the package gives no sign
                              (not distinguishable from none);
  * `causal_language`         a claim marked causal: every relationship here is associative;
  * `reassurance_not_supported`  the output says nothing material changed and the verdict is not
                              `no_meaningful_change` (cannot assess is not reassurance);
  * `material_mismatch`       the output's own "material" flag disagrees with the verdict.

What it cannot catch (the study's finding, unchanged): a claim that cites the right items, states
their numbers and still reasons wrongly between them. Pure; no AWS, no clock.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional, Sequence

from intelligence.evidence_package import EvidenceState, items_of

_NUMBER = re.compile(r"(?<![\w.])[-+−]?\d[\d,]*(?:\.\d+)?")
_POSITIVE = frozenset({"positive", "+", "up", "higher", "increases", "with"})
_NEGATIVE = frozenset({"negative", "-", "down", "lower", "decreases", "against"})


def numbers_in(text: str) -> list[float]:
    """The numbers written in a piece of prose (thousands separators and a typographic minus read)."""
    return [float(m.group().replace(",", "").replace("−", "-")) for m in _NUMBER.finditer(text or "")]


def _numbers_of(obj: Any) -> list[float]:
    out: list[float] = []
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        out += numbers_in(obj)
    elif isinstance(obj, Mapping):
        for v in obj.values():
            out += _numbers_of(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += _numbers_of(v)
    return out


def _decimals(x: Any) -> int:
    s = str(x)
    return len(s.split(".")[1]) if "." in s and "e" not in s.lower() else 0


def _matches(stated: Any, pool: Iterable[float]) -> bool:
    """A stated number matches when a package number rounds to it at the precision it was stated at,
    by magnitude: prose may write a loss as a positive figure."""
    try:
        want = float(stated)
    except (TypeError, ValueError):
        return False
    nd = _decimals(stated)
    return any(abs(round(abs(p), nd) - abs(want)) < 10 ** -(nd + 6) for p in pool)


def check_claims(
    package: Mapping[str, Any],
    claims: Sequence[Mapping[str, Any]],
    *,
    says_nothing_material: Optional[bool] = None,
    material: Optional[bool] = None,
) -> dict:
    """`{ok, failures, checked}` for a model output's structured claims.

    A claim is `{"cites": [ids], "numbers": [..], "direction": {relationship id: "positive" |
    "negative"}, "hedged": bool, "causal": bool}`; every key is optional. `says_nothing_material` is
    whether the output states that nothing material changed; `material` is the output's own flag."""
    items = items_of(package)
    topics = {t["id"]: t for t in package.get("topics") or ()}
    domain_state = {t["domain"]: t["state"] for t in package.get("topics") or () if t.get("domain")}
    failures: list[dict] = []

    def fail(i: Optional[int], code: str, detail: str) -> None:
        failures.append({"claim": i, "code": code, "detail": detail})

    verdict = package["verdict"]
    if says_nothing_material and verdict["state"] != EvidenceState.NO_MEANINGFUL_CHANGE.value:
        fail(
            None,
            "reassurance_not_supported",
            f"the verdict is {verdict['state']}: the package does not support saying nothing material changed",
        )
    if material is not None and bool(material) != bool(verdict["material"]):
        fail(None, "material_mismatch", f"output says material={bool(material)}; the verdict says {verdict['material']}")
    whole = _numbers_of(dict(package))
    for i, claim in enumerate(claims or ()):
        cites = [str(c) for c in claim.get("cites") or ()]
        known = []
        for cid in cites:
            if cid in items:
                known.append(cid)
            elif cid not in topics:
                fail(i, "unknown_id", f"{cid} is not in the package")
        for cid in known:
            item = items[cid]
            state = domain_state.get(cid) or item.get("state")
            if state == EvidenceState.EXCLUDED_FROM_INTERPRETATION.value or item.get("excluded_by") or item.get("judged") is False:
                fail(i, "cites_excluded", f"{cid} is not interpreted in this package")
            elif state == EvidenceState.INSUFFICIENT_EVIDENCE.value or item.get("confidence") == "insufficient":
                fail(i, "cites_insufficient", f"{cid} has insufficient evidence")
            if item.get("status") == "weak_uncorrected" and not claim.get("hedged"):
                fail(i, "cites_weak", f"{cid} failed correction for multiple comparisons and the claim does not say so")
        pool = [n for cid in known for n in _numbers_of(dict(items[cid]))] + [
            n for cid in cites if cid in topics for n in _numbers_of(topics[cid])
        ]
        for n in claim.get("numbers") or ():
            if not _matches(n, pool if cites else whole):
                fail(i, "number_not_in_package", f"{n} is not a number of {cites or 'the package'}")
        for rid, direction in (claim.get("direction") or {}).items():
            row = items.get(str(rid))
            if row is None or "sign" not in row:
                fail(i, "unknown_id", f"{rid} is not a relationship in the package")
                continue
            want = 1 if str(direction).lower() in _POSITIVE else -1 if str(direction).lower() in _NEGATIVE else 0
            if row["sign"] == 0:
                fail(i, "direction_unsupported", f"{rid} is {row.get('status')}: the package gives it no direction")
            elif want != row["sign"]:
                fail(
                    i,
                    "direction_mismatch",
                    f"{rid} is {'positive' if row['sign'] > 0 else 'negative'} in the package; the claim says {direction}",
                )
        if claim.get("causal") and any("sign" in items[c] or items[c].get("kind") in ("associative", "descriptive") for c in known):
            fail(i, "causal_language", "the cited items are associative or descriptive; none supports a causal statement")
    return {"ok": not failures, "failures": failures, "checked": len(claims or ())}
