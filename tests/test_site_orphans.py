"""Orphan-page audit (#1111, pairs with #1109's registry flag) — R5.4 posture.

Every page under `site/` must be reachable on purpose: menu/editorial-linked
(a real href somewhere on the site, an archive-registry tile, or a story
sub-nav section) or EXPLICITLY flagged unlisted — either `"unlisted"` in
`scripts/v4_build_evidence.REGISTRY` (footer/direct-URL only, e.g. the ledger)
or a documented entry in UNLISTED_PAGES below. An unlinked-and-unflagged page
fails this test, so the orphan class gets a standing audit instead of periodic
manual discovery (the 2026-07-11 review found /story/agents/ that way).

Link corpus (mirrors the review verifier's zero-href sweep):
  * every `href="…"` in site HTML, including hrefs escaped inside embedded JSON
    (the evidence registry's editorial blocks) — legacy excluded, external
    hosts + assets ignored;
  * directory-shaped absolute-path string literals in site/assets/js/*.js —
    runtime-built links (tiles, popovers, editorial renderers) live there;
  * the archive registries themselves: a listed entry in
    v4_build_evidence.REGISTRY IS the /data/ · /protocols/ · /method/ tile
    rail; v4_build_dispatches.SECTIONS IS the story app's section set.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"

sys.path.insert(0, str(ROOT / "scripts"))
import publish_snapshot_contract  # noqa: E402
import v4_build_dispatches  # noqa: E402
import v4_build_evidence  # noqa: E402
import v4_chrome  # noqa: E402

# Pages with a DELIBERATE reason to have no menu/editorial path. Adding a page
# here is a recorded decision — keep the reason honest. (Registry-unlisted pages
# like /data/ledger/ are flagged at the source instead, per #1109.)
UNLISTED_PAGES = {
    "/mind/": "0-second redirect stub to /data/reading/ — chrome-free by design (#1104)",
    "/subscribe/confirm/": "email-flow landing — reached from the confirmation email, never from menus",
    "/kit/": "v8 kit specimen (#4581) — a build reference reached by direct URL only; noindex, in no menu and no sitemap",
    "/mobility/": "the owner's stretching timer — opened from a link in his plan, never from a menu; noindex, holds no data",
    # #5534: the two v8 kit pages with no v9 twin. Served at their URLs (nothing deleted, no 301s), noindex, canonical to
    # their v9 successor (`/`, /system/) — so the self-canonical that used to count as their link is gone by design.
    # #6223: the /next/v8/ originals that linked them are retired; a /next/v8/start/ or /next/v8/coaches/ address now
    # 301s to these two at the edge (redirects.map), which is the one path left to them besides the reference copies.
    "/start/": "v8 kit page with no v9 twin (#5534): served, noindex, canonical → /; the successor of /next/v8/start/ (301, #6223)",
    "/coaches/": "v8 kit page with no v9 twin (#5534): served, noindex, canonical → /system/; the successor of /next/v8/coaches/ (301, #6223)",
}

HREF = re.compile(r'href=\\?"([^"\\]+)\\?"')  # plain hrefs + hrefs escaped in embedded JSON
JSPATH = re.compile(r'["\'](/[a-z0-9_\-]+(?:/[a-z0-9_\-]+)*/)["\']')  # "/dir/" literals in JS


def _norm(url: str) -> str | None:
    """Site-internal directory URL for an href, else None."""
    url = url.replace("https://averagejoematt.com", "").split("#")[0].split("?")[0]
    if not url.startswith("/"):
        return None
    last = url.rsplit("/", 1)[-1]
    return url if url.endswith("/") else (url if "." in last else url + "/")


def _pages() -> set[str]:
    out = set()
    for p in SITE.rglob("index.html"):
        rel = p.relative_to(SITE).parent
        if "legacy" in rel.parts:
            continue
        out.add("/" if str(rel) == "." else f"/{rel.as_posix()}/")
    return out


def _linked_and_flagged() -> tuple[set[str], set[str]]:
    linked: set[str] = set()
    for p in SITE.rglob("*.html"):
        if "legacy" in p.relative_to(SITE).parts:
            continue
        for m in HREF.finditer(p.read_text(encoding="utf-8")):
            u = _norm(m.group(1))
            if u:
                linked.add(u)
    for p in (SITE / "assets" / "js").glob("*.js"):
        for m in JSPATH.finditer(p.read_text(encoding="utf-8")):
            linked.add(m.group(1))
    flagged: set[str] = set()
    for pillar in v4_build_evidence.PILLARS:
        for e in v4_build_evidence.registry_json(pillar["groups"]):
            (flagged if e.get("unlisted") else linked).add(f"{pillar['base']}{e['slug']}/")
    for key, _label, _desc in v4_build_dispatches.SECTIONS:
        linked.add(f"/story/{key}/")
    # #6223: the kept copies of replaced layouts are listed by the v9 appendix (/system/everything-else/), which is
    # built from this same function (scripts/publish_snapshot_contract.py). Until the /next/ preview was retired the v8
    # appendix under site/ was their static link; the v9 page is not under site/, so its list is read at the source.
    linked.update(row["path"] for row in publish_snapshot_contract.reference_copies())
    return linked, flagged


def _linked_by_some_other_page(url: str) -> bool:
    """Is `url` referenced by any page/JS file OTHER than the page `url` itself
    serves? #3567 added a `<link rel="canonical">` to `/subscribe/confirm/`
    (and `/cockpit/`) — a page's own self-referencing href is real SEO metadata,
    never evidence that it's reachable FROM somewhere else, so the
    allowlist-honesty check below must exclude it (`_linked_and_flagged()`
    itself stays exactly as before — it correctly still finds every OTHER page
    "linked", self-canonical included, for the broader orphan sweep)."""
    own_file = SITE / "index.html" if url == "/" else SITE / url.strip("/") / "index.html"
    for p in SITE.rglob("*.html"):
        if "legacy" in p.relative_to(SITE).parts or p == own_file:
            continue
        for m in HREF.finditer(p.read_text(encoding="utf-8")):
            if _norm(m.group(1)) == url:
                return True
    for p in (SITE / "assets" / "js").glob("*.js"):
        for m in JSPATH.finditer(p.read_text(encoding="utf-8")):
            if m.group(1) == url:
                return True
    return False


def test_every_page_is_linked_or_explicitly_unlisted():
    linked, flagged = _linked_and_flagged()
    orphans = sorted(_pages() - linked - flagged - set(UNLISTED_PAGES))
    assert not orphans, (
        f"orphan pages (no href/registry path anywhere, not flagged unlisted): {orphans} — "
        "link each from a menu/footer/editorial surface, or record the unlisted intent "
        '(registry "unlisted" flag / UNLISTED_PAGES here)'
    )


def test_unlisted_allowlist_stays_honest():
    """An UNLISTED_PAGES entry must exist and must still be unlinked (by
    something OTHER than its own self-referencing href, e.g. a `<link
    rel="canonical">` — #3567) — else prune it."""
    pages = _pages()
    for url, reason in UNLISTED_PAGES.items():
        assert url in pages, f"UNLISTED_PAGES has a dead entry {url} ({reason}) — the page is gone, prune it"
        assert not _linked_by_some_other_page(url), f"UNLISTED_PAGES entry {url} is now linked — the flag is stale, prune it"


def test_this_prs_ia_moves_are_live():
    """#1109/#1110/#1111: the footer carries the new homes; build left the sub-nav.

    #4182 (2026-09-26 panel ruling) reverses the footer half for /data/ledger/ and
    /story/agents/: both are now served-but-unlinked (the 25-page reach set), and the
    Technology column is re-labelled "How it's built". The other homes still hold."""
    foot = v4_chrome.site_footer()
    for url in ("/story/build/", "/gear/", "/method/"):
        assert f'href="{url}"' in foot, f"footer lost {url}"
    for url in ("/data/ledger/", "/story/agents/"):
        assert f'href="{url}"' not in foot, f"{url} is back in the footer — it is off the 25-page reach set (#4182)"
    assert "How it&#x27;s built" in foot, "footer lost the How-it's-built column (#1110, relabelled #4182)"
    dispatches_js = (SITE / "assets" / "js" / "dispatches.js").read_text(encoding="utf-8")
    build_entry = next(line for line in dispatches_js.splitlines() if 'key: "build"' in line)
    assert "unlisted: true" in build_entry, "build log is back in the story sub-nav (#1110)"
    ledger = [r for r in v4_build_evidence.REGISTRY if r[0] == "ledger"]
    assert ledger and "unlisted" in ledger[0], "ledger lost its explicit unlisted flag (#1109)"


# premerge-gate: structural gate that sweeps the repo tree (#2372)
