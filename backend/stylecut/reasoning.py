"""Optional AI reasoning layer, separate from deterministic execution (docs/REQUIREMENTS_2026-12.md §1).

StyleCut works fully with AI off. When a model is configured it may only *read* what was observed (the master's
Creative Decision Record and the Learning Session analysis) and propose an objective and inferences. Every inference
must cite the observed facts it rests on; anything citing nothing or an unknown fact is dropped. Inferences are never
approved, never written into the user's style and never executed: they are shown as "unconfirmed" until the user
says otherwise.

Providers (config: <StyleCut root>/.backend/ai.json, e.g. {"provider": "ollama", "model": "llama3.1"}):
  none       default. No model; the interpretation lists observed facts only.
  ollama     a local model on this Mac (http://127.0.0.1:11434 only). Nothing leaves the computer.
  anthropic  Claude (Sonnet 5.5 unless ai.json names another model) through the official SDK. Sends clip names, timings,
             drum-hit / beat measurements and on-screen words to Anthropic, so it only runs when the config also says
             "allowExternal": true. Credentials: `ant auth login` (or ANTHROPIC_API_KEY).

What the model may do (each output is validated here; anything citing no observed fact is dropped):
  interpret      objective + cited inferences about the master edit
  read_anchors   which reading (drums or beat) the facts point to, as a lean shown next to the phone question
  choose_words   which word(s) of a new song's line get the on-screen treatment the creator gave a word in the master
  watch_step     the watcher: from a picture of Premiere's window after a StyleCut Bridge step (sent to Anthropic, cropped
                 to Premiere's window), whether the step worked, why not, and whether running it again makes sense
It never decides: every proposal is shown as unconfirmed and the creator answers on the phone.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"   # the creator chose Sonnet (2026-12-09)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "objective": {"type": "string"},
        "inferences": {"type": "array", "items": {
            "type": "object",
            "properties": {"statement": {"type": "string"}, "basedOn": {"type": "array", "items": {"type": "string"}},
                           "confidence": {"type": "number"}},
            "required": ["statement", "basedOn", "confidence"], "additionalProperties": False}},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["objective", "inferences", "questions"], "additionalProperties": False,
}

SYSTEM = (
    "You help a music-video editor's tool understand an edit the editor made by hand. You receive numbered facts "
    "that were observed in the editor's master edit. The editor is the artist; you are an instrument. Describe "
    "only what the facts support: the likely objective of the edit and specific inferences about the editor's "
    "choices (for example that cuts land on downbeats at section changes). Every inference must list the fact ids "
    "it is based on in basedOn, and a confidence from 0 to 1. Never suggest new effects, transitions, looks or "
    "creative ideas that are not in the facts. When something is ambiguous, ask a short question instead of "
    "guessing. Reply with JSON only."
)


class ProviderUnavailable(Exception):
    pass


# ------------------------------------------------------------------ providers

class NoModel:
    name, external = "none", False

    def available(self) -> tuple[bool, str]:
        return True, "AI is off; StyleCut shows what it observed."

    def complete(self, system: str, user: str, schema: dict | None = None, images: list | None = None) -> dict | None:
        return None


class Ollama:
    name, external = "ollama", False

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", timeout: float = 120.0):
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout

    def available(self) -> tuple[bool, str]:
        if urlparse(self.url).hostname not in LOCAL_HOSTS:
            return False, "the local-model address must be on this Mac (127.0.0.1)"
        if not self.model:
            return False, "no local model named in ai.json"
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags", timeout=3) as r:
                names = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
        except OSError as e:
            return False, f"no local model server at {self.url} ({e})"
        if not any(n == self.model or n.split(":")[0] == self.model for n in names):
            return False, f"model {self.model} is not installed locally"
        return True, f"local model {self.model}"

    def complete(self, system: str, user: str, schema: dict | None = None, images: list | None = None) -> dict | None:
        if images:
            raise ProviderUnavailable("the local model does not look at pictures")
        body = json.dumps({"model": self.model, "stream": False, "format": schema or OUTPUT_SCHEMA,
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(f"{self.url}/api/chat", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(json.loads(r.read())["message"]["content"])


def strict_schema(schema: dict) -> dict:
    """The API's JSON output needs every object closed (additionalProperties false; live 2026-12-12 a schema without it
    was refused with a 400). Returns a copy with that set on every object, at any depth."""
    if isinstance(schema, dict):
        out = {k: strict_schema(v) for k, v in schema.items()}
        if out.get("type") == "object":
            out["additionalProperties"] = False
        return out
    if isinstance(schema, list):
        return [strict_schema(v) for v in schema]
    return schema


class Anthropic:
    name, external = "anthropic", True

    def __init__(self, model: str | None = None, allow_external: bool = False):
        self.model, self.allow_external = model or DEFAULT_ANTHROPIC_MODEL, allow_external

    def available(self) -> tuple[bool, str]:
        if not self.allow_external:
            return False, 'sending edit details to Anthropic is off (set "allowExternal": true in ai.json to allow it)'
        try:
            import anthropic  # noqa: F401  (optional dependency)
        except ImportError:
            return False, "the anthropic package is not installed (pip install anthropic)"
        return True, f"Claude ({self.model}), sends edit details to Anthropic"

    def complete(self, system: str, user: str, schema: dict | None = None, images: list | None = None) -> dict | None:
        import anthropic
        import base64
        client = anthropic.Anthropic()   # credentials from `ant auth login` or ANTHROPIC_API_KEY
        content: list | str = user
        if images:
            def part(i):
                data = Path(i).read_bytes()
                # the Bridge's Program Monitor close-ups are JPEG; its window captures PNG
                kind = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
                return {"type": "image", "source": {"type": "base64", "media_type": kind,
                                                    "data": base64.standard_b64encode(data).decode()}}
            content = [part(i) for i in images] + [{"type": "text", "text": user}]
        with client.messages.stream(
            model=self.model, max_tokens=16000, system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": strict_schema(schema or OUTPUT_SCHEMA)}},
        ) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason == "refusal":
            raise ProviderUnavailable("the model declined this request")
        if resp.stop_reason == "max_tokens":
            raise ProviderUnavailable("the answer was cut off (too long)")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise ProviderUnavailable(f"no answer (stop reason {resp.stop_reason})")
        return json.loads(text)


def load_config(root: Path | None) -> dict:
    p = Path(root) / ".backend" / "ai.json" if root else None
    if p and p.exists():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            return {"provider": "none", "error": "ai.json is not valid JSON"}
    return {"provider": "none"}


def provider_from_config(cfg: dict):
    kind = (cfg.get("provider") or "none").lower()
    if kind == "ollama":
        return Ollama(cfg.get("model") or "", cfg.get("url") or "http://127.0.0.1:11434")
    if kind == "anthropic":
        return Anthropic(cfg.get("model"), bool(cfg.get("allowExternal")))
    return NoModel()


# ------------------------------------------------------------------ evidence and interpretation

def build_facts(record: dict | None, session_analysis: dict | None, limit: int = 400) -> list[dict]:
    """Numbered observed facts. Ids: D<n> for decisions, E<n> for session experiments."""
    facts = []
    for i, d in enumerate((record or {}).get("decisions", [])[:limit]):
        ctx = d.get("context") or {}
        extra = ", ".join(f"{k}={v}" for k, v in ctx.items() if k in ("section", "beatInSection", "onBeat"))
        anc = "; ".join(f"{edge}: {a['says']}" for edge, a in (d.get("anchor") or {}).items() if a.get("says"))
        facts.append({"id": f"D{i + 1}", "ref": d["decisionId"], "kind": d["kind"],
                      "text": d["observed"] + (f" [{extra}]" if extra else "") + (f" (timing: {anc})" if anc else "")})
    for kind, r in ((record or {}).get("anchorRules") or {}).items():
        facts.append({"id": f"A-{kind}", "ref": None, "kind": "anchor_rule",
                      "text": f"{'cuts' if kind == 'cut' else 'text'} across the whole master: {r.get('evidence')}"
                              + (f"; the creator said: timed to {'the drums' if r['rule'] == 'hit' else 'the beat'}"
                                 if r.get("source") == "you" else "")})
    for i, e in enumerate((session_analysis or {}).get("experiments", [])[:limit]):
        facts.append({"id": f"E{i + 1}", "ref": e.get("experimentId"), "kind": "experiment",
                      "text": f"while editing, tried {e.get('subject', 'a change')} on a clip: {e.get('experimentStatus', '').replace('_', ' ')}"})
    return facts


def add_tips(facts: list[dict], tips: list[dict] | None) -> list[dict]:
    """The creator's own notes from the phone, as facts the model may cite (T1, T2…)."""
    for i, t in enumerate(tips or []):
        if t.get("note"):
            facts.append({"id": f"T{i + 1}", "ref": None, "kind": "tip", "text": f"the creator wrote: {t['note']}"})
    return facts


