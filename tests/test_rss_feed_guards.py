"""The chronicle feed's guards (scripts/v4_build_rss.py): an old newest post warns, a broken feed stops the build.

Each case runs the real builder on fake sources. A stop must also leave the last good feed files untouched."""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import v4_build_rss as rss  # noqa: E402

A = {"date": "2020-01-07", "title": "One", "url": "/journal/posts/week-01/", "excerpt": "First."}
B = {"date": "2020-01-14", "title": "Two", "url": "/journal/posts/week-02/", "excerpt": "Second."}


def _week(post=None, date=None, status="published"):
    return {"status": status, "date": date or (post or {}).get("date"), "url": (post or {}).get("url")}


@pytest.fixture
def build(monkeypatch, tmp_path):
    def run(posts, chapters):
        def fake(url, timeout=0):
            body = {rss.SRC: posts, rss.CHAPTERS_SRC: chapters}.get(url, {})
            if isinstance(body, Exception):
                raise body
            return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())

        monkeypatch.setattr(rss, "urlopen", fake)
        return rss.main()

    monkeypatch.setattr(rss, "_blog_posts", lambda: [])
    monkeypatch.setattr(rss, "_feature_posts", lambda: [])
    monkeypatch.setattr(rss, "OUT", tmp_path / "rss.xml")
    monkeypatch.setattr(rss, "OUT_ALIAS", tmp_path / "feed.xml")
    for f in ("rss.xml", "feed.xml"):
        (tmp_path / f).write_text("last good")
    run.dir = tmp_path
    return run


def _untouched(build):
    return all((build.dir / f).read_text() == "last good" for f in ("rss.xml", "feed.xml"))


def test_an_old_newest_post_warns_and_the_feed_is_built(build, capsys):
    held = {"status": "held", "date": None, "url": None}
    assert build({"posts": [A, B]}, {"weeks": [_week(A), _week(B), held]}) == 0
    assert "more than 45 days old" in capsys.readouterr().out
    assert (build.dir / "rss.xml").read_text().count("<item>") == 2


@pytest.mark.parametrize(
    "posts",
    [
        {"posts": []},
        [],
        {},
        {"posts": None},
        {"error": "Not found"},
        {"posts": [A, {**B, "title": ""}]},
        {"posts": [A, {**B, "date": "soon"}]},
        {"posts": [A, {**B, "date": None}]},
        {"posts": [A, {"date": "2020-01-14", "title": "No address"}]},
        {"posts": [A, "text"]},
    ],
)
def test_an_empty_or_malformed_source_stops_the_build(build, posts):
    with pytest.raises(SystemExit) as e:
        build(posts, {"weeks": []})
    assert e.value.code == 1 and _untouched(build)


@pytest.mark.parametrize("bad", [OSError("unreachable"), b"<html>not json</html>"])
@pytest.mark.parametrize("which", ["posts", "chapters"])
def test_an_unreachable_or_unreadable_source_stops_the_build(build, bad, which):
    with pytest.raises((OSError, ValueError)):
        build(*((bad, {"weeks": []}) if which == "posts" else ({"posts": [A]}, bad)))
    assert _untouched(build)


@pytest.mark.parametrize("chapters", [{}, [], {"weeks": None}, {"error": "unavailable"}])
def test_a_chapter_list_that_cannot_be_checked_stops_the_build(build, chapters):
    with pytest.raises(SystemExit):
        build({"posts": [A]}, chapters)
    assert _untouched(build)


@pytest.mark.parametrize("missing", [_week(B), _week(date="2020-01-14")])
def test_a_frozen_source_without_the_newest_chapter_stops_the_build(build, missing, capsys):
    with pytest.raises(SystemExit):
        build({"posts": [A]}, {"weeks": [_week(A), missing]})
    assert "2020-01-14" in capsys.readouterr().err and _untouched(build)


def test_removing_the_newest_chapter_on_purpose_is_allowed_once_named(build, monkeypatch):
    monkeypatch.setattr(rss, "REMOVED_CHAPTERS", {"2020-01-14": "taken down"})
    assert build({"posts": [A]}, {"weeks": [_week(A), _week(date="2020-01-14")]}) == 0


def test_an_older_chapter_removed_or_rotated_out_only_warns(build, capsys):
    assert build({"posts": [B]}, {"weeks": [_week(date="2020-01-07"), _week(B)]}) == 0
    assert "2020-01-07 is not in the feed" in capsys.readouterr().out


def test_retired_and_held_chapters_are_never_expected_or_named(build, capsys):
    weeks = [_week(A), _week(date="2020-01-14", status="retired"), _week(date="2020-01-21", status="held")]
    assert build({"posts": [A]}, {"weeks": weeks}) == 0
    out = capsys.readouterr()
    assert "2020-01-14" not in out.out + out.err and "2020-01-21" not in out.out + out.err


def test_a_badly_generated_feed_never_replaces_the_last_good_one(build):
    for posts in ([A, {**B, "url": A["url"]}], [{**A, "title": "bad \x00 character"}]):
        with pytest.raises(SystemExit):
            build({"posts": posts}, {"weeks": []})
        assert _untouched(build)


def test_no_removal_is_declared_without_a_reason():
    assert all(reason.strip() for reason in rss.REMOVED_CHAPTERS.values())
