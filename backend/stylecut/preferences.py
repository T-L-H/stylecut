"""Editor profile: the user's own style, built only from what the user said about their own edits.

Evidence is the decisions the user marked "my style" / "not my style" in a production's Creative Decision Record
(decisions.py). Decisions nobody has reviewed are not evidence. Nothing is inferred by a model here and nothing new is
suggested: a preference is a pattern of the user's own approved choices ("Cuts land on the beat", "Uses the Glow
effect"), with the decisions that support it and against it, where it was seen, and a plain "why".

Preferences stay with the productions they came from. A preference is used in another production only after the user
says so ("Use in every production"): never global by default (docs/REQUIREMENTS_2026-12.md). Even then it only adds a
hint to matching decisions; it never approves anything by itself.

Notes sent from the phone ("Needs changes") are kept as notes beside the profile. They are not turned into rules.

Files (under the StyleCut root):
  Profile/EditorProfile.json        current profile (version N)
  Profile/history/v<N>.json         earlier versions
  Profile/choices.json              the user's choices per preference: {key: {"scope": "everywhere"|"production",
                                    "forgotten": bool}}; kept when the profile is rebuilt
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .util import atomic_write_json, now_iso, read_json

SCOPES = ("production", "everywhere")


def _patterns(d: dict) -> list[tuple[str, str]]:
    """(key, statement) for each style pattern one decision shows. Plain descriptions of what was done."""
    kind, ctx = d["kind"], d.get("context") or {}
    out = []
    if kind == "cut":
        if ctx.get("onBeat") is True:
            out.append(("cut:on_beat", "Cuts land on the beat"))
        elif ctx.get("onBeat") is False:
            out.append(("cut:off_beat", "Cuts fall between beats"))
    elif kind == "shot":
        name = d.get("angleName")
        if name is None:   # records written before angleName existed: "<clip>: camera setup <name>"
            m = re.search(r"camera setup (.+)$", d.get("observed", ""))
            name = m.group(1) if m else None
        if name:
            out.append((f"shot:setup:{name.lower()}", f"Uses the {name} camera setup"))
        elif d.get("role") and d["role"] != "performance":
            out.append((f"shot:role:{d['role']}", f"Uses {d['role'].replace('_', ' ')} shots"))
    elif kind == "look":
        effects = d.get("effects")
        if effects is None:
            m = re.search(r"effects: ([^;]+)", d.get("observed", ""))
            effects = [e.strip() for e in m.group(1).split(",")] if m else []
        for e in effects:
            out.append((f"look:effect:{e.lower()}", f"Uses the {e} effect"))
        if d.get("speed") is not None or re.search(r"speed \d+ %", d.get("observed", "")):
            out.append(("look:speed", "Changes clip speed"))
    elif kind == "text":
        out.append(("text:lyric", "Shows the lyrics as on-screen text") if d.get("lyric")
                   else ("text:fixed", "Uses fixed on-screen text (titles, captions)"))
    elif kind == "mask":
        out.append(("mask:performer", "Masks the performer (Object Mask)"))
    elif kind == "transition":
        name = d.get("transitionName") or re.sub(r" at [\d.]+s$", "", d.get("observed", "")) or "transition"
        out.append((f"transition:{name.lower()}", f"Uses {name} transitions"))
    return out


def _confidence(mine: int, not_mine: int) -> float:
    """Share of the user's verdicts that agree, pulled toward 0.5 when there are few (Laplace)."""
    return round((mine + 1) / (mine + not_mine + 2), 2)


def build_profile(records: list[dict], notes: list[dict] | None = None, choices: dict | None = None,
                  previous: dict | None = None) -> dict:
    """records: [{"productionId", "productionName", "record"}]. Returns the profile (version bumped only when its
    content changed)."""
    choices = choices or {}
    prefs: dict[str, dict] = {}
    for r in records:
        for d in (r.get("record") or {}).get("decisions", []):
            if d.get("approved") is None:
                continue
            for key, statement in _patterns(d):
                p = prefs.setdefault(key, {"key": key, "kind": d["kind"], "statement": statement, "mine": 0,
                                           "notMine": 0, "productions": {}, "sections": {}, "evidence": []})
                p["mine" if d["approved"] else "notMine"] += 1
                p["productions"][r["productionId"]] = r.get("productionName") or r["productionId"]
                sec = (d.get("context") or {}).get("section")
                if sec:
                    s = p["sections"].setdefault(sec, {"mine": 0, "notMine": 0})
                    s["mine" if d["approved"] else "notMine"] += 1
                p["evidence"].append({"productionId": r["productionId"], "decisionId": d["decisionId"],
                                      "observed": d["observed"], "approved": d["approved"], "section": sec})
    out = []
    for key, p in sorted(prefs.items()):
        ch = choices.get(key) or {}
        mine, nm = p["mine"], p["notMine"]
        status = "my_style" if mine > nm else "not_my_style" if nm > mine else "mixed"
        n_prod = len(p["productions"])
        why = (f"You marked {mine} of {mine + nm} matching choice{'s' if mine + nm != 1 else ''} as your style"
               f" in {n_prod} production{'s' if n_prod != 1 else ''}")
        if status == "mixed":
            why += "; you have said both, so StyleCut will not use it either way"
        secs = [k for k, v in p["sections"].items() if v["mine"] > v["notMine"]]
        if status == "my_style" and secs and len(secs) < len(p["sections"]):
            why += f"; mostly in the {', '.join(secs)}"
        out.append({**p, "productions": [{"productionId": k, "name": v} for k, v in p["productions"].items()],
                    "status": status, "confidence": _confidence(mine, nm), "why": why + ".",
                    "scope": ch.get("scope") if ch.get("scope") in SCOPES else "production",
                    "forgotten": bool(ch.get("forgotten"))})
    content = {"preferences": out, "notes": notes or []}
    prev_content = {"preferences": (previous or {}).get("preferences"), "notes": (previous or {}).get("notes")}
    same = previous is not None and json.dumps(prev_content, sort_keys=True) == json.dumps(content, sort_keys=True)
    return {"version": (previous or {}).get("version", 0) + (0 if same else 1),
            "updatedAt": (previous or {}).get("updatedAt") if same else now_iso(),
            "source": "your own verdicts on your own edits; unreviewed decisions are not counted",
            **content}


