import pytest

from stylecut import schema
from stylecut.production import (DestructiveOperation, NOT_STARTED, PREFERRED_SELECTED, MULTIPLE_TAKES, READY,
                                 Production, ProductionError)


def make(n_songs=7, n_angles=5):
    p = Production.create("Spring Promo")
    songs = [p.add_song(f"Song {i}") for i in range(n_songs)]
    angles = [p.add_angle(f"Angle {i}") for i in range(n_angles)]
    return p, songs, angles


def test_dynamic_sizes_and_matrix():
    for ns, na in [(1, 1), (3, 2), (11, 6), (30, 3)]:
        p, songs, angles = make(ns, na)
        m = p.matrix()
        assert len(m) == ns and all(len(r) == na for r in m)
        assert all(c["status"] == NOT_STARTED for r in m for c in r)


def test_angle_first_next_missing():
    p, songs, angles = make(3, 2)
    order = []
    while (nxt := p.next_missing()) is not None:
        order.append((nxt["songId"], nxt["angleId"]))
        p.add_take(nxt["songId"], nxt["angleId"], asset_filename="x.mov")
    assert [a for _, a in order] == [angles[0]["angleId"]] * 3 + [angles[1]["angleId"]] * 3
    assert [s for s, _ in order[:3]] == [s["songId"] for s in songs]


def test_takes_never_overwrite_and_preferred():
    p, songs, angles = make(1, 1)
    s, a = songs[0]["songId"], angles[0]["angleId"]
    t1 = p.add_take(s, a, asset_filename="t1.mov")
    t2 = p.add_take(s, a, asset_filename="t2.mov")
    assert (t1["takeNumber"], t2["takeNumber"]) == (1, 2)
    assert p.cell_status(s, a)["status"] == MULTIPLE_TAKES
    p.set_preferred(t1["takeId"])
    assert p.cell_status(s, a)["status"] == PREFERRED_SELECTED
    p.reject_take(t2["takeId"])
    t3 = p.add_take(s, a, asset_filename="t3.mov")
    assert t3["takeNumber"] == 3  # rejected take numbers are not reused
    for t in (t1, t3):
        p.asset(t["assetId"])["transferState"] = "verified"
    assert p.cell_status(s, a)["status"] == READY


def test_rename_keeps_folder_and_ids():
    p, songs, angles = make(2, 1)
    sid, folder = songs[0]["songId"], songs[0]["folderName"]
    p.rename_song(sid, "Totally New Name")
    assert p.song(sid)["folderName"] == folder
    p.reorder_songs([songs[1]["songId"], sid])
    assert [s["songId"] for s in p.songs] == [songs[1]["songId"], sid]
    with pytest.raises(ProductionError):
        p.reorder_songs([sid])


def test_remove_requires_confirmation_and_keeps_record():
    p, songs, angles = make(2, 1)
    t = p.add_take(songs[0]["songId"], angles[0]["angleId"], asset_filename="a.mov")
    with pytest.raises(DestructiveOperation) as e:
        p.remove_song(songs[0]["songId"])
    assert t["takeId"] in e.value.affected
    p.remove_song(songs[0]["songId"], confirm=True)
    assert p.asset(t["assetId"])  # media record is never deleted
    assert p.doc["detached"][0]["takes"][0]["takeId"] == t["takeId"]
    p.check_integrity()


def test_shared_assets_and_restrictions():
    p, songs, angles = make(3, 1)
    intro = p.add_shared_asset("intro.mov", "intro", [songs[0]["songId"]])
    p.assign_shared(intro["assetId"], [songs[1]["songId"]])
    assert intro["sharedSongIds"] == [songs[0]["songId"], songs[1]["songId"]]
    t = p.add_take(songs[0]["songId"], angles[0]["angleId"], asset_filename="perf.mov")
    with pytest.raises(ProductionError):
        p.assign_shared(t["assetId"], [songs[1]["songId"]])


def test_bulk_import_layout_and_roundtrip(tmp_path):
    p = Production.create("Batch")
    created = p.bulk_import_songs(["/music/01 Intro Song.wav", "/music/Banger (final).mp3", "/music/Banger (final).wav"])
    assert [s["name"] for s in created] == ["01 Intro Song", "Banger (final)", "Banger (final)"]
    assert len({s["folderName"] for s in created}) == 3
    p.add_angle("Wide")
    p.ensure_folders(tmp_path)
    assert (tmp_path / "Songs" / created[0]["folderName"] / "Wide").is_dir()
    p.save(tmp_path)
    q = Production.load(tmp_path)
    assert q.doc == p.doc
    assert schema.errors("ProductionManifest", q.doc) == []


def test_schema_rejects_bad_ids():
    p, *_ = make(1, 1)
    p.songs[0]["songId"] = "song-1"
    assert schema.errors("ProductionManifest", p.doc)


def test_calibration_take_is_not_a_song_take():
    p, songs, angles = make(1, 1)
    s, a = songs[0]["songId"], angles[0]["angleId"]
    t = p.add_take(s, a, asset_filename="clap.mov")
    t["notes"] = "calibration: clap along to 1 s clicks"
    t["status"] = "needs_review"
    assert p.takes_for(s, a) == []
    assert p.cell_status(s, a)["status"] == NOT_STARTED