def _ask(provider, system: str, user: str, schema: dict, images: list | None = None) -> tuple[dict | None, str]:
    ok, why = provider.available()
    if not ok or isinstance(provider, NoModel):
        return None, why
    try:
        return provider.complete(system, user, schema, images=images) if images else provider.complete(system, user, schema), why
    except Exception as e:  # noqa: BLE001  any model or network failure leaves StyleCut working without it
        return None, f"the model could not answer: {str(e)[:200]}"


def _validate(raw: dict | None, facts: list[dict]) -> tuple[dict, list[str]]:
    ids = {f["id"] for f in facts}
    dropped, inferences = [], []
    for inf in (raw or {}).get("inferences") or []:
        based = [b for b in inf.get("basedOn") or [] if b in ids]
        if not str(inf.get("statement", "")).strip() or not based:
            dropped.append(str(inf.get("statement", ""))[:120])
            continue
        conf = inf.get("confidence")
        conf = min(1.0, max(0.0, float(conf))) if isinstance(conf, (int, float)) else 0.0
        inferences.append({"statement": inf["statement"].strip(), "basedOn": based, "confidence": round(conf, 2),
                           "approved": None})
    out = {"objective": (raw or {}).get("objective") or None, "inferences": inferences,
           "questions": [q for q in (raw or {}).get("questions") or [] if isinstance(q, str) and q.strip()][:5]}
    return out, dropped


