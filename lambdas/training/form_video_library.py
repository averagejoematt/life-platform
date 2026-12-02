"""form_video_library.py — the verified per-exercise video links the form follow-up email carries (#6497).

Owner feedback 2026-12-01 on the form email: "direct links rather than search queries". The links used to be each
allow-listed channel's SEARCH page for the exercise name (`config/form_video_channel_allowlist.json`, owner ruling R3,
"Keep all six" on #6014). This module reads a vetted library of SPECIFIC videos instead:

  * `config/form_video_library.json` — hand-curated, one entry per exercise he trains (his form-note movements first,
    then his most frequent lifts), each video stored with the YouTube oEmbed title and channel it was verified against
    and the day it was verified (`verified_on`). A URL goes in only after oEmbed confirmed the video exists, its title
    names the exercise (`title_match`, a substring of that title) and its channel is on the allowlist; no URL is guessed.
    The contract test holds every entry to that shape. Nothing is fetched at run time.
  * The allowlist still rules: a video whose channel the owner strikes from the allowlist is dropped from the next email
    (`links_for` filters by the allowlist it is handed — the S3 twin in the Lambda).
  * An exercise with no verified video gets the old channel search link, LABELLED as a search, never dressed as a video.

The library ships in the Lambda bundle (`deploy/build_bundle.py` stages it under config/, like the exercise library), so
the alert-digest role needs no new S3 grant; locally it is the repo file.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

LIBRARY_FILE = "form_video_library.json"
MAX_VIDEOS = 2
MAX_SEARCHES = 2
_CHANNEL_PREFIX = "https://www.youtube.com/@"
_VIDEO_PREFIXES = ("https://www.youtube.com/watch?v=", "https://www.youtube.com/shorts/")


def load_library(path: str | None = None) -> dict:
    """The library: the bundled / repo copy. {} when it cannot be read — the email then falls back to labelled searches."""
    try:
        if path is None:
            from common.repo_config import config_path

            path = config_path(LIBRARY_FILE)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001 — fail-soft: searches, never a guessed link
        logger.warning("form_video_library: read failed: %s", type(e).__name__)
        return {}


def _norm(s: Any) -> str:
    return " ".join(str(s or "").lower().split())


def _channel_ok(url: str) -> bool:
    """A channel PAGE on YouTube and nothing else: https://www.youtube.com/@<handle>."""
    rest = url[len(_CHANNEL_PREFIX) :] if url.startswith(_CHANNEL_PREFIX) else ""  # noqa: E203
    return bool(rest) and "/" not in rest


def video_url_ok(url: str) -> bool:
    """A single YouTube video (watch or shorts), https, no extra path or query beyond the id."""
    u = str(url or "")
    return any(u.startswith(p) and len(u) > len(p) and not any(c in u[len(p) :] for c in "/&?#") for p in _VIDEO_PREFIXES)


def allowed_channels(allowlist: dict) -> dict[str, str]:
    """{lower-cased channel url: display name} for the allowlist's channel pages."""
    out = {}
    for c in (allowlist or {}).get("channels") or []:
        url = str((c or {}).get("url") or "")
        if _channel_ok(url):
            out[url.lower()] = str(c.get("name") or url)
    return out


def entry_for(exercise: str, template_id: str, library: dict) -> dict | None:
    """The library entry for a movement: by Hevy template id first, then by exact (normalised) Hevy title."""
    entries = (library or {}).get("exercises") or {}
    tid = str(template_id or "")
    if tid:
        hit = next((e for e in entries.values() if tid in (e.get("template_ids") or [])), None)
        if hit is not None:
            return hit
    name = _norm(exercise)
    return next((e for e in entries.values() if name and name in {_norm(t) for t in e.get("titles") or []}), None)


def search_links(exercise: str, allowlist: dict, limit: int = MAX_SEARCHES) -> list[dict]:
    """Each allow-listed channel's own search for the exercise, labelled kind='search' (the fallback, in file order)."""
    query = quote(" ".join(str(exercise or "").split()))
    if not query:
        return []
    out = []
    for c in (allowlist or {}).get("channels") or []:
        url = str((c or {}).get("url") or "")
        if _channel_ok(url):
            out.append({"kind": "search", "channel": str(c.get("name") or url), "title": "", "url": f"{url}/search?query={query}"})
        if len(out) >= limit:
            break
    return out


def links_for(exercise: str, template_id: str, allowlist: dict, library: dict) -> list[dict]:
    """Up to MAX_VIDEOS verified videos ({kind: 'video', channel, title, url, verified_on}) from channels still on the
    allowlist; with none, up to MAX_SEARCHES labelled channel searches. Never a link the library or allowlist lacks."""
    channels = allowed_channels(allowlist)
    entry = entry_for(exercise, template_id, library) or {}
    videos = []
    for v in entry.get("videos") or []:
        url, ch = str(v.get("url") or ""), str(v.get("channel_url") or "").lower()
        if video_url_ok(url) and ch in channels and v.get("verified_on"):
            videos.append(
                {
                    "kind": "video",
                    "channel": channels[ch],
                    "title": str(v.get("oembed_title") or ""),
                    "url": url,
                    "verified_on": v["verified_on"],
                }
            )
        if len(videos) >= MAX_VIDEOS:
            break
    return videos or search_links(exercise, allowlist)
