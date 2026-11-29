"""census_probe.py — the bounded read budget the two nightly census legs share (#3615).

WHY THIS EXISTS SEPARATELY FROM EITHER LEG
  #3615 adds two walks to qa-smoke's ONE existing nightly invocation: the hook ×
  artifact liveness matrix and the week-narration agreement gate. Both fetch a handful
  of live surfaces, both must stay key-bounded, and both run inside a Lambda with a
  240s ceiling that already spends most of it on the checks that were there first.

  A per-leg fetch helper would have given each leg its own timeout, its own cache and
  its own idea of "too long", and the two legs read several of the SAME urls
  (`/api/journey` is a week-narrating surface AND the producer the rate-consumer rule
  grades). One budget, shared, means a url is fetched at most once per run and the two
  legs cannot collectively overrun the invocation.

THE DEFERRED VERDICT IS NOT A PASS AND NOT A FAIL
  When the wall-clock budget is spent, `get()` stops issuing requests and returns a
  `deferred` result. A deferred cell is reported as a WARN naming the budget — never as
  green (that would be a check that cannot fail, #2934's class) and never as a red (the
  artifact was not observed, so there is no evidence against it). The two legs are
  ordered so the cheapest, most load-bearing reads happen first.

Leaf module: stdlib only, no AWS, no imports from the operational package — so the
registries and both qa modules can depend on it without a cycle. Unit-tested directly
in tests/test_hook_registry_3615.py with an injected opener (no network).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

#: Per-request ceiling. Every probed surface is a static file or a cached read path;
#: the slowest observed (2026-09-21, from the repo host) was under 1.5s. Six seconds
#: is that with room for a cold CloudFront path, and small enough that a hung surface
#: costs one cell rather than the leg.
DEFAULT_TIMEOUT_SECONDS = 6.0

#: #6269 (2026-11-29): two surfaces whose ORIGIN read is legitimately slower than the 6s above was sized for (that size
#: rested on "slowest observed under 1.5s", 2026-09-21, before #6193's chapter editions). On a cache-cold request the
#: site API rebuilds its publication snapshot — every graded coach record (~69 DynamoDB pages over 10 partitions) read
#: and its withheld prose hashed — before /api/chapters and /api/edition can be gated. Measured from the site API's own
#: route_metric records, 2026-11-22..29: /api/chapters warm p50 4.6s, p90 6.5s, max 10.1s (cold), n=402; /api/edition
#: warm p50 5.3s, p90 5.9s, max 6.9s, n=492. 15s is 1.5x the observed max. Every other read keeps the 6s default, and
#: both together spend at most 30s of the shared 60s budget. Narrowing the snapshot's cost is a gate design question,
#: not the probe's: the probe asks what the route SAYS.
ROUTE_TIMEOUT_SECONDS = {"/api/chapters": 15.0, "/api/edition": 15.0}

#: Wall-clock ceiling for ALL census fetching in one qa-smoke invocation. The sweep's
#: own Lambda timeout is 240s (cdk/stacks/operational_stack.py) and the pre-existing
#: checks own most of it, so the census gets a minute and reports what it could not
#: reach rather than taking the invocation down with it.
DEFAULT_BUDGET_SECONDS = 60.0

#: Backstop on the budget's OWN age (#6113). The 60s above is time spent READING; the census
#: legs are interleaved with unrelated checks, so the budget can be alive far longer than it
#: has been reading. This caps that age so the census can never push the invocation past its
#: 240s Lambda ceiling (the whole sweep measures 72-95s live, 2026-11-15).
DEFAULT_WALL_CAP_SECONDS = 150.0

USER_AGENT = "life-platform-qa-smoke-census"


class Fetched:
    """One probe result. `deferred` means the budget was spent BEFORE the request."""

    __slots__ = ("url", "status", "body", "error", "deferred")

    def __init__(self, url: str, status: int = 0, body: str = "", error: str = "", deferred: bool = False):
        self.url = url
        self.status = status
        self.body = body
        self.error = error
        self.deferred = deferred

    @property
    def ok(self) -> bool:
        return self.status == 200 and not self.error

    def json(self) -> Any:
        """Parsed body, or None when it is not JSON (never raises — a probe is not a parser)."""
        try:
            return json.loads(self.body)
        except Exception:  # noqa: BLE001 — a malformed body is a finding for the caller, not a crash
            return None

    def __repr__(self) -> str:  # pragma: no cover — diagnostics only
        return f"Fetched({self.url!r}, status={self.status}, deferred={self.deferred}, error={self.error!r})"


class ProbeBudget:
    """Cached, wall-clock-bounded GETs.

    `opener(url, timeout)` is the seam: production passes None (urllib), tests pass a
    function returning `(status, body)` or raising. Every url is fetched at most once
    per instance, so two legs naming the same surface cost one read.
    """

    def __init__(
        self,
        *,
        total_seconds: float = DEFAULT_BUDGET_SECONDS,
        per_request_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        opener: Optional[Callable[[str, float], tuple]] = None,
        clock: Optional[Callable[[], float]] = None,
        wall_cap_seconds: float = DEFAULT_WALL_CAP_SECONDS,
    ):
        self.total_seconds = float(total_seconds)
        self.wall_cap_seconds = float(wall_cap_seconds)
        self._spent = 0.0
        self.per_request_seconds = float(per_request_seconds)
        self._opener = opener
        self._clock = clock or time.monotonic
        self._started = self._clock()
        self._cache: dict[str, Fetched] = {}
        self.requests = 0
        self.deferred = 0

    @property
    def elapsed(self) -> float:
        """Seconds spent INSIDE reads — not seconds since construction (#6113).

        The budget is shared by census legs that run at different points of the sweep, with
        ~20 unrelated checks between the first leg and the last. Charging wall-clock since
        construction billed those checks to the census, so on any run where the first leg
        started more than 60s before the absence leg (live: 72-95s runs, 2026-11-15/16) the
        last reads were deferred and `weeks:absence_agreement` said NOT OBSERVED on api_status."""
        return self._spent

    @property
    def exhausted(self) -> bool:
        return self._spent >= self.total_seconds or (self._clock() - self._started) >= self.wall_cap_seconds

    def get(self, url: str) -> Fetched:
        cached = self._cache.get(url)
        if cached is not None:
            return cached
        if self.exhausted:
            self.deferred += 1
            # NOT cached: a deferred result is an absence of evidence, and caching it
            # would make a later (cheaper) run of the same url inherit the non-verdict.
            return Fetched(url, deferred=True, error=f"census read budget of {self.total_seconds:.0f}s spent")
        self.requests += 1
        began = self._clock()
        try:
            status, body = self._open(url)
            result = Fetched(url, status=int(status), body=str(body))
        except Exception as exc:  # noqa: BLE001 — a probe never raises into the sweep
            result = Fetched(url, error=str(exc)[:160])
        self._spent += max(0.0, self._clock() - began)
        self._cache[url] = result
        return result

    def timeout_for(self, url: str) -> float:
        """The read timeout for ``url``: the instance default, raised only for a measured slow route (#6269)."""
        path = urllib.parse.urlsplit(url).path
        return max(self.per_request_seconds, ROUTE_TIMEOUT_SECONDS.get(path, 0.0))

    def _open(self, url: str) -> tuple:
        timeout = self.timeout_for(url)
        if self._opener is not None:
            return self._opener(url, timeout)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            # A 404/405 is DATA here, not an error: a door that answers "use POST" is
            # alive, and a door that answers 404 is the finding this census exists for.
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            return exc.code, body