def hints(profile: dict | None, record: dict | None, production_id: str) -> dict:
    """{decisionId: hint} for decisions in `record` that match a preference the user chose to use everywhere and
    that was learned in another production. A hint is information for the user, never an approval."""
    out = {}
    usable = {p["key"]: p for p in (profile or {}).get("preferences", [])
              if p["scope"] == "everywhere" and not p["forgotten"] and p["status"] != "mixed"
              and any(x["productionId"] != production_id for x in p["productions"])}
    if not usable:
        return out
    for d in (record or {}).get("decisions", []):
        for key, _ in _patterns(d):
            p = usable.get(key)
            if p:
                word = "your style" if p["status"] == "my_style" else "not your style"
                out[d["decisionId"]] = {"key": key, "status": p["status"], "statement": p["statement"],
                                        "text": f"Earlier you said “{p['statement']}” is {word} ({p['mine'] if p['status'] == 'my_style' else p['notMine']} of {p['mine'] + p['notMine']})."}
                break
    return out


# ------------------------------------------------------------------ files

def profile_dir(root: Path) -> Path:
    return Path(root) / "Profile"


def collect_records(root: Path, extra: tuple = ()) -> list[dict]:
    """Every production under <root>/Productions, plus `extra` production folders kept elsewhere (the open one)."""
    out = []
    prods = Path(root) / "Productions"
    found = sorted(prods.glob("*/Production.json")) if prods.exists() else []
    seen = {pj.parent.resolve() for pj in found}
    found += [Path(d) / "Production.json" for d in extra
              if Path(d).resolve() not in seen and (Path(d) / "Production.json").exists()]
    for pj in found:
        rec_path = pj.parent / "Metadata" / "DecisionRecord.json"
        if not rec_path.exists():
            continue
        try:
            doc = read_json(pj)
            out.append({"productionId": doc["production"]["productionId"], "productionName": doc["production"].get("name"),
                        "productionDir": str(pj.parent), "record": read_json(rec_path)})
        except (ValueError, KeyError, OSError):
            continue
    return out


def collect_notes(root: Path, limit: int = 200) -> list[dict]:
    path = Path(root) / ".backend" / "review" / "feedback.jsonl"
    notes = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                n = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (n.get("note") or "").strip():
                notes.append({"at": n.get("at"), "sequenceName": n.get("sequenceName"), "note": n["note"].strip(),
                              "productionDir": n.get("productionDir"), "status": "note (not turned into a rule)"})
    return notes[-limit:]


def rebuild(root: Path, extra: tuple = ()) -> dict:
    d = profile_dir(root)
    cur = d / "EditorProfile.json"
    previous = read_json(cur) if cur.exists() else None
    choices = read_json(d / "choices.json") if (d / "choices.json").exists() else {}
    prof = build_profile(collect_records(root, extra), collect_notes(root), choices, previous)
    if previous is None or prof["version"] != previous.get("version"):
        if previous is not None:
            atomic_write_json(d / "history" / f"v{previous['version']}.json", previous)
        atomic_write_json(cur, prof)
    return prof


def set_choice(root: Path, key: str, *, scope: str | None = None, forgotten: bool | None = None,
               extra: tuple = ()) -> dict:
    d = profile_dir(root)
    path = d / "choices.json"
    choices = read_json(path) if path.exists() else {}
    c = choices.setdefault(key, {})
    if scope is not None:
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {SCOPES}")
        c["scope"] = scope
    if forgotten is not None:
        c["forgotten"] = bool(forgotten)
    atomic_write_json(path, choices)
    return rebuild(root, extra)
