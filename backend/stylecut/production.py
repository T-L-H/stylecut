"""Dynamic production management.

The production manifest (Production.json) is the shared contract between the
iPhone app, the Mac Bridge and the Premiere panel. Nothing here assumes a
number of songs, angles, takes or assets. Identities are UUIDs; display order is
array order; folder names are fixed at creation so renames never move media.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import SCHEMA_VERSION, schema
from .util import atomic_write_json, new_id, now_iso, read_json, slugify, unique_name

MANIFEST_NAME = "Production.json"

# Recording matrix cell statuses (spec 4.1)
NOT_STARTED = "not_started"
RECORDING = "recording"
RECORDED = "recorded"
MULTIPLE_TAKES = "multiple_takes"
PREFERRED_SELECTED = "preferred_take_selected"
NEEDS_REVIEW = "needs_review"
IMPORTED = "imported"
READY = "ready_for_editing"



def is_calibration(take: dict) -> bool:
    """The phone marks clap-along takes (for measuring headphone delay) in their notes."""
    return "calibration" in (take.get("notes") or "").lower()

class ProductionError(ValueError):
    pass


class DestructiveOperation(ProductionError):
    """Raised when an operation would orphan media and was not confirmed."""

    def __init__(self, message: str, affected: list[str]):
        super().__init__(message)
        self.affected = affected


@dataclass
class Production:
    doc: dict

    # ---------- construction / IO ----------
    @classmethod
    def create(cls, name: str, *, aspect_ratio: tuple[int, int] | None = (9, 16), notes: str = "") -> "Production":
        if not name.strip():
            raise ProductionError("Production name is required")
        ts = now_iso()
        prod = {
            "productionId": new_id(),
            "name": name.strip(),
            "createdAt": ts,
            "updatedAt": ts,
            "notes": notes,
            "folderName": slugify(name, "Production"),
        }
        if aspect_ratio:
            prod["defaultAspectRatio"] = {"width": aspect_ratio[0], "height": aspect_ratio[1]}
        return cls({"schemaVersion": SCHEMA_VERSION, "production": prod, "songs": [], "angles": [],
                    "takes": [], "assets": [], "recordingSessions": []})

    @classmethod
    def load(cls, path: str | Path) -> "Production":
        path = Path(path)
        if path.is_dir():
            path = path / MANIFEST_NAME
        doc = migrate(read_json(path))
        schema.validate("ProductionManifest", doc)
        return cls(doc)

    def save(self, folder: str | Path) -> Path:
        self.check_integrity()
        schema.validate("ProductionManifest", self.doc)
        p = Path(folder) / MANIFEST_NAME
        atomic_write_json(p, self.doc)
        return p

    def _touch(self) -> None:
        self.doc["production"]["updatedAt"] = now_iso()

    # ---------- lookups ----------
    @property
    def id(self) -> str:
        return self.doc["production"]["productionId"]

    @property
    def songs(self) -> list[dict]:
        return self.doc["songs"]

    @property
    def angles(self) -> list[dict]:
        return self.doc["angles"]

    @property
    def takes(self) -> list[dict]:
        return self.doc["takes"]

    @property
    def assets(self) -> list[dict]:
        return self.doc["assets"]

    def song(self, song_id: str) -> dict:
        return _find(self.songs, "songId", song_id, "song")

    def angle(self, angle_id: str) -> dict:
        return _find(self.angles, "angleId", angle_id, "angle")

    def take(self, take_id: str) -> dict:
        return _find(self.takes, "takeId", take_id, "take")

    def asset(self, asset_id: str) -> dict:
        return _find(self.assets, "assetId", asset_id, "asset")

    def asset_or_none(self, asset_id: str | None) -> dict | None:
        if not asset_id:
            return None
        return next((a for a in self.assets if a["assetId"] == asset_id), None)

    # ---------- songs ----------
    def add_song(self, name: str, *, original_filename: str | None = None, **fields: Any) -> dict:
        if not name.strip():
            raise ProductionError("Song name is required")
        taken = {s.get("folderName") for s in self.songs}
        song = {
            "songId": new_id(),
            "name": name.strip(),
            "folderName": unique_name(slugify(name, "Song"), taken),
            "originalFilename": original_filename,
            "audioAssetId": None,
            "durationSec": None,
            "sampleRate": None,
            "channelCount": None,
            "bpm": None,
            "musicalKey": None,
            "notes": "",
            "referenceStatus": "none",
            "replicationStatus": "none",
        }
        song.update(fields)
        self.songs.append(song)
        self._touch()
        return song

    def bulk_import_songs(self, filenames: Iterable[str]) -> list[dict]:
        """Create one song per audio file, named from the filename (renameable later)."""
        out = []
        for fn in filenames:
            stem = Path(fn).stem
            song = self.add_song(stem, original_filename=Path(fn).name)
            asset = self.add_asset("song_audio", Path(fn).name)
            song["audioAssetId"] = asset["assetId"]
            out.append(song)
        return out

    def rename_song(self, song_id: str, name: str) -> None:
        if not name.strip():
            raise ProductionError("Song name is required")
        self.song(song_id)["name"] = name.strip()  # folderName intentionally unchanged
        self._touch()

    def reorder_songs(self, ordered_ids: list[str]) -> None:
        self.doc["songs"] = _reorder(self.songs, "songId", ordered_ids)
        self._touch()

    def replace_song_audio(self, song_id: str, filename: str) -> dict:
        """Attach a new audio asset. The previous asset is kept (never deleted)."""
        song = self.song(song_id)
        asset = self.add_asset("song_audio", Path(filename).name)
        song["audioAssetId"] = asset["assetId"]
        song["originalFilename"] = Path(filename).name
        for k in ("durationSec", "sampleRate", "channelCount", "bpm"):
            song[k] = None  # stale analysis must be recomputed
        self._touch()
        return asset

    def remove_song(self, song_id: str, *, confirm: bool = False) -> dict:
        """Remove a song entry. Its takes and media are detached, never deleted.

        Without confirm=True, raises DestructiveOperation listing affected takes.
        """
        song = self.song(song_id)
        affected = [t["takeId"] for t in self.takes if t["songId"] == song_id]
        shared = [a["assetId"] for a in self.assets if song_id in a.get("sharedSongIds", [])]
        if (affected or shared) and not confirm:
            raise DestructiveOperation(
                f"Song '{song['name']}' has {len(affected)} take(s) and {len(shared)} shared assignment(s).",
                affected + shared)
        self.doc["songs"] = [s for s in self.songs if s["songId"] != song_id]
        detached = []
        for t in [t for t in self.takes if t["songId"] == song_id]:
            self.takes.remove(t)
            detached.append(t)
        for a in self.assets:
            if song_id in a.get("sharedSongIds", []):
                a["sharedSongIds"].remove(song_id)
        self.doc.setdefault("detached", []).append({"kind": "song", "entity": song, "takes": detached, "at": now_iso()})
        self._touch()
        return song

    # ---------- angles ----------
    def add_angle(self, name: str, *, description: str = "", instructions: str = "", **fields: Any) -> dict:
        if not name.strip():
            raise ProductionError("Angle name is required")
        taken = {a.get("folderName") for a in self.angles}
        angle = {
            "angleId": new_id(),
            "name": name.strip(),
            "folderName": unique_name(slugify(name, "Angle"), taken),
            "description": description,
            "referenceImageAssetId": None,
            "filmingInstructions": instructions,
            "cameraSettings": {},
        }
        angle.update(fields)
        self.angles.append(angle)
        self._touch()
        return angle

    def rename_angle(self, angle_id: str, name: str) -> None:
        if not name.strip():
            raise ProductionError("Angle name is required")
        self.angle(angle_id)["name"] = name.strip()
        self._touch()

    def reorder_angles(self, ordered_ids: list[str]) -> None:
        self.doc["angles"] = _reorder(self.angles, "angleId", ordered_ids)
        self._touch()

    def set_angle_reference_image(self, angle_id: str, filename: str) -> dict:
        asset = self.add_asset("reference_image", Path(filename).name)
        self.angle(angle_id)["referenceImageAssetId"] = asset["assetId"]
        self._touch()
        return asset

    def remove_angle(self, angle_id: str, *, confirm: bool = False) -> dict:
        angle = self.angle(angle_id)
        affected = [t["takeId"] for t in self.takes if t["angleId"] == angle_id]
        if affected and not confirm:
            raise DestructiveOperation(f"Angle '{angle['name']}' has {len(affected)} take(s).", affected)
        self.doc["angles"] = [a for a in self.angles if a["angleId"] != angle_id]
        detached = [t for t in self.takes if t["angleId"] == angle_id]
        self.doc["takes"] = [t for t in self.takes if t["angleId"] != angle_id]
        self.doc.setdefault("detached", []).append({"kind": "angle", "entity": angle, "takes": detached, "at": now_iso()})
        self._touch()
        return angle

    # ---------- assets ----------
    def add_asset(self, kind: str, original_filename: str, **fields: Any) -> dict:
        asset = {
            "assetId": new_id(),
            "kind": kind,
            "category": "performance" if kind == "performance" else "other",
            "originalFilename": original_filename,
            "relativePath": None,
            "sha256": None,
            "byteSize": None,
            "durationSec": None,
            "video": None,
            "audio": None,
            "sharedSongIds": [],
            "allowCrossSongReuse": False,
            "transferState": "on_device",
            "premiereProjectItemIds": [],
            "createdAt": now_iso(),
        }
        asset.update(fields)
        self.assets.append(asset)
        self._touch()
        return asset

    def add_shared_asset(self, original_filename: str, category: str, song_ids: Iterable[str] = ()) -> dict:
        ids = list(dict.fromkeys(song_ids))
        for sid in ids:
            self.song(sid)
        return self.add_asset("shared", original_filename, category=category, sharedSongIds=ids)

    def assign_shared(self, asset_id: str, song_ids: Iterable[str]) -> None:
        asset = self.asset(asset_id)
        if asset["kind"] != "shared":
            raise ProductionError("Only shared assets can be assigned to multiple songs; "
                                  "use allow_cross_song_reuse for an explicit performance override")
        for sid in song_ids:
            self.song(sid)
            if sid not in asset["sharedSongIds"]:
                asset["sharedSongIds"].append(sid)
        self._touch()

    def mark_take_as_shared(self, take_id: str, category: str, song_ids: Iterable[str]) -> dict:
        """Reclassify a take's asset as shared footage (e.g. a cinematic intro filmed during a song)."""
        take = self.take(take_id)
        asset = self.asset(take["assetId"])
        asset["kind"] = "shared"
        asset["category"] = category
        asset["sharedSongIds"] = list(dict.fromkeys([take["songId"], *song_ids]))
        self._touch()
        return asset

    def allow_cross_song_reuse(self, asset_id: str, allowed: bool = True) -> None:
        self.asset(asset_id)["allowCrossSongReuse"] = allowed
        self._touch()

    # ---------- takes ----------
    def add_take(self, song_id: str, angle_id: str, *, asset_filename: str | None = None,
                 recorded_at: str | None = None, sync: dict | None = None, notes: str = "",
                 take_id: str | None = None, asset_id: str | None = None) -> dict:
        self.song(song_id)
        self.angle(angle_id)
        existing = [t["takeNumber"] for t in self.takes if t["songId"] == song_id and t["angleId"] == angle_id]
        if asset_id is None and asset_filename:
            asset_id = self.add_asset("performance", asset_filename)["assetId"]
        take = {
            "takeId": take_id or new_id(),
            "songId": song_id,
            "angleId": angle_id,
            "takeNumber": max(existing, default=0) + 1,  # never reuse numbers -> never overwrite
            "recordedAt": recorded_at or now_iso(),
            "assetId": asset_id,
            "status": "recorded",
            "notes": notes,
        }
        if sync is not None:
            take["sync"] = sync
        if any(t["takeId"] == take["takeId"] for t in self.takes):
            raise ProductionError("Duplicate take id")
        self.takes.append(take)
        self._touch()
        return take

    def set_preferred(self, take_id: str) -> None:
        take = self.take(take_id)
        for t in self.takes:
            if t["songId"] == take["songId"] and t["angleId"] == take["angleId"] and t["status"] == "preferred":
                t["status"] = "recorded"
        take["status"] = "preferred"
        self._touch()

    def reject_take(self, take_id: str) -> None:
        self.take(take_id)["status"] = "rejected"
        self._touch()

    def reassign_take(self, take_id: str, *, song_id: str | None = None, angle_id: str | None = None) -> None:
        take = self.take(take_id)
        if song_id:
            self.song(song_id)
            take["songId"] = song_id
        if angle_id:
            self.angle(angle_id)
            take["angleId"] = angle_id
        if take["status"] == "preferred":
            take["status"] = "recorded"
        self._touch()

    def takes_for(self, song_id: str, angle_id: str) -> list[dict]:
        """Performance takes of a song from a setup (clap-along calibration takes are left out: never footage)."""
        return sorted((t for t in self.takes if t["songId"] == song_id and t["angleId"] == angle_id
                       and not is_calibration(t)), key=lambda t: t["takeNumber"])

    def preferred_take(self, song_id: str, angle_id: str) -> dict | None:
        """Preferred take, else the latest non-rejected take."""
        takes = [t for t in self.takes_for(song_id, angle_id) if t["status"] != "rejected"]
        pref = [t for t in takes if t["status"] == "preferred"]
        if pref:
            return pref[0]
        return takes[-1] if takes else None

    # ---------- recording matrix ----------
    def cell_status(self, song_id: str, angle_id: str) -> dict:
        takes = self.takes_for(song_id, angle_id)
        live = [t for t in takes if t["status"] != "rejected"]
        preferred = next((t for t in live if t["status"] == "preferred"), None)
        assets = [self.asset_or_none(t.get("assetId")) for t in live]
        imported = bool(live) and all(a and a.get("transferState") in ("verified", "imported_manually") for a in assets)
        if any(t["status"] == "recording" for t in takes):
            status = RECORDING
        elif not live:
            status = NOT_STARTED
        elif any(t["status"] == "needs_review" for t in live):
            status = NEEDS_REVIEW
        elif imported and (preferred or len(live) == 1):
            status = READY
        elif imported:
            status = IMPORTED
        elif preferred:
            status = PREFERRED_SELECTED
        elif len(live) > 1:
            status = MULTIPLE_TAKES
        else:
            status = RECORDED
        return {
            "songId": song_id, "angleId": angle_id, "status": status,
            "takeCount": len(live), "rejectedCount": len(takes) - len(live),
            "preferredTakeId": preferred["takeId"] if preferred else None,
            "imported": imported,
        }

    def matrix(self) -> list[list[dict]]:
        """Rows = songs (display order), columns = angles (display order)."""
        return [[self.cell_status(s["songId"], a["angleId"]) for a in self.angles] for s in self.songs]

    def next_missing(self, angle_id: str | None = None) -> dict | None:
        """Angle-first order: finish every song for one angle before moving to the next."""
        angles = [self.angle(angle_id)] if angle_id else self.angles
        for a in angles:
            for s in self.songs:
                if self.cell_status(s["songId"], a["angleId"])["status"] == NOT_STARTED:
                    return {"songId": s["songId"], "angleId": a["angleId"]}
        return None

    # ---------- filesystem layout ----------
    def layout(self) -> dict[str, str]:
        """Folder for every song/angle/shared category, relative to the production folder."""
        out = {"Metadata": "Metadata", "Thumbnails": "Metadata/Thumbnails", "Shared": "Shared",
               "Sequences": "Metadata/Sequences", "Learning": "Metadata/LearningSessions"}
        for s in self.songs:
            out[f"song:{s['songId']}:audio"] = f"Songs/{s['folderName']}/Audio"
            for a in self.angles:
                out[f"take:{s['songId']}:{a['angleId']}"] = f"Songs/{s['folderName']}/{a['folderName']}"
        for a in self.angles:
            out[f"angle:{a['angleId']}:reference"] = f"Angles/{a['folderName']}"
        return out

    def destination_for(self, asset: dict) -> str:
        """Relative folder an asset belongs in, derived from IDs (not filenames)."""
        if asset["kind"] == "shared":
            return f"Shared/{asset.get('category', 'other')}"
        if asset["kind"] == "song_audio":
            song = next((s for s in self.songs if s.get("audioAssetId") == asset["assetId"]), None)
            return f"Songs/{song['folderName']}/Audio" if song else "Unassigned/Audio"
        if asset["kind"] == "reference_image":
            angle = next((a for a in self.angles if a.get("referenceImageAssetId") == asset["assetId"]), None)
            return f"Angles/{angle['folderName']}" if angle else "Unassigned/Images"
        take = next((t for t in self.takes if t.get("assetId") == asset["assetId"]), None)
        if take:
            s, a = self.song(take["songId"]), self.angle(take["angleId"])
            return f"Songs/{s['folderName']}/{a['folderName']}"
        return "Unassigned"

    def ensure_folders(self, root: str | Path) -> None:
        root = Path(root)
        for rel in self.layout().values():
            (root / rel).mkdir(parents=True, exist_ok=True)

    # ---------- integrity ----------
    def check_integrity(self) -> None:
        problems = []
        for key, items in (("songId", self.songs), ("angleId", self.angles), ("takeId", self.takes), ("assetId", self.assets)):
            ids = [i[key] for i in items]
            if len(ids) != len(set(ids)):
                problems.append(f"duplicate {key}")
        song_ids = {s["songId"] for s in self.songs}
        angle_ids = {a["angleId"] for a in self.angles}
        asset_ids = {a["assetId"] for a in self.assets}
        for t in self.takes:
            if t["songId"] not in song_ids:
                problems.append(f"take {t['takeId']} -> missing song")
            if t["angleId"] not in angle_ids:
                problems.append(f"take {t['takeId']} -> missing angle")
            if t.get("assetId") and t["assetId"] not in asset_ids:
                problems.append(f"take {t['takeId']} -> missing asset")
        for s in self.songs:
            if s.get("audioAssetId") and s["audioAssetId"] not in asset_ids:
                problems.append(f"song {s['songId']} -> missing audio asset")
        for a in self.assets:
            for sid in a.get("sharedSongIds", []):
                if sid not in song_ids:
                    problems.append(f"asset {a['assetId']} shared with missing song")
        if problems:
            raise ProductionError("Integrity check failed: " + "; ".join(problems))


def migrate(doc: dict) -> dict:
    """Upgrade older manifests in place. Version 1 is current."""
    doc = copy.deepcopy(doc)
    v = doc.get("schemaVersion", 0)
    if v == 0:
        doc.setdefault("recordingSessions", [])
        doc.setdefault("assets", [])
        doc["schemaVersion"] = 1
    if doc["schemaVersion"] > SCHEMA_VERSION:
        raise ProductionError(f"Manifest schema {doc['schemaVersion']} is newer than this backend ({SCHEMA_VERSION})")
    return doc


def _find(items: list[dict], key: str, value: str, label: str) -> dict:
    for i in items:
        if i[key] == value:
            return i
    raise ProductionError(f"Unknown {label} {value}")


def _reorder(items: list[dict], key: str, ordered_ids: list[str]) -> list[dict]:
    by_id = {i[key]: i for i in items}
    if set(ordered_ids) != set(by_id) or len(ordered_ids) != len(by_id):
        raise ProductionError("Reorder must list every existing id exactly once")
    return [by_id[i] for i in ordered_ids]
