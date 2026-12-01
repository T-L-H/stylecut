"""Technique extraction from the final reference sequence (+ Learning Session context).

A technique is an effect chain (ordered non-intrinsic components with their
parameter values/keyframes) used in the final edit. Intrinsic components
(Premiere's built-in per-clip Motion/Opacity/etc.) are detected from the data,
not from hard-coded match names: a match name present on every clip of a
track kind is treated as intrinsic and handled as per-clip transform settings.
"""
from __future__ import annotations

from collections import defaultdict

from .snapshot import _clips
from .util import new_id, stable_hash


def intrinsic_match_names(seq: dict, kind: str = "video", explicit: list[str] | None = None) -> set[str]:
    if explicit:
        return set(explicit)
    clips = [c for c in _clips(seq) if c["trackKind"] == kind and not c.get("isAdjustmentLayer")]
    if len(clips) < 2:
        return set()  # cannot tell from one clip; caller reports uncertainty
    sets = [set(x["matchName"] for x in c.get("components") or []) for c in clips]
    return set.intersection(*sets) if sets else set()


def chain_of(clip: dict, intrinsic: set[str]) -> list[dict]:
    return [c for c in sorted(clip.get("components") or [], key=lambda x: x.get("index", 0))
            if c["matchName"] not in intrinsic]


def chain_signature(chain: list[dict]) -> str:
    return stable_hash([[c["matchName"], [[p.get("index"), _round(p.get("value")), len(p.get("keyframes") or [])]
                                         for p in c.get("params") or []]] for c in chain])


def _round(v):
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, list):
        return [_round(x) for x in v]
    if isinstance(v, dict):
        return {k: _round(x) for k, x in v.items()}
    return v


def classify(chain: list[dict], sequence_has_object_mask: bool) -> tuple[str, list[str], list[str]]:
    supported, unsupported = [], []
    for comp in chain:
        for p in comp.get("params") or []:
            name = f"{comp.get('displayName') or comp['matchName']}.{p.get('displayName') or p['index']}"
            if p.get("readable") is False:
                unsupported.append(name)
            else:
                supported.append(name)
    if sequence_has_object_mask:
        unsupported.append("object_mask (presence only; shape/tracking not exposed)")
    if not chain:
        return "unsupported", supported, unsupported
    if not unsupported:
        return "fully_reproducible", supported, unsupported
    if supported:
        return "partially_reproducible", supported, unsupported
    return "reference_only", supported, unsupported


def extract(final_seq: dict, *, session_analysis: dict | None = None, explicit_intrinsic: list[str] | None = None,
            existing: list[dict] | None = None) -> dict:
    """Return {"techniques": [...], "intrinsic": {...}, "warnings": [...]}.

    Existing techniques with the same signature keep their id, name, approval and favourite flags.
    """
    warnings = []
    intrinsic = {k: intrinsic_match_names(final_seq, k, explicit_intrinsic) for k in ("video", "audio")}
    if not intrinsic["video"] and not explicit_intrinsic:
        warnings.append("Could not infer intrinsic video components (fewer than 2 clips); every component is "
                        "treated as a technique candidate.")
    groups: dict[str, dict] = {}
    usage = defaultdict(list)
    for clip in _clips(final_seq):
        chain = chain_of(clip, intrinsic[clip["trackKind"]])
        if not chain:
            continue
        sig = chain_signature(chain)
        groups.setdefault(sig, {"chain": chain, "kind": clip["trackKind"]})
        usage[sig].append(clip.get("ref"))
    prior = {t.get("signature"): t for t in existing or []}
    exp_by_clip = defaultdict(list)
    for e in (session_analysis or {}).get("experiments", []):
        if e["experimentStatus"] in ("retained", "partially_retained"):
            for ref in e["affectedClipIds"]:
                exp_by_clip[ref].append(e)
    techniques = []
    for sig, g in groups.items():
        status, sup, unsup = classify(g["chain"], bool(final_seq.get("hasObjectMask")))
        refs = usage[sig]
        src_exp = next((e for r in refs for e in exp_by_clip.get(r, [])), None)
        old = prior.get(sig, {})
        names = " + ".join(c.get("displayName") or c["matchName"] for c in g["chain"])
        techniques.append({
            "techniqueId": old.get("techniqueId", new_id()),
            "name": old.get("name", names),
            "description": old.get("description", f"{g['kind']} effect chain used on {len(refs)} clip(s) in the final reference edit"),
            "sourceSessionId": (session_analysis or {}).get("sessionId"),
            "sourceExperimentId": src_exp["experimentId"] if src_exp else None,
            "signature": sig,
            "trackKind": g["kind"],
            "components": g["chain"],
            "usedOnClipRefs": refs,
            "supportedProperties": sup,
            "unsupportedProperties": unsup,
            "reproducibilityStatus": status,
            "establishedByFinal": True,
            "userApproved": old.get("userApproved", False),
            "rejected": old.get("rejected", False),
            "favorite": old.get("favorite", False),
        })
    # Techniques that existed before but are no longer in the final edit stay in the library, unapproved for reuse.
    for sig, t in prior.items():
        if sig not in groups:
            techniques.append({**t, "establishedByFinal": False})
    return {"techniques": techniques, "intrinsic": {k: sorted(v) for k, v in intrinsic.items()}, "warnings": warnings}


def reusable(techniques: list[dict]) -> list[dict]:
    """Techniques allowed into the Style Profile: approved, or established by the final edit and not rejected."""
    return [t for t in techniques if not t.get("rejected") and (t.get("userApproved") or t.get("establishedByFinal"))
            and t["reproducibilityStatus"] in ("fully_reproducible", "partially_reproducible")]
