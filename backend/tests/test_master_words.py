"""Type-tool words (Premiere's API cannot read or write them): StyleCut Bridge reads them on screen, master_word saves
them as the master's words and picks the new song's words; later plans treat them like readable text."""
import json

from stylecut import lyrics, workflows
from stylecut.production import Production


def setup(tmp_path):
    p = Production.create("Bench")
    ref, tgt = p.add_song("RockWitU"), p.add_song("movinoug")
    p.save(tmp_path)
    md = tmp_path / "Metadata"
    (md / "Lyrics").mkdir(parents=True, exist_ok=True)
    (md / "Lyrics" / f"{ref['songId']}.json").write_text(json.dumps(
        lyrics.parse_lrc("[00:10.00]I just wanna rock with you\n[00:14.00]all night\n", 30)))
    (md / "Lyrics" / f"{tgt['songId']}.json").write_text(json.dumps(
        lyrics.parse_lrc("[00:20.00]Moving on from all the noise\n[00:24.00]tonight\n", 40)))
    slot = {"slotId": "w1", "role": "text", "trackKind": "video", "name": "Graphic",
            "text": {"kind": "unreadable", "original": None, "readable": False, "uniformStyling": True},
            "start": {"absSec": 1.0, "songSec": 10.2}, "end": {"absSec": 1.5, "songSec": 10.7}}
    blue = {"referenceSongId": ref["songId"], "slots": [slot]}
    (md / "bp.json").write_text(json.dumps(blue))
    (md / "Reference.json").write_text(json.dumps({"blueprintPath": str(md / "bp.json")}))
    plan = {"targetSongId": tgt["songId"], "placements": [
        {"slotId": "w1", "role": "text", "startSec": 1.0, "endSec": 1.5,
         "text": {"text": None, "kind": "unreadable", "refSongSec": 10.2, "songSec": 20.2, "songEndSec": 20.7}}]}
    (md / "plan.json").write_text(json.dumps(plan))
    return md, blue


def test_a_word_read_on_screen_becomes_the_new_songs_word(tmp_path):
    md, blue = setup(tmp_path)
    r = workflows.master_word({"productionDir": str(tmp_path), "planPath": str(md / "plan.json"), "slotId": "w1",
                               "seen": "ROCK"})
    # "rock" is 3rd from the end of its line in the master -> 3rd from the end of the line sung here (in capitals)
    assert r["kind"] == "lyric_words" and r["text"] == "ALL" and r["changed"]
    saved = json.loads((md / "MasterWords.json").read_text())
    assert saved["w1"] == {"text": "ROCK", "source": "screen"}
    # later plans see the word as readable text
    b2 = workflows._with_master_words(tmp_path, blue)
    assert b2["slots"][0]["text"]["readable"] is True and b2["slots"][0]["text"]["kind"] == "lyric_words"


def test_screen_reading_tolerates_small_differences_and_keeps_other_words(tmp_path):
    md, _ = setup(tmp_path)
    # "WIT" on screen, "with" in the transcript
    r = workflows.master_word({"productionDir": str(tmp_path), "planPath": str(md / "plan.json"), "slotId": "w1",
                               "seen": "ROCK WIT"})
    assert r["kind"] == "lyric_words" and r["text"] == "ALL THE"
    # a word that is not sung stays as it is (BREAK, @handles...)
    (md / "MasterWords.json").unlink()
    r = workflows.master_word({"productionDir": str(tmp_path), "planPath": str(md / "plan.json"), "slotId": "w1",
                               "seen": "BREAK"})
    assert r["kind"] == "static" and r["text"] == "BREAK" and not r["changed"]
