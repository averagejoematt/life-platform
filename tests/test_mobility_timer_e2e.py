"""The timer page in a real browser, under the site's security policy: start, pause, end, resume, repeat, fall back.

Playwright is a layer-only dependency: without it, or without its browser, this file skips.
"""

import functools
import http.server
import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import Error, sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))

from training.mobility_routine import Routine, Step, from_result_code, timer_url  # noqa: E402

CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
NONE = '[0, \'{"pos": 0, "steps": [{"held": 0}, {"held": 0}, {"held": 0}]}\']'  # nothing saved yet
LOG = f"JSON.parse((Object.entries(localStorage).find(([k]) => k.startsWith('mobility-')) || {NONE})[1])"
READY = "#start:not([disabled])"
ENGINE = os.environ.get("MOBILITY_BROWSER", "chromium")


class Site(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture(scope="module")
def base():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Site, directory=str(ROOT / "site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://localhost:{server.server_port}/mobility/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        try:
            args = {"args": ["--autoplay-policy=no-user-gesture-required"]} if ENGINE == "chromium" else {}
            b = getattr(p, ENGINE).launch(**args)
        except Error as e:
            pytest.skip(f"no browser: {e}")
        yield b
        b.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    p = context.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    yield p
    context.close()
    assert not errors


def link(base, hold=4, session="0123456789ab"):
    steps = (
        Step("pigeon", "Pigeon", "left", hold, None, hold, 1, ""),
        Step("pigeon", "Pigeon", "right", hold, None, hold, 1, ""),
        Step("childs-pose", "Child’s Pose", "both", hold, None, hold, 1, ""),
    )
    return timer_url(Routine(session, "2026-12-30", "hips", "express", "standalone", steps), base)


def until(page, script, seconds=15):
    """Poll from here: the page's own policy rightly refuses the eval that wait_for_function needs."""
    end = time.monotonic() + seconds
    while not page.evaluate(script):
        assert time.monotonic() < end, f"never true: {script}"
        page.wait_for_timeout(50)


def result(page):
    until(page, "document.getElementById('code').value.startsWith('d=')")
    return from_result_code(page.input_value("#code"))


@pytest.mark.parametrize("mode", ["track", "live"])
def test_a_private_pose_plays_and_its_name_never_leaves_the_phone(page, base, mode):
    asked = []
    page.on("request", lambda r: asked.append(r.url))
    steps = (Step("own-made-up", "Made Up", "left", 2, None, 2, 1, ""), Step("own-made-up", "Made Up", "right", 2, None, 2, 1, ""))
    page.goto(timer_url(Routine("0123456789ac", "2026-12-30", "hips", "express", "standalone", steps), base))
    page.select_option("#mode", mode)
    page.wait_for_selector(READY)
    page.click("#start")
    until(page, "document.getElementById('pose').textContent === 'Made Up'")
    done = result(page)
    assert [s.end for s in done.steps] == ["timer", "timer"]
    assert asked and not any("own-" in url.split("#")[0] for url in asked)


@pytest.mark.parametrize("mode", ["track", "live"])
def test_a_session_with_a_pause_a_skip_and_a_reload(page, base, mode):
    page.goto(link(base))
    page.select_option("#mode", mode)
    page.wait_for_selector(READY)
    page.click("#start")
    until(page, f"{LOG}.steps[0].held > 1")
    page.click("#toggle")
    until(page, "document.getElementById('toggle').textContent === 'Resume'")
    held = page.evaluate(LOG)["steps"][0]["held"]
    page.wait_for_timeout(800)
    assert page.evaluate(LOG)["steps"][0]["held"] == held  # a pause is never counted
    page.reload()
    page.select_option("#mode", mode)
    page.wait_for_selector("#resume:not([disabled])")
    page.click("#resume")
    page.wait_for_timeout(300)
    page.click("#skip")
    page.wait_for_selector("#end:not([hidden])", timeout=25000)
    done = result(page)
    assert [s.end for s in done.steps] == ["skipped", "timer", "timer"] and done.confirmed is None
    page.click("#all-done")
    until(page, f"{LOG}.steps[1].confirm === 'd'")
    page.wait_for_timeout(200)
    assert result(page).confirmed is True


def test_ending_by_mistake_can_be_resumed(page, base):
    page.goto(link(base, hold=20))
    page.wait_for_selector(READY)
    page.click("#start")
    until(page, f"{LOG}.steps[0].held > 1")
    page.click("#stop")
    first = result(page)
    assert [s.end for s in first.steps] == ["abandoned"] * 3
    page.click("#carry-on")
    page.wait_for_selector("#resume:not([disabled])")
    page.click("#resume")
    until(page, f"{LOG}.steps[0].held > 2.5")
    page.click("#skip")
    page.click("#stop")
    page.wait_for_selector("#end:not([hidden])")
    page.wait_for_timeout(200)
    second = result(page)
    assert second.started_at == first.started_at and second.ended_at > first.ended_at
    assert [s.end for s in second.steps] == ["skipped", "abandoned", "abandoned"]


def test_a_finished_link_can_be_done_again_without_losing_an_uncopied_result(page, base):
    page.goto(link(base, hold=20))
    page.wait_for_selector(READY)
    page.click("#start")
    page.wait_for_timeout(500)
    page.click("#stop")
    first = result(page)
    page.goto("about:blank")
    page.goto(link(base, hold=20))
    page.wait_for_selector("#end:not([hidden])")
    page.click("#again")
    assert page.is_visible("#end") and "again" in page.inner_text("#copied")  # not copied yet, so it asks once
    page.click("#again")
    page.wait_for_selector(READY)
    page.click("#start")
    page.wait_for_timeout(500)
    page.click("#stop")
    page.wait_for_selector("#end:not([hidden])")
    page.wait_for_timeout(200)
    assert result(page).started_at > first.started_at


def test_a_late_locked_phone_track_never_takes_over_a_running_session(page, base):
    page.add_init_script(
        "const o = caches.open.bind(caches); caches.open = async (n) => { await new Promise((r) => setTimeout(r, 1500)); return o(n); };"
    )
    page.goto(link(base, hold=30))
    until(page, "document.getElementById('status').textContent.length > 0")
    page.wait_for_timeout(400)
    page.select_option("#mode", "live")
    page.wait_for_selector(READY)
    page.click("#start")
    page.wait_for_timeout(3500)
    assert page.inner_text("#toggle") == "Pause" and page.evaluate(LOG)["steps"][0]["held"] > 1.5


def test_resume_works_in_the_fallback_mode(page, base):
    page.goto(link(base, hold=20))
    page.wait_for_selector(READY)
    page.click("#start")
    until(page, f"{LOG}.steps[0].held > 1")
    page.goto("about:blank")
    page.add_init_script("ServiceWorkerContainer.prototype.register = () => Promise.reject(new Error('refused'));")
    page.goto(link(base, hold=20))
    until(page, "document.getElementById('status').textContent.includes('other mode')")
    assert page.is_disabled("#resume")
    page.select_option("#mode", "live")
    page.wait_for_selector("#resume:not([disabled])")


def test_a_dropped_seek_on_resume_credits_nothing_it_did_not_play(page, base):
    """Safari can ignore a seek made before the first play."""
    page.goto(link(base, hold=30))
    page.wait_for_selector(READY)
    page.click("#start")
    page.wait_for_timeout(500)
    page.goto("about:blank")
    page.add_init_script("""
      const d = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'currentTime');
      Object.defineProperty(HTMLMediaElement.prototype, 'currentTime', {get: d.get, set(v) { if (this.__played) d.set.call(this, v); }});
      const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () { return play.call(this).then(() => { this.__played = true; }); };
      const k = Object.keys(localStorage).find((x) => x.startsWith('mobility-'));
      const l = JSON.parse(localStorage[k]);
      l.pos = 40; l.steps[0] = {held: 0, end: 's', confirm: null}; l.steps[1] = {held: 8, end: null, confirm: null};
      localStorage[k] = JSON.stringify(l);""")  # fmt: skip
    page.goto(link(base, hold=30))
    page.wait_for_selector("#resume:not([disabled])")
    page.click("#resume")
    page.wait_for_timeout(1500)
    log = page.evaluate(LOG)
    assert log["steps"][0]["held"] == 0 and 8 < log["steps"][1]["held"] < 11 and log["pos"] > 40


def test_live_mode_pauses_when_its_sound_is_interrupted(page, base):
    page.add_init_script(
        "const A = AudioContext; window.AudioContext = class extends A { constructor(...a) { super(...a); window.ctx = this; } };"
    )
    page.goto(link(base, hold=30))
    page.select_option("#mode", "live")
    page.wait_for_selector(READY)
    page.click("#start")
    until(page, f"{LOG}.steps[0].held > 1")
    page.evaluate("window.ctx.suspend()")
    until(page, "document.getElementById('toggle').textContent === 'Resume'", seconds=2)
    held = page.evaluate(LOG)["steps"][0]["held"]
    page.wait_for_timeout(700)
    assert page.evaluate(LOG)["steps"][0]["held"] == held
    page.click("#toggle")
    until(page, f"{LOG}.steps[0].held > {held} + 0.5")
    assert re.match(r"\d:\d\d", page.inner_text("#count"))
