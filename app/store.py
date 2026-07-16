"""
Simple JSON-file store for LLM generation output, standing in for a
NoSQL store per the assignment's "well-justified JSON store" option.

Why not just another SQL table: generation output is a variable-shaped
blob (list of test cases with free-form step arrays) that we mostly
read/write whole, not query into with SQL predicates -- a
document-shaped store is a better fit, and a JSON file needs zero
extra infrastructure to run/demo. Documented tradeoff: no concurrent
write safety and no real query language -- fine for an assignment/demo,
called out explicitly as something a production version would need to
replace with real MongoDB/Postgres-JSONB.

Each record:
{
  "id": "<uuid>",
  "selection_id": int,
  "selection_signature": "<hash of sorted node_ids>",  # for de-dup
  "status": "ok" | "failed",
  "test_cases": [...],
  "raw_llm_output": str | None,
  "created_at": iso timestamp,
  "source_snapshot": [{"node_id": int, "logical_id": str, "content_hash": str}, ...]
}
"""
from __future__ import annotations

import json
import os
import threading
from typing import Optional

from app.config import settings

_lock = threading.Lock()


def _load() -> list[dict]:
    if not os.path.exists(settings.generations_store_path):
        return []
    with open(settings.generations_store_path, "r") as f:
        content = f.read().strip()
        return json.loads(content) if content else []


def _save(records: list[dict]) -> None:
    with open(settings.generations_store_path, "w") as f:
        json.dump(records, f, indent=2)


def append(record: dict) -> None:
    with _lock:
        records = _load()
        records.append(record)
        _save(records)


def all_records() -> list[dict]:
    with _lock:
        return _load()


def get(generation_id: str) -> Optional[dict]:
    with _lock:
        for r in _load():
            if r["id"] == generation_id:
                return r
    return None


def find_by_selection_signature(signature: str) -> Optional[dict]:
    with _lock:
        # Most recent one wins if there are somehow several.
        matches = [r for r in _load() if r.get("selection_signature") == signature]
        return matches[-1] if matches else None


def find_by_selection_id(selection_id: int) -> list[dict]:
    with _lock:
        return [r for r in _load() if r["selection_id"] == selection_id]


def find_by_node_id(node_id: int) -> list[dict]:
    with _lock:
        return [
            r for r in _load()
            if any(s["node_id"] == node_id for s in r.get("source_snapshot", []))
        ]
