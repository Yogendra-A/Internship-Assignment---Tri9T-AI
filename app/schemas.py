import datetime as dt
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    version_id: int
    parent_id: Optional[int]
    logical_id: str
    heading: str
    level: int
    order_index: int
    path: str
    content_hash: str
    body_text: str


class NodeSummary(BaseModel):
    """Lighter shape for list endpoints (no body_text)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    parent_id: Optional[int]
    logical_id: str
    heading: str
    level: int
    order_index: int
    path: str
    has_children: bool = False


class DocumentVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    version_number: int
    source_filename: str
    title: str
    ingested_at: dt.datetime


class DiffSummary(BaseModel):
    changed: bool
    exists_in_latest: bool
    compared_version_number: Optional[int] = None
    old_heading: Optional[str] = None
    new_heading: Optional[str] = None
    text_diff: Optional[str] = None  # unified diff, empty if unchanged


class SelectionCreate(BaseModel):
    document_id: int
    version_id: int
    name: str
    node_ids: list[int]


class SelectionOut(BaseModel):
    id: int
    document_id: int
    version_id: int
    name: str
    node_ids: list[int]


class GenerateRequest(BaseModel):
    selection_id: int
    force_regenerate: bool = False


class TestCase(BaseModel):
    title: str
    description: str
    steps: list[str]
    expected_result: str
    priority: Literal["high", "medium", "low"]


class GenerationOut(BaseModel):
    id: str
    selection_id: int
    status: str  # "ok" | "failed"
    test_cases: list[TestCase] = []
    raw_llm_output: Optional[str] = None  # populated only when status == "failed"
    created_at: str
    source_snapshot: list[dict]  # [{node_id, logical_id, content_hash}, ...]


class StalenessOut(BaseModel):
    generation_id: str
    stale: bool
    details: list[dict]  # per-node staleness info