def interpret(record: dict | None, session_analysis: dict | None, provider) -> dict:
    facts = build_facts(record, session_analysis)
    ok, why = provider.available()
    result = {"createdAt": datetime.now(timezone.utc).isoformat(), "provider": provider.name,
              "model": getattr(provider, "model", None), "external": provider.external,
              "aiUsed": False, "status": why, "facts": facts, "objective": None, "inferences": [], "questions": [],
              "dropped": []}
    if not ok or isinstance(provider, NoModel) or not facts:
        if not facts:
            result["status"] = "nothing observed yet"
        return result
    user = "Observed facts from the master edit:\n" + "\n".join(f"{f['id']}: {f['text']}" for f in facts)
    try:
        raw = provider.complete(SYSTEM, user)
    except (ProviderUnavailable, OSError, ValueError, KeyError) as e:
        result["status"] = f"the model could not answer: {e}"
        return result
    clean, dropped = _validate(raw, facts)
    result.update(clean, aiUsed=True, dropped=dropped,
                  status=f"{len(clean['inferences'])} unconfirmed reading(s) from {why}"
                         + (f"; {len(dropped)} dropped for citing nothing observed" if dropped else ""))
    return result


# ------------------------------------------------------------------ anchors: a second opinion for the phone question

ANCHOR_SCHEMA = {
    "type": "object",
    "properties": {"readings": {"type": "array", "items": {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": ["cut", "text"]},
                       "lean": {"type": "string", "enum": ["hit", "beat", "unclear"]},
                       "reason": {"type": "string"}, "basedOn": {"type": "array", "items": {"type": "string"}}},
        "required": ["kind", "lean", "reason", "basedOn"], "additionalProperties": False}}},
    "required": ["readings"], "additionalProperties": False,
}

ANCHOR_SYSTEM = (
    "You help a music-video editor's tool replicate the editor's own edit on another song. Numbered facts describe "
    "the editor's master edit: each cut or text with how far it sits from the nearest drum hit (kick, snare, hat) and "
    "the nearest beat, plus notes the editor wrote. For each kind asked about, say whether the facts lean to the "
    "editor timing that kind to the drums ('hit') or to the beat grid ('beat'), or 'unclear'. Give a one-sentence "
    "reason in plain words and cite the fact ids it rests on. The editor decides; you only point at the evidence. "
    "Never suggest changing or improving the editor's timing. Reply with JSON only."
)


