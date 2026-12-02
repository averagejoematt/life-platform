#!/usr/bin/env python3
"""scripts/verify_form_video_library.py — re-verify every video in config/form_video_library.json against YouTube oEmbed (#6497).

The form follow-up email links SPECIFIC videos only after they were verified (`lambdas/training/form_video_library.py`).
This is the verification, and the way an entry is added or re-checked: for each video it calls

    https://www.youtube.com/oembed?url=<video url>&format=json

and requires (1) HTTP 200 JSON — the video exists and is public; (2) `author_url` equal (case-insensitive) to the entry's
`channel_url`, which must be a channel on config/form_video_channel_allowlist.json; (3) the entry's `title_match` to be
a substring of the live oEmbed title — the video is about that exercise. Read-only: it prints a report and exits 1 on any
failure. With `--stamp`, a run where EVERY video passes rewrites each video's `oembed_title` and `verified_on` (today,
UTC) in the repo file — a reviewed PR, never a runtime edit.

Usage:
    python3 scripts/verify_form_video_library.py            # verify, report, exit 1 on any failure
    python3 scripts/verify_form_video_library.py --stamp    # verify and re-stamp verified_on (all must pass)
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "config" / "form_video_library.json"
CHANNELS_FILE = ROOT / "config" / "form_video_channel_allowlist.json"
OEMBED = "https://www.youtube.com/oembed?format=json&url="


def oembed(url: str, timeout: float = 15.0) -> dict | None:
    """The oEmbed record for one video, or None when YouTube does not return 200 JSON (removed, private, bad id)."""
    req = urllib.request.Request(OEMBED + urllib.parse.quote(url, safe=""), headers={"User-Agent": "form-video-verify/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — a fixed https endpoint
            return json.loads(r.read()) if r.status == 200 else None
    except (urllib.error.URLError, ValueError, TimeoutError):
        return None


def check_video(video: dict, allowed: set[str], fetch=None) -> tuple[bool, str, dict | None]:
    """(ok, reason, oEmbed record) for one library video. `fetch` defaults to the live `oembed` (a test passes a fake)."""
    fetch = fetch or oembed
    ch = str(video.get("channel_url") or "").lower()
    if ch not in allowed:
        return False, f"channel {ch!r} is not on the allowlist", None
    rec = fetch(str(video.get("url") or ""))
    if rec is None:
        return False, "oEmbed did not return 200 JSON (removed, private or a bad id)", None
    if str(rec.get("author_url") or "").lower() != ch:
        return False, f"oEmbed author_url {rec.get('author_url')!r} is not {ch!r}", rec
    if str(video.get("title_match") or "").lower() not in str(rec.get("title") or "").lower() or not video.get("title_match"):
        return False, f"title_match {video.get('title_match')!r} not in oEmbed title {rec.get('title')!r}", rec
    return True, "ok", rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stamp", action="store_true", help="re-stamp oembed_title + verified_on when every video passes")
    args = ap.parse_args(argv)
    lib = json.loads(LIBRARY.read_text())
    allowed = {str(c["url"]).lower() for c in json.loads(CHANNELS_FILE.read_text())["channels"]}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    bad = 0
    for key, entry in lib["exercises"].items():
        for v in entry.get("videos") or []:
            ok, why, rec = check_video(v, allowed)
            print(f"{'PASS' if ok else 'FAIL'}  {key:32s} {v['url']}  {why if not ok else rec.get('title')}")
            bad += 0 if ok else 1
            if ok and args.stamp:
                v["oembed_title"], v["verified_on"] = rec["title"], today
    print(f"{bad} failure(s)")
    if args.stamp and not bad:
        LIBRARY.write_text(json.dumps(lib, indent=1, ensure_ascii=False) + "\n")
        print(f"stamped {LIBRARY.relative_to(ROOT)} verified_on={today}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
