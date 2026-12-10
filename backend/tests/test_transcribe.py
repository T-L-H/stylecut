import json

import pytest

from stylecut import lyrics, workflows
from stylecut.production import Production


WHISPER = {"segments": [
    {"start": 1.0, "end": 3.0, "text": "rather be homeless", "words": [
        {"word": " rather", "start": 1.0, "end": 1.4, "probability": 0.97},
        {"word": " be", "start": 1.4, "end": 1.6, "probability": 0.99},
        {"word": " homeless", "start": 1.6, "end": 2.4, "probability": 0.95}]},
    {"start": 3.2, "end": 5.0, "text": "get me any courage", "words": [
        {"word": " get", "start": 3.2, "end": 3.5, "probability": 0.8},
        {"word": " me", "start": 3.5, "end": 3.7, "probability": 0.7},
        {"word": " any", "start": 3.7, "end": 4.0, "probability": 0.3},
        {"word": " courage", "start": 4.0, "end": 4.8, "probability": 0.2}]}]}


def test_whisper_lines_carry_confidence_and_unsure_words():
    doc = lyrics.from_whisper(WHISPER, 10.0)
    assert [l["confidence"] for l in doc["lines"]] == ["high", "low"]
    assert doc["lines"][1]["unsureWords"] == [2, 3]
    assert doc["lines"][0]["end"] == pytest.approx(3.2)


def test_typed_fix_keeps_timing():
    doc = lyrics.from_whisper(WHISPER, 10.0)
    lyrics.fix_line(doc, 1, "get me in the cards")
    l = doc["lines"][1]
    assert l["text"] == "get me in the cards" and l["source"] == "user" and l["confidence"] == "high"
    assert l["words"][0]["start"] == pytest.approx(3.2) and l["words"][-1]["end"] == pytest.approx(l["end"])
    assert all(a["start"] < b["start"] for a, b in zip(l["words"], l["words"][1:]))
    with pytest.raises(ValueError):
        lyrics.fix_line(doc, 0, "   ")


def test_transcribe_questions_and_fix(tmp_path, monkeypatch):
    import numpy as np, soundfile as sf
    p = Production.create("T")
    s = p.add_song("Song")
    p.ensure_folders(tmp_path)
    rel = f"Songs/{s['folderName']}/Audio/a.wav"
    sf.write(tmp_path / rel, (0.1 * np.sin(np.arange(44100 * 8) / 20)).astype(np.float32), 44100)
    a = p.add_asset("song_audio", "a.wav", relativePath=rel, transferState="verified")
    s["audioAssetId"] = a["assetId"]
    p.save(tmp_path)
    monkeypatch.setattr(workflows, "transcriber_available", lambda: True)
    monkeypatch.setattr(workflows, "_whisper", lambda path: WHISPER)
    r = workflows.transcribe_song({"productionDir": str(tmp_path), "songId": s["songId"]})
    assert r["unsure"] == [1]
    q = workflows.lyric_questions({"productionDir": str(tmp_path), "songId": s["songId"], "mediaDir": str(tmp_path / "m")})
    assert [x["index"] for x in q["questions"]] == [1] and q["questions"][0]["unsureWords"] == ["any", "courage"]
    assert (tmp_path / "m" / q["questions"][0]["video"]).exists()
    # only the part of the song an edit uses
    assert workflows.lyric_questions({"productionDir": str(tmp_path), "songId": s["songId"], "mediaDir": str(tmp_path / "m"),
                                      "fromSec": 6.0})["questions"] == []
    workflows.fix_lyric_line({"productionDir": str(tmp_path), "songId": s["songId"], "index": 1,
                              "text": "get me in the cards", "expectText": "get me any courage"})
    doc = workflows.load_lyrics(tmp_path, s["songId"])
    assert doc["lines"][1]["text"] == "get me in the cards"
    # transcribing again keeps the creator's fix; supplied lyrics are never replaced
    r2 = workflows.transcribe_song({"productionDir": str(tmp_path), "songId": s["songId"], "force": False})
    assert workflows.load_lyrics(tmp_path, s["songId"])["lines"][1]["text"] == "get me in the cards" and r2["unsure"] == []