def read_anchors(record: dict | None, kinds: list[str], provider, tips: list[dict] | None = None) -> dict:
    """{kind: {"lean", "reason", "basedOn"}} for the kinds the master can't settle; {} with AI off or on failure."""
    facts = add_tips(build_facts(record, None), tips)
    if not kinds or not facts:
        return {"readings": {}, "status": "nothing to ask"}
    user = ("Kinds to read: " + ", ".join(kinds) + "\nFacts:\n" + "\n".join(f"{f['id']}: {f['text']}" for f in facts))
    raw, why = _ask(provider, ANCHOR_SYSTEM, user, ANCHOR_SCHEMA)
    ids = {f["id"] for f in facts}
    out = {}
    for r in (raw or {}).get("readings") or []:
        based = [b for b in r.get("basedOn") or [] if b in ids]
        if r.get("kind") in kinds and based and r.get("lean") in ("hit", "beat", "unclear") and str(r.get("reason", "")).strip():
            out[r["kind"]] = {"lean": r["lean"], "reason": r["reason"].strip(), "basedOn": based}
    return {"readings": out, "status": why, "aiUsed": raw is not None, "provider": provider.name,
            "model": getattr(provider, "model", None)}


# ------------------------------------------------------------------ which word gets the treatment

WORD_SCHEMA = {
    "type": "object",
    "properties": {"choices": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "wordIndex": {"type": "integer"}, "wordCount": {"type": "integer"},
                       "reason": {"type": "string"}, "basedOn": {"type": "array", "items": {"type": "string"}},
                       "confidence": {"type": "number"}},
        "required": ["id", "wordIndex", "wordCount", "reason", "basedOn", "confidence"], "additionalProperties": False}}},
    "required": ["choices"], "additionalProperties": False,
}

WORD_SYSTEM = (
    "A music-video editor put some words of a sung line on screen in their master edit (for example only the last "
    "word, or a word that lands on the snare). The tool is now making the same edit for another song, where the line "
    "is different. For each case (id), facts M describe what the editor showed in the master and facts C the new "
    "song's line, word by word (0-based index, time, and whether it lands on a drum hit). Propose which word(s) of the "
    "new line correspond to the editor's choice, by the same logic the master shows (position, rhyme, the word on the "
    "hit, a repeated word, a name...). Give wordIndex (0-based), wordCount, a one-sentence reason, a confidence 0..1, "
    "and cite the fact ids. Never pick more words than the editor did, never invent words, and do not try to make the "
    "edit better. Reply with JSON only."
)


def choose_words(cases: list[dict], provider) -> dict:
    """cases: [{"id", "master": {"shown", "line", "wordStart", "wordCount", "words": [{text, start, onHit}]},
                "target": {"line", "words": [{text, start, onHit}]}, "default": wordStart}]
    Returns {id: {"wordIndex", "wordCount", "reason", "basedOn", "confidence"}} for valid proposals only."""
    facts, user_lines = [], []
    for c in cases:
        m, t = c["master"], c["target"]
        mid, cid = f"M-{c['id']}", f"C-{c['id']}"
        facts += [{"id": mid}, {"id": cid}]
        mw = ", ".join(f"{i}:{w['text']}" + (" (on a drum hit)" if w.get("onHit") else "") for i, w in enumerate(m["words"]))
        tw = ", ".join(f"{i}:{w['text']}" + (" (on a drum hit)" if w.get("onHit") else "") for i, w in enumerate(t["words"]))
        user_lines += [f"case {c['id']}:",
                       f"{mid}: master line \"{m['line']}\" words [{mw}]; the editor showed \"{m['shown']}\" "
                       f"(words {m['wordStart']}..{m['wordStart'] + m['wordCount'] - 1})",
                       f"{cid}: new line \"{t['line']}\" words [{tw}]"]
    if not cases:
        return {"choices": {}, "status": "nothing to choose"}
    raw, why = _ask(provider, WORD_SYSTEM, "\n".join(user_lines), WORD_SCHEMA)
    by_id = {c["id"]: c for c in cases}
    ids = {f["id"] for f in facts}
    out = {}
    for ch in (raw or {}).get("choices") or []:
        c = by_id.get(ch.get("id"))
        if not c:
            continue
        n = len(c["target"]["words"])
        i, k = ch.get("wordIndex"), ch.get("wordCount")
        based = [b for b in ch.get("basedOn") or [] if b in ids]
        if not (isinstance(i, int) and isinstance(k, int) and 0 <= i and 1 <= k <= c["master"]["wordCount"] and i + k <= n):
            continue
        if not based or not str(ch.get("reason", "")).strip():
            continue
        conf = ch.get("confidence")
        out[c["id"]] = {"wordIndex": i, "wordCount": k, "reason": ch["reason"].strip(), "basedOn": based,
                        "confidence": round(min(1.0, max(0.0, float(conf))), 2) if isinstance(conf, (int, float)) else 0.0}
    return {"choices": out, "status": why, "aiUsed": raw is not None, "provider": provider.name,
            "model": getattr(provider, "model", None)}


