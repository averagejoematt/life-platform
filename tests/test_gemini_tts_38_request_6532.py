"""#6532: gemini-2.5-flash-preview-tts shuts down 2026-12-18; gemini-3.8-flash-tts refuses inline "Name:" prefixes
and a system instruction, and needs one text part per turn with ``speechMetadata.speaker`` (verified live 2026-12-06)."""

import json
import os
import sys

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
