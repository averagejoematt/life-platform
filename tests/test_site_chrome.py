"""Chrome (doors nav + loop-forward close + canonical footer) regression guards —
#1009 / #1104 / #1468.

`scripts/v4_chrome.py` is the single source for the doors nav, the `.loop-forward`
"next station on the loop" close, and the `.site-foot` footer; `scripts/v4_apply_chrome.py`
re-flattens every page to it and (since #1104) converts the retired slim footer variants
(`story-foot`, `dx-foot-bar`) on doors-nav pages to the canonical footer. These tests put
chrome drift in the CI Unit Tests gate (`--check` was previously only run by the attended
`sync_site_to_s3.sh` path):

1. `v4_apply_chrome.py --check` must be green — every chrome-bearing page embeds the
   canonical partials byte-exactly, and no content page carries a variant footer.
2. The five pages standardized by #1104 (home, 404, privacy, subscribe, confirm) must
   embed the canonical `site_footer()` — home with its live `data-bind="asof"` stamp.
3. The 0-second redirect stubs (`/mind/`, `/subscribe.html`) must stay chrome-free:
   adding nav/footer to a page that instantly navigates away would be wrong (#1104).
4. #1468 — every doors-nav (real content) page carries exactly one `.loop-forward` close
   with a real forward link, immediately before the footer: the "zero dead-end pages"
   acceptance criterion, verified structurally over the actual page inventory rather
   than a hand-maintained list.
"""

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"

sys.path.insert(0, str(ROOT / "scripts"))
import v4_chrome  # noqa: E402

LOOP_FWD_RE = re.compile(r'<aside class="loop-forward".*?</aside>', re.DOTALL)
HREF_RE = re.compile(r'<a href="([^"]+)"')


def _read(rel: str) -> str:
    return (SITE / rel).read_text(encoding="utf-8")


def _non_legacy_pages():
    for path in sorted(SITE.rglob("*.html")):
        if "legacy" in path.relative_to(SITE).parts:
            continue
        yield path


def test_apply_chrome_check_is_green():
    """No page's chrome may drift from v4_chrome.py (byte-exact, idempotent)."""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "v4_apply_chrome.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"chrome drift — run scripts/v4_apply_chrome.py and commit:\n{proc.stdout}\n{proc.stderr}"


def test_standardized_pages_embed_canonical_footer():
    """#1104: the ex-variant pages carry site_footer(); home keeps the live asof stamp."""
    canonical = v4_chrome.site_footer()
    for rel in ("404.html", "privacy/index.html", "subscribe/index.html", "subscribe/confirm/index.html"):
        html = _read(rel)
        assert canonical in html, f"{rel} lost the canonical site_footer()"
    # #4588: since the cut-over `/` is the kit front page with the kit footer; the v5 home with its
    # canonical footer + live asof stamp is the reference copy, kept as it was last served.
    home = _read("index.html")
    assert '<footer class="ck-footer">' in home, "the kit front page lost the kit footer"
    ref = _read("reference/2026-10-22-home-v5/index.html")
    assert v4_chrome.site_footer(with_asof=True) in ref, "the v5 home reference copy lost the canonical footer (with the asof stamp)"
    assert 'data-bind="asof"' in ref, "the v5 home reference copy lost the live 'updated' stamp (story.js binds it)"


def test_no_content_page_keeps_a_variant_footer():
    """The slim variants are retired on content pages — one footer, one source (#1104)."""
    for path in _non_legacy_pages():
        html = path.read_text(encoding="utf-8")
        if '<nav class="doors"' in html:
            assert '<footer class="site-foot"' in html, f"{path.relative_to(SITE)}: doors-nav page without the canonical footer"
            assert (
                'class="story-foot"' not in html and 'class="dx-foot-bar"' not in html
            ), f"{path.relative_to(SITE)}: doors-nav page still carries a variant footer"