# ------------------------------------------------------------------ the watcher: did a StyleCut Bridge step work?

WATCH_CAUSES = ["covered_by_other_app", "dialog_open", "wrong_sequence_or_panel", "nothing_selected",
                "target_not_visible", "premiere_busy", "font_unreadable", "other", "none"]
WATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["done", "not_done", "unclear"]},
        "seen": {"type": "string"},
        "cause": {"type": "string", "enum": WATCH_CAUSES},
        "recovery": {"type": "string", "enum": ["none", "retry", "ask_user"]},
        "sizeLooks": {"type": "string", "enum": ["right", "too_small", "too_big", "not_applicable"]},
        "tellUser": {"type": "string"},
    },
    "required": ["verdict", "seen", "cause", "recovery", "sizeLooks", "tellUser"],
    "additionalProperties": False,
}
WATCH_SYSTEM = (
    "You watch StyleCut Bridge, a helper that clicks and types in Adobe Premiere Pro for a video editor. You are shown "
    "a picture of Premiere's window taken right after one step, what that step was meant to do, and what the Bridge "
    "reported. Say only what the picture shows: whether the step's result is visible (verdict), what you see that "
    "matters (seen, one sentence), the most likely cause when it did not work, and whether simply running the same step "
    "again is likely to work (retry: e.g. another app or a dialog was in the way, Premiere was busy, nothing was "
    "selected; a word step whose layer still shows the editor's original word, unchanged, means the typing did not "
    "land: retry) or a person must look (ask_user). When the step replaced a word and a picture of the editor's original "
    "word is given first, sizeLooks says whether the new word's letters look as big as the original's (right, too_small, "
    "too_big); otherwise not_applicable. A longer word than the original has to be drawn with smaller letters to stay "
    "inside the frame: it is the right size when it spans about the width the frame allows, with margins like the "
    "original's. A word that is clearly smaller than that, too big, or cut off by the frame's edges is not done. "
    "A word you cannot read whole (only some of its letters show, e.g. 'TH' for RATHER, or the letters are cut by an "
    "invisible box) is too_big and not done: retry, the next try starts again from the editor's size. "
    "tellUser: one short plain sentence for the editor. You never choose "
    "edits, words, effects or styles, and you never suggest changing the editor's work. Reply with JSON only."
)


def watch_step(step: dict, image: str | None, provider) -> dict:
    """step: {"goal", "bridgeDetail", "frontApp", "status", "before"?}; image: picture of Premiere's window after the
    step; before: picture of the editor's original (e.g. the master's word alone) to compare with.
    Returns {verdict, seen, cause, recovery, sizeLooks, tellUser, aiUsed, status}; no model or no picture: aiUsed False."""
    if not image or not Path(image).exists():
        return {"aiUsed": False, "status": "no picture of the step"}
    before = step.get("before")
    images = ([before] if before and Path(before).exists() else []) + [image]
    user = (("Picture 1: the editor's original before the step. Picture 2: after the step.\n" if len(images) == 2 else "")
            + f"Step meant to: {step.get('goal')}\n"
            f"Bridge reported: {step.get('bridgeDetail') or '-'}\n"
            f"App in front after the step: {step.get('frontApp') or 'unknown'}\n"
            f"StyleCut's own check: {step.get('status') or '-'}")
    raw, why = _ask(provider, WATCH_SYSTEM, user, WATCH_SCHEMA, images=images)
    if not raw:
        return {"aiUsed": False, "status": why}
    out = {k: raw.get(k) for k in ("verdict", "seen", "cause", "recovery", "sizeLooks", "tellUser")}
    if out["sizeLooks"] not in ("right", "too_small", "too_big", "not_applicable"):
        out["sizeLooks"] = "not_applicable"
    if out["verdict"] not in ("done", "not_done", "unclear"):
        return {"aiUsed": False, "status": "the model's answer was not usable"}
    if out["recovery"] not in ("none", "retry", "ask_user"):
        out["recovery"] = "ask_user"
    if out["cause"] not in WATCH_CAUSES:
        out["cause"] = "other"
    return {**out, "aiUsed": True, "status": why, "model": getattr(provider, "model", None)}
