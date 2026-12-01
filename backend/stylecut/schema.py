"""Validation against the shared JSON Schema (schemas/stylecut.schema.json)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

_SCHEMA_PATH = Path(__file__).parent / "schema" / "stylecut.schema.json"


class ValidationFailed(ValueError):
    def __init__(self, entity: str, errors: list[str]):
        super().__init__(f"{entity} failed validation: " + "; ".join(errors[:5]))
        self.entity = entity
        self.errors = errors


@lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _validator(entity: str) -> Draft202012Validator:
    root = schema()
    if entity not in root["$defs"]:
        raise KeyError(f"Unknown entity {entity!r}")
    sub = {"$schema": root["$schema"], "$defs": root["$defs"], "$ref": f"#/$defs/{entity}"}
    return Draft202012Validator(sub, format_checker=FormatChecker())


def errors(entity: str, doc: Any) -> list[str]:
    out = []
    for e in sorted(_validator(entity).iter_errors(doc), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in e.path) or "<root>"
        out.append(f"{loc}: {e.message}")
    return out


def validate(entity: str, doc: Any) -> Any:
    errs = errors(entity, doc)
    if errs:
        raise ValidationFailed(entity, errs)
    return doc
