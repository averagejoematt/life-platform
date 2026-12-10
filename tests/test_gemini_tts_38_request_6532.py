"""#6532: gemini-2.5-flash-preview-tts shuts down 2026-12-18; gemini-3.8-flash-tts refuses inline "Name:" prefixes
and a system instruction, and needs one text part per turn with ``speechMetadata.speaker`` (verified live 2026-12-06).

The sweep tests below pin the migration as a SET, not one specimen: no source, config, deploy, script, CDK, MCP, QA or
workflow file still names the retiring model (an env override or a second call site would bypass the new default), and
``lambdas/ai/gemini_tts.py`` stays the one module that reaches the Gemini API, so every podcast voice (the Panel, Episode 0,
``scripts/season_promote.py``, ``scripts/panel_recut.py``) is on whatever model it names."""

# premerge-gate: 6532: a repo-shape ratchet — os.walk sweeps of lambdas/, config/, deploy/, scripts/, cdk/, mcp/, qa/ and .github/ for the retiring Gemini TTS preview id and for any module other than ai/gemini_tts.py reaching the Gemini API. After 2026-12-18 that model 404s, so a PR that reintroduces it must red BEFORE merge, not on the next Sunday render.

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas"))

from ai import gemini_tts  # noqa: E402


def test_the_default_model_is_not_a_retiring_preview():
    assert "GEMINI_TTS_MODEL" in os.environ or gemini_tts.MODEL == "gemini-3.8-flash-tts"
    assert "preview" not in gemini_tts.MODEL


def test_each_turn_is_its_own_part_with_its_speaker_and_the_style(monkeypatch):
    sent = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"candidates": [{"content": {"parts": [{"inlineData": {"data": "AAAA"}}]}}]}).encode()

    def fake_urlopen(req, timeout=None):
        sent["url"] = req.full_url
        sent["body"] = json.loads(req.data)
        return _Resp()

    monkeypatch.setattr(gemini_tts, "_key", lambda: "k")
    monkeypatch.setattr(gemini_tts.urllib.request, "urlopen", fake_urlopen)
    turns = [{"speaker": "Elena", "line": "Hello there."}, {"speaker": "Eli", "line": "Hi."}]
    wav = gemini_tts.synthesize_dialogue(turns, {"Elena": "Aoede", "Eli": "Charon"}, "warm and relaxed")
    assert wav.startswith(b"RIFF")
    assert f"/models/{gemini_tts.MODEL}:generateContent" in sent["url"]
    body = sent["body"]
    assert "systemInstruction" not in body
    parts = body["contents"][0]["parts"]
    assert parts == [
        {"text": "Hello there.", "speechMetadata": {"speaker": "Elena", "style": "warm and relaxed"}},
        {"text": "Hi.", "speechMetadata": {"speaker": "Eli", "style": "warm and relaxed"}},
    ]
    voices = body["generationConfig"]["speechConfig"]["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]
    assert {v["speaker"] for v in voices} == {p["speechMetadata"]["speaker"] for p in parts}


def test_no_style_sends_no_style_key():
    parts = gemini_tts._parts([{"speaker": "Elena", "line": "x"}])
    assert parts == [{"text": "x", "speechMetadata": {"speaker": "Elena"}}]


ROOT = Path(__file__).resolve().parent.parent
#: The model Google shuts down on 2026-12-18 (AI Studio deprecation notice). Spelled once, here; tests/ is outside the sweep.
RETIRING_MODEL = "gemini-2.5-flash-preview-tts"
_SWEEP_ROOTS = ("lambdas", "config", "deploy", "scripts", "cdk", "mcp", "qa", ".github")
_SUFFIXES = {".py", ".json", ".sh", ".yml", ".yaml", ".ts", ".js", ".toml", ".txt", ".cfg", ".ini", ".command", ".map"}
#: Generated or vendored trees: cdk synth's staged bundle copies, node_modules, caches.
_SKIP_DIRS = {"_bundle_staging", "_mcp_staging", "cdk.out", "node_modules", "__pycache__", ".venv", ".pytest_cache"}
_GEMINI_API_HOST = "generativelanguage.googleapis.com"


def _swept_files() -> list[Path]:
    out: list[Path] = []
    for rel in _SWEEP_ROOTS:
        for dirpath, dirnames, filenames in os.walk(ROOT / rel):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            out += [Path(dirpath) / f for f in filenames if Path(f).suffix in _SUFFIXES]
    return out


def _hits(needle: str) -> list[str]:
    found = []
    for path in _swept_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if needle in text:
            found.append(str(path.relative_to(ROOT)))
    return sorted(found)


def test_the_sweep_sees_the_tts_module_and_its_call_sites():
    """Population floor: a sweep that walked nothing would pass the two tests below vacuously."""
    rel = {str(p.relative_to(ROOT)) for p in _swept_files()}
    for must in (
        "lambdas/ai/gemini_tts.py",
        "lambdas/emails/coach_panel_podcast_lambda.py",
        "lambdas/emails/panelcast_desk.py",
        "scripts/season_promote.py",
        "scripts/panel_recut.py",
    ):
        assert must in rel, f"the #6532 sweep has gone blind: {must} not found"


def test_no_call_site_names_the_retiring_tts_model():
    hits = _hits(RETIRING_MODEL)
    assert not hits, f"{RETIRING_MODEL} shuts down 2026-12-18 and is still named in: {hits}"


def test_gemini_tts_is_the_one_module_that_reaches_the_gemini_api():
    hits = _hits(_GEMINI_API_HOST)
    assert "lambdas/ai/gemini_tts.py" in hits, "the TTS module no longer names the Gemini API host — the sweep is stale"
    others = [h for h in hits if h != "lambdas/ai/gemini_tts.py"]
    assert not others, f"a second Gemini API call site bypasses gemini_tts.MODEL: {others}"
