"""tests/test_panel_episodes_fail_closed_6136.py — #6136: an unreadable episodes.json is never overwritten.

Every Panel writer of `generated/panelcast/episodes.json` is a read-modify-write: `_set_pending` (the pending
marker), `_run_intro` / `_run_weekly` / the desk publish (the episode list), retire/unretire (the `retired` line).
Each one used to read the index under a bare `except Exception` and carry on with an EMPTY list, so one failed read
(AccessDenied, throttling, a torn body) rewrote the public index with no episodes in it. A missing object is still
a legitimate first write; any other failure now raises from `panelcast_retire.episodes_doc` and nothing is put.

Offline: an in-memory S3 stub that records every put — no AWS, no Bedrock, no TTS.
"""

import ast
import io
import json
import os
import sys

import pytest

os.environ.setdefault("TABLE_NAME", "life-platform")
os.environ.setdefault("S3_BUCKET", "matthew-life-platform")
os.environ.setdefault("AWS_REGION", "us-west-2")

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lambdas"))
sys.path.insert(0, os.path.join(_REPO, "lambdas", "emails"))

from emails import (
    coach_panel_podcast_lambda as panel,  # noqa: E402
    panelcast_retire,  # noqa: E402
)

EP_KEY = f"{panel.PREFIX}/episodes.json"


def _client_error(code):
    err = Exception(f"An error occurred ({code}) when calling the GetObject operation")
    err.response = {"Error": {"Code": code}}
    return err


class _S3:
    """get_object raises `code` for episodes.json (or serves `body`); every write is recorded."""

    def __init__(self, code=None, body=None):
        self.code, self.body = code, body
        self.puts, self.deletes = [], []

    def get_object(self, Bucket, Key, **kw):
        if Key == EP_KEY and self.code:
            raise _client_error(self.code)
        if Key == EP_KEY and self.body is not None:
            return {"Body": io.BytesIO(self.body)}
        raise _client_error("NoSuchKey")

    def put_object(self, **kw):
        self.puts.append(kw["Key"])

    def delete_object(self, **kw):
        self.deletes.append(kw["Key"])


class _Log:
    def __init__(self):
        self.lines = []

    def _rec(self, msg, *args, **kw):
        self.lines.append(msg % args if args else msg)

    info = warning = error = debug = _rec


@pytest.fixture
def wired(monkeypatch):
    log = _Log()
    monkeypatch.setattr(panel, "logger", log)
    monkeypatch.setattr(panel, "_invalidate_cdn", lambda: None)

    def _install(s3):
        monkeypatch.setattr(panel, "s3", s3)
        return s3

    return _install, log


def test_set_pending_never_rewrites_an_unreadable_index(wired):
    install, log = wired
    offenders = []
    for code in ("AccessDenied", "SlowDown", "InternalError"):
        s3 = install(_S3(code=code))
        log.lines.clear()
        panel._set_pending(9, "held_for_review", "held")  # fail-open: must not raise into the run
        if s3.puts or not any("PANELCAST-EPISODES-UNREADABLE" in ln and code in ln for ln in log.lines):
            offenders.append((code, s3.puts, log.lines[:]))
    assert offenders == [], f"an unreadable episodes.json was overwritten or not named: {offenders}"


def test_set_pending_never_rewrites_a_torn_index(wired):
    install, log = wired
    s3 = install(_S3(body=b'{"episodes": [{"week": 1'))
    panel._set_pending(9, "held_for_review", "held")
    assert s3.puts == []
    assert any("PANELCAST-EPISODES-UNREADABLE" in ln for ln in log.lines), log.lines


def test_set_pending_first_write_on_a_missing_index(wired):
    install, log = wired
    s3 = install(_S3())  # NoSuchKey — the first write is legitimate
    panel._set_pending(9, "held_for_review", "held")
    assert s3.puts == [EP_KEY]
    assert not any("UNREADABLE" in ln for ln in log.lines)


def test_set_pending_keeps_the_episodes_it_read(wired, monkeypatch):
    install, _ = wired
    s3 = install(_S3(body=json.dumps({"episodes": [{"week": 3}, {"week": 2}]}).encode()))
    written = []
    monkeypatch.setattr(s3, "put_object", lambda **kw: written.append(json.loads(kw["Body"])))
    panel._set_pending(4, "held_for_review", "held")
    assert [e["week"] for e in written[0]["episodes"]] == [3, 2] and written[0]["pending"]["week"] == 4


def test_episodes_doc_raises_on_a_non_index_body(wired):
    install, _ = wired
    install(_S3(body=b'["not", "an", "index"]'))
    with pytest.raises(ValueError):
        panelcast_retire.episodes_doc(vars(panel))


def test_unretire_refuses_before_the_marker_goes(wired):
    install, _ = wired
    s3 = install(_S3(code="AccessDenied"))
    out = panelcast_retire.route({"week": 5, "unretire": True}, False, vars(panel))
    assert out["statusCode"] == 500
    assert s3.puts == [] and s3.deletes == [], "unretire must leave the marker and the index as they were"


def test_retire_refuses_before_any_write(wired, monkeypatch):
    install, _ = wired
    s3 = install(_S3(code="AccessDenied"))
    monkeypatch.setattr(panel, "_episode_published", lambda w: False)
    monkeypatch.setattr(panel, "_read_hold", lambda w: {})
    out = panelcast_retire.route({"week": 5, "retire": True}, False, vars(panel))
    assert out["statusCode"] == 500
    assert s3.puts == [] and s3.deletes == []


# The intro, weekly and desk publish paths reach the read only after audio synthesis, so they are held by the
# source: no function that WRITES episodes.json may read it except through episodes_doc. The two remaining direct
# readers are read-only (the published check and the notify test).
_MODULES = ("coach_panel_podcast_lambda.py", "panelcast_desk.py", "panelcast_retire.py")
_READ_ONLY_DIRECT_READERS = {"_episode_published", "lambda_handler", "episodes_doc"}


def test_every_episodes_writer_reads_through_episodes_doc():
    offenders = []
    for name in _MODULES:
        tree = ast.parse(open(os.path.join(_REPO, "lambdas", "emails", name), encoding="utf-8").read())
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            direct = any(
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "get_object"
                and "episodes.json" in ast.unparse(n)
                for n in ast.walk(fn)
            )
            if direct and fn.name not in _READ_ONLY_DIRECT_READERS:
                offenders.append(f"{name}::{fn.name}")
    assert offenders == [], f"read episodes.json through panelcast_retire.episodes_doc (#6136): {offenders}"
