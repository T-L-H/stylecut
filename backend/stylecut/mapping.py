"""Footage mapping: which media replaces each blueprint slot for a target song.

Rules (non-negotiable):
  * performance slots map only to takes of the TARGET song and the same angle;
    another song's performance asset is used only if the asset has
    allowCrossSongReuse=True AND the user mapped it explicitly
  * shared slots reuse the same shared asset (no duplication) when it is
    assigned to the target song, or assigned to no song (= production-wide)
  * nothing is substituted at random; anything unresolved is reported missing
"""
from __future__ import annotations

from .production import Production
from .util import new_id


class MappingError(ValueError):
    pass


def auto_map(blueprint: dict, production: Production, target_song_id: str, overrides: dict | None = None,
             previous: dict | None = None) -> dict:
    overrides = overrides or {}
    target = production.song(target_song_id)
    entries = []
    for slot in blueprint["slots"]:
        ov = overrides.get(slot["slotId"])
        if ov is not None:
            entries.append(_override(slot, ov, production, target_song_id))
            continue
        entries.append(_auto(slot, production, target, target_song_id))
    return {"mappingId": (previous or {}).get("mappingId", new_id()), "blueprintId": blueprint["blueprintId"],
            "targetSongId": target_song_id, "entries": entries,
            "summary": _summary(entries)}


def _auto(slot: dict, production: Production, target: dict, target_song_id: str) -> dict:
    sid = slot["slotId"]
    role = slot["role"]
    if role == "performance":
        if not slot.get("angleId"):
            return _e(sid, None, None, "missing", "Reference clip's angle is unknown; map manually.", "manual_review")
        take = production.preferred_take(target_song_id, slot["angleId"])
        if take is None or not take.get("assetId"):
            angle = production.angle(slot["angleId"])["name"]
            return _e(sid, None, None, "missing", f"No take of '{target['name']}' for angle '{angle}'.", "manual_review")
        pref = take["status"] == "preferred"
        from .movement import sync_offset  # applied offset, else the phone's scheduled song start
        synced = sync_offset(take) is not None
        conf = "high" if pref and synced else "medium"
        reason = "preferred take" if pref else "latest non-rejected take (no preferred take marked)"
        if not synced and slot.get("sourceTiming") == "song_locked":
            conf = "manual_review"
            reason += "; take has no confirmed sync offset"
        return _e(sid, take["assetId"], take["takeId"], "mapped", reason, conf)
    if role == "shared":
        asset = production.asset_or_none(slot.get("sharedAssetId"))
        if asset is None:
            return _e(sid, None, None, "missing", "Shared asset no longer exists in the production.", "manual_review")
        songs = asset.get("sharedSongIds") or []
        if songs and target_song_id not in songs:
            return _e(sid, None, None, "missing",
                      f"Shared asset '{asset['originalFilename']}' is not assigned to this song. Assign it or choose a replacement.",
                      "manual_review")
        return _e(sid, asset["assetId"], None, "shared", "same shared asset", "high")
    if role == "song_audio":
        if not target.get("audioAssetId"):
            return _e(sid, None, None, "missing", "Target song has no audio file.", "manual_review")
        return _e(sid, target["audioAssetId"], None, "mapped", "target song audio", "high")
    if role == "text":
        return _e(sid, None, None, "mapped", "reference text layer reused (styling kept), words replaced per song", "high")
    if role == "reused":
        return _e(sid, None, None, "shared", "marked by you as the same in every song; the reference project item is reused",
                  "high", reuseProjectItemId=slot.get("projectItemId"))
    if role == "nest":
        return _e(sid, None, None, "shared", "nested sequence: copied for each song and rebuilt inside", "high")
    if role == "adjustment_layer":
        return _e(sid, None, None, "shared", "reuse the reference adjustment layer project item", "high",
                  reuseProjectItemId=slot.get("projectItemId"))
    # unmapped media (graphics, logos, footage imported outside StyleCut)
    return _e(sid, None, None, "manual", "Media is not part of the production; the reference project item is "
              "reused unchanged. Confirm this is not song-specific footage.", "manual_review",
              reuseProjectItemId=slot.get("projectItemId"))


def _override(slot: dict, ov: dict, production: Production, target_song_id: str) -> dict:
    sid = slot["slotId"]
    if ov.get("exclude"):
        return _e(sid, None, None, "excluded", "excluded by user", "high", userOverride=True)
    take_id = ov.get("takeId")
    asset_id = ov.get("assetId")
    if take_id:
        take = production.take(take_id)
        asset_id = take["assetId"]
    asset = production.asset(asset_id) if asset_id else None
    if asset is None:
        raise MappingError(f"Override for slot {sid} names no asset")
    if asset["kind"] == "performance":
        owner = next((t for t in production.takes if t.get("assetId") == asset["assetId"]), None)
        if owner and owner["songId"] != target_song_id and not asset.get("allowCrossSongReuse"):
            raise MappingError("Performance footage from another song cannot be reused unless the asset is "
                               "explicitly marked allowCrossSongReuse.")
        take_id = take_id or (owner["takeId"] if owner else None)
    extra = {"songLocked": True} if ov.get("songLocked") and take_id else {}
    return _e(sid, asset["assetId"], take_id, "manual", "user mapping", "high", userOverride=True, **extra)


def _e(slot_id, asset_id, take_id, status, reason, confidence, **extra) -> dict:
    d = {"slotId": slot_id, "assetId": asset_id, "takeId": take_id, "status": status, "reason": reason,
         "confidence": confidence, "userOverride": False}
    d.update(extra)
    return d


def _summary(entries: list[dict]) -> dict:
    out: dict = {}
    for e in entries:
        out[e["status"]] = out.get(e["status"], 0) + 1
    out["needsReview"] = sum(1 for e in entries if e["confidence"] == "manual_review")
    return out