def test_redirect_stubs_stay_chrome_free():
    """The /mind/ and /subscribe.html redirect stubs must never gain chrome (#1104)."""
    for rel in ("mind/index.html", "subscribe.html"):
        html = _read(rel)
        assert '<nav class="doors"' not in html, f"{rel}: redirect stub grew a doors nav"
        assert "<footer" not in html, f"{rel}: redirect stub grew a footer"
        assert '<aside class="loop-forward"' not in html, f"{rel}: redirect stub grew a loop-forward close"
        assert 'http-equiv="refresh"' in html or "location.replace" in html, f"{rel}: no longer looks like a redirect stub"


def test_every_content_page_has_one_loop_forward_close_before_the_footer():
    """#1468 — zero dead-end pages: every doors-nav page gets exactly one `.loop-forward`
    close with at least one real, non-self href, positioned before the `.site-foot`."""
    checked = 0
    for path in _non_legacy_pages():
        html = path.read_text(encoding="utf-8")
        if '<nav class="doors"' not in html:
            continue
        checked += 1
        matches = LOOP_FWD_RE.findall(html)
        assert len(matches) == 1, f"{path.relative_to(SITE)}: expected exactly one .loop-forward, found {len(matches)}"
        block = matches[0]
        hrefs = HREF_RE.findall(block)
        assert hrefs, f"{path.relative_to(SITE)}: .loop-forward has no forward link"
        for href in hrefs:
            assert href not in ("#", ""), f"{path.relative_to(SITE)}: .loop-forward link is not a real destination ({href!r})"
        lf_pos = html.find(block)
        foot_pos = html.find('<footer class="site-foot"')
        assert foot_pos != -1, f"{path.relative_to(SITE)}: doors-nav page missing the canonical footer"
        assert lf_pos < foot_pos, f"{path.relative_to(SITE)}: .loop-forward must sit before the footer"
    assert checked > 0, "no doors-nav pages found — the sweep didn't run over anything"


def test_loop_forward_never_self_links_the_return_trigger():
    """#1468 audit finding: /subscribe/ and /subscribe/confirm/ swap the universal
    "follow by email" return trigger for a neutral loop link so it never points at
    the page the reader is already reading."""
    for rel in ("subscribe/index.html", "subscribe/confirm/index.html"):
        html = _read(rel)
        block = LOOP_FWD_RE.search(html).group(0)
        assert 'href="/subscribe/"' not in block, f"{rel}: loop-forward return trigger self-links"


# ── Head chrome (#1639) ─────────────────────────────────────────────────────────

# The 3 non-legacy pages that legitimately carry no head chrome: two 0-second redirect
# stubs and one authoring fragment (a page body <include>d into another page, not a page).
HEAD_CHROME_FREE = ("subscribe.html", "mind/index.html", "journal/essays/org-chart-of-one/body.html")


def test_every_content_page_carries_the_full_head_chrome_block():
    """#1639 — every content (doors-nav / canonical-footer) page ships the complete head
    chrome: the `.ico` fallback, the SVG favicon, manifest, apple-touch-icon, and the
    light/dark theme-color pair. Verified over the real inventory, not a hand list."""
    checked = 0
    for path in _non_legacy_pages():
        html = path.read_text(encoding="utf-8")
        if '<nav class="doors"' not in html and '<footer class="site-foot"' not in html:
            continue
        checked += 1
        rel = path.relative_to(SITE)
        for tag in v4_chrome.HEAD_CHROME_TAGS:
            assert tag in html, f"{rel}: missing head-chrome tag {tag!r}"
    assert checked > 0, "no content pages found — the head-chrome sweep ran over nothing"


