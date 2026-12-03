"""Optional AI reasoning layer, separate from deterministic execution (docs/REQUIREMENTS_2026-12.md §1).

StyleCut works fully with AI off. When a model is configured it may only *read* what was observed (the master's
Creative Decision Record and the Learning Session analysis) and propose an objective and inferences. Every inference
must cite the observed facts it rests on; anything citing nothing or an unknown fact is dropped. Inferences are never
approved, never written into the user's style and never executed: they are shown as "unconfirmed" until the user
says otherwise.

Providers (config: <StyleCut root>/.backend/ai.json, e.g. {"provider": "ollama", "model": "llama3.1"}):
  none       default. No model; the interpretation lists observed facts only.
  ollama     a local model on this Mac (http://127.0.0.1:11434 only). Nothing leaves the computer.
  anthropic  Claude through the official SDK (`pip install anthropic`). Sends clip names, timings and on-screen words
             to Anthropic, so it only runs when the config also says "allowExternal": true.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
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

    def complete(self, system: str, user: str) -> dict | None:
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

    def complete(self, system: str, user: str) -> dict | None:
        body = json.dumps({"model": self.model, "stream": False, "format": OUTPUT_SCHEMA,
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(f"{self.url}/api/chat", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(json.loads(r.read())["message"]["content"])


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

    def complete(self, system: str, user: str) -> dict | None:
        import anthropic
        client = anthropic.Anthropic()   # credentials from the environment / `ant auth login`
        resp = client.beta.messages.create(
            model=self.model, max_tokens=16000, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise ProviderUnavailable("the model declined this request")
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
        facts.append({"id": f"D{i + 1}", "ref": d["decisionId"], "kind": d["kind"],
                      "text": d["observed"] + (f" [{extra}]" if extra else "")})
    for i, e in enumerate((session_analysis or {}).get("experiments", [])[:limit]):
        facts.append({"id": f"E{i + 1}", "ref": e.get("experimentId"), "kind": "experiment",
                      "text": f"while editing, tried {e.get('subject', 'a change')} on a clip: {e.get('experimentStatus', '').replace('_', ' ')}"})
    return facts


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
