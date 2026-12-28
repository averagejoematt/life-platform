"""The mobility timer page: unlisted, data-free, and speaking the same wire format as Python."""

# premerge-gate: a repo-shape check: the timer page is unlisted, sends nothing, and shares one wire format with Python

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("lambdas", "qa", "scripts"):
    sys.path.insert(0, os.path.join(ROOT, sub))

from training.mobility_catalog import load_catalog  # noqa: E402
from training.mobility_routine import from_result_code, to_fragment  # noqa: E402

SITE = os.path.join(ROOT, "site")
JS = os.path.join(SITE, "assets", "js")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def test_the_page_is_unlisted():
    import qa_manifest

    assert 'name="robots" content="noindex' in _read("site", "mobility", "index.html")
    assert "/mobility/" in qa_manifest.EXEMPT
    assert "Disallow: /mobility/" in _read("site", "robots.txt")
    for name in ("sitemap.xml", "sitemap-site.xml", "rss.xml", "feed.xml"):
        assert "/mobility" not in _read("site", name), name
    assert "/mobility" not in _read("redirects.map")


def test_the_page_sends_nothing_anywhere():
    for name in ("mobility_segments.js", "mobility_track.js", "mobility_live.js", "mobility_ui.js"):
        text = open(os.path.join(JS, name), encoding="utf-8").read()
        assert not re.search(r"sendBeacon|XMLHttpRequest|/api/|method:\s*[\"']POST|https?://", text), name
        assert len(re.findall(r"\bfetch\(", text)) == (1 if name == "mobility_track.js" else 0), name


def test_every_cue_the_timer_can_ask_for_exists():
    names = set(load_catalog()) | {"left", "right", "switch", "done", "tick", "chime"}
    for p in load_catalog().values():
        if p.dose_kind == "reps":
            names |= {f"reps_{n}" for n in range(p.minimum, p.maximum + 1)}
    missing = [n for n in sorted(names) if not os.path.isfile(os.path.join(SITE, "mobility", "audio", f"{n}.mp3"))]
    assert not missing, f"run scripts/mobility_make_audio.sh: {missing}"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_track_worker_parses():
    """It must live beside the page, outside the folder the site-wide parse gate scans (docs/qa/SURFACE_DRIFT_EXEMPTIONS.md)."""
    subprocess.run(["node", "--check", os.path.join(SITE, "mobility", "track-sw.js")], check=True, capture_output=True)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_javascript_and_python_speak_the_same_codes():
    from mobility_link import build

    routine = build(["pigeon:90", "cat-cow:10"], kind="hips", date="2026-12-30", seed=1)
    script = f"""
      import * as m from {json.dumps(os.path.join(JS, "mobility_segments.js"))};
      const r = await m.decodeFragment("#" + {json.dumps(to_fragment(routine))});
      const t = m.buildTimeline(r);
      let log = m.advance(m.newLog(r), t, 0, 40);
      const s = m.skipFrom(log, t, 40);
      log = m.finishSteps(m.advance(s.log, t, s.seekTo, t.total));
      log.steps[1].confirm = "m";
      console.log(await m.encodeResult(r, {{...log, started: "2026-12-30T18:00:00.000Z", ended: "2026-12-30T18:05:00.000Z"}}));
    """
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    back = from_result_code(out.stdout)
    assert to_fragment(back.routine) == to_fragment(routine)
    assert [(s.end, s.held_s, s.confirm) for s in back.steps] == [("skipped", 30, None), ("timer", 90, "modified"), ("timer", 60, None)]