def test_svg_favicon_is_declared_after_the_ico_fallback():
    """#1639 — declaration order is load-bearing: the raster `.ico` comes first as the
    universal fallback, the SVG after it so an SVG-capable browser uses the vector mark
    while an incapable one still finds the `.ico`. Each `.ico` appears exactly once."""
    ico = '<link rel="icon" href="/favicon.ico">'
    svg = '<link rel="icon" type="image/svg+xml" href="/assets/marks/favicon-dark.svg">'
    for path in _non_legacy_pages():
        html = path.read_text(encoding="utf-8")
        if '<nav class="doors"' not in html and '<footer class="site-foot"' not in html:
            continue
        rel = path.relative_to(SITE)
        assert html.count(ico) == 1, f"{rel}: expected exactly one .ico link, found {html.count(ico)}"
        assert svg in html and html.index(ico) < html.index(svg), f"{rel}: SVG favicon must be declared after the .ico"


def test_head_chrome_assets_exist_on_disk():
    """#1639 — the paths the head-chrome block links must be real files under site/, so a
    fixed page can't point at a 404 (assets ship from scripts/build_brand_assets.py)."""
    for rel in ("favicon.ico", "manifest.webmanifest", "apple-touch-icon.png", "assets/marks/favicon-dark.svg"):
        assert (SITE / rel).is_file(), f"head-chrome asset missing on disk: site/{rel}"


def test_stub_and_fragment_pages_stay_head_chrome_free():
    """#1639 — the redirect stubs and the authoring fragment must never gain head chrome:
    assert it, so a future sweep can't quietly hand a block to a page that redirects away
    or is only ever included into another page."""
    for rel in HEAD_CHROME_FREE:
        html = _read(rel)
        assert 'rel="manifest"' not in html, f"{rel}: chrome-free page grew a manifest link"
        assert 'rel="apple-touch-icon"' not in html, f"{rel}: chrome-free page grew an apple-touch-icon"
        assert 'name="theme-color"' not in html, f"{rel}: chrome-free page grew a theme-color meta"
        assert "image/svg+xml" not in html, f"{rel}: chrome-free page grew the SVG favicon"


# ── #4182: the v7 edition switch and the preview shells ─────────────────────────────


def test_v7_edition_default_is_v4_and_the_live_chrome_is_unchanged():
    """`v4_chrome.EDITION` defaults to "v4": doors_nav()/site_footer() keep emitting the
    live `.doors` / `.site-foot` chrome until the cut-over PR flips the switch."""
    assert v4_chrome.EDITION == "v4"
    assert v4_chrome.doors_nav().startswith('<nav class="doors"')
    assert v4_chrome.site_footer().startswith('<footer class="site-foot"')


def test_v7_edition_pours_the_bar_and_the_footer_tier_from_the_same_call_sites(monkeypatch):
    """Under EDITION="v7" the SAME two call sites emit the five-item bar and the four-page
    footer under V7_BASE — the cut-over is a flag flip, not a second chrome."""
    monkeypatch.setattr(v4_chrome, "EDITION", "v7")
    monkeypatch.setattr(v4_chrome, "V7_BASE", "/next/")
    bar = v4_chrome.doors_nav(current_door="cockpit/")
    assert bar.startswith('<nav class="v7-bar"')
    assert [lbl for _p, lbl in v4_chrome.V7_BAR] == ["Home", "Today", "This week", "His numbers", "The coaches"]
    assert '<a href="/next/cockpit/" aria-current="page">Today</a>' in bar
    foot = v4_chrome.site_footer()
    assert foot.startswith('<footer class="v7-foot"')
    assert [lbl for _p, lbl in v4_chrome.V7_FOOT] == ["What he’s trying", "Who he is", "Under the hood", "Follow"]
    assert '<a href="/next/method/">Under the hood</a>' in foot


#: Assets the owner withdrew from every reader surface, registered by the SHA-256 of their file stem — never by name, so
#: this public repo does not advertise where a withdrawn asset lived (owner direction 2026-12-13, #6654). To register
#: one: hashlib.sha256(stem.encode()).hexdigest() of the file name without its extension.
WITHDRAWN_ASSET_DIGESTS = (
    # an image the owner withdrew (ruling 2026-10-03, #3761)
    "68450ea1aff88becb580cb5b290749d492a1f56d0b43f24dccaee93da0b41001",
)
_ASSET_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]+\.(?:jpe?g|png|webp|avif|gif|svg|heic|ico|mp4|webm|mov|mp3|m4a|wav|pdf)\b", re.IGNORECASE)
_BINARY_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif", ".heic", ".ico", ".woff", ".woff2", ".mp4", ".webm", ".pdf"}


