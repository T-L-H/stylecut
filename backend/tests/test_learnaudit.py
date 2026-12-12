from types import SimpleNamespace

from stylecut import learnaudit


def _prod():
    return SimpleNamespace(songs=[{"songId": "ref", "name": "A"}, {"songId": "b", "name": "B"}],
                           takes=[{"songId": "b", "angleId": "wide", "status": "kept"}],
                           angle=lambda a: {"name": {"wide": "Wide", "close": "Close"}[a]})


def test_checks_report_learned_and_missing():
    blue = {"referenceSongId": "ref", "songInSec": 24.0, "warnings": [], "unsupported": [], "nests": [],
            "slots": [{"role": "performance", "angleId": "wide", "sourceTiming": "song_locked"},
                      {"role": "performance", "angleId": "close", "sourceTiming": "absolute"},
                      {"role": "text", "text": {"kind": "unreadable", "readable": False}}]}
    items = {i["id"]: i for i in learnaudit.checks(blue, _prod(), lyrics_doc=None, techniques=[],
                                                    session_snapshots=None, reused_items=None)}
    assert items["song"]["status"] == "learned"
    assert items["sync"]["status"] == "partial"
    assert items["lyrics"]["status"] == "missing"
    assert items["text-read"]["status"] == "partial"
    assert items["takes-b"]["status"] == "missing" and "Close" in items["takes-b"]["say"]


def test_ai_gaps_without_citations_are_dropped():
    class P:
        name, external = "fake", False

        def available(self):
            return True, "fake"

        def complete(self, system, user, schema):
            return {"summary": "ok", "extraGaps": [{"say": "real", "basedOn": ["w0"]}, {"say": "made up", "basedOn": ["zz"]}]}
    r = learnaudit.ai_pass([], ["a warning"], P())
    assert r["aiUsed"] and [g["say"] for g in r["extraGaps"]] == ["real"]