def _stem_candidates(name: str) -> set[str]:
    """A file name's stem and every `-`-delimited prefix of it, so a variant (`<stem>-sm`, `<stem>.v2`) still matches."""
    base = name.rsplit("/", 1)[-1]
    out: set[str] = set()
    for stem in {base.split(".")[0], base.rsplit(".", 1)[0]}:
        parts = stem.split("-")
        out |= {"-".join(parts[: i + 1]) for i in range(len(parts))}
    return out


def _withdrawn_asset_offenders(root: Path, digests) -> list[str]:
    """Every file under `root` whose stem (or a prefix of it) hashes to a registered digest, and every image-like file
    name a text file under `root` mentions that does. Offenders are reported by path, never by the matched name."""
    registered = set(digests)

    def hit(name: str) -> bool:
        return any(hashlib.sha256(c.encode()).hexdigest() in registered for c in _stem_candidates(name))

    offenders = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if hit(p.name):
            offenders.append(f"file exists: {rel}")
        if p.suffix.lower() in _BINARY_SUFFIXES:
            continue
        data = p.read_bytes()
        if b"\0" in data:
            continue
        if any(hit(tok) for tok in _ASSET_TOKEN_RE.findall(data.decode("utf-8", "replace"))):
            offenders.append(f"reference in: {rel}")
    return offenders


def test_no_withdrawn_asset_is_on_a_reader_surface():
    """An image the owner withdrew (ruling 2026-10-03, #3761) is deleted from `site/`, and nothing under `site/` — a
    file, a shell, a module, a sheet, a manifest, the sitemap — may hold or name it again. The asset is registered by
    the digest of its stem only (#6654). One sweep, every offender reported."""
    offenders = _withdrawn_asset_offenders(SITE, WITHDRAWN_ASSET_DIGESTS)
    assert not offenders, "a withdrawn asset is back on a reader surface:\n  " + "\n  ".join(offenders)


def test_the_withdrawn_asset_sweep_catches_a_file_a_variant_and_a_reference(tmp_path):
    """The sweep still bites, proved with an invented stem (never the real one): the file itself, a `-sm` variant via
    the prefix rule, and a page that names it are each offenders; an unrelated tree is clean."""
    stem = "example-withdrawn-photo"
    digests = (hashlib.sha256(stem.encode()).hexdigest(),)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "photo-example.jpg").write_bytes(b"\xff\xd8 not registered")
    (tmp_path / "index.html").write_text('<img src="/assets/photo-example.jpg" alt="">')
    assert _withdrawn_asset_offenders(tmp_path, digests) == []
    (tmp_path / "assets" / f"{stem}.jpg").write_bytes(b"\xff\xd8")
    assert _withdrawn_asset_offenders(tmp_path, digests) == [f"file exists: assets/{stem}.jpg"]
    (tmp_path / "assets" / f"{stem}.jpg").unlink()
    (tmp_path / "assets" / f"{stem}-sm.webp").write_bytes(b"RIFF")
    assert _withdrawn_asset_offenders(tmp_path, digests) == [f"file exists: assets/{stem}-sm.webp"]
    (tmp_path / "assets" / f"{stem}-sm.webp").unlink()
    (tmp_path / "data.json").write_text(f'{{"hero": "/assets/{stem}-1200w.png"}}')
    assert _withdrawn_asset_offenders(tmp_path, digests) == ["reference in: data.json"]
    assert _withdrawn_asset_offenders(tmp_path, ()) == []  # mutation: an empty register catches nothing


# premerge-gate: structural gate that sweeps the repo tree (#2372)
