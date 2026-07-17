import datetime as dt
import hashlib
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models, schemas, store, staleness
from app.database import get_db
from app.llm import generate_test_cases

router = APIRouter(tags=["generations"])


def _selection_signature(selection_id: int, node_ids: list[int]) -> str:
    raw = f"{selection_id}:{','.join(str(i) for i in sorted(node_ids))}"
    return hashlib.sha256(raw.encode()).hexdigest()


@router.post(
    "/generations",
    response_model=schemas.GenerationOut,
    summary="Generate QA test cases from a selection",
    description="Submit a saved selection. The response contains 3-5 validated QA test cases when the LLM call succeeds.",
)
def create_generation(payload: schemas.GenerateRequest, db: Session = Depends(get_db)):
    """
    Duplicate-submission policy: if the exact same selection has already
    been generated, we return the EXISTING generation instead of calling
    the LLM again, unless force_regenerate=True. Rationale: generation is
    non-deterministic and costs an API call; re-running it for an
    unchanged selection would create duplicate "truth" for the same
    frozen text with no way to say which one is canonical. force_regenerate
    exists for the case where you deliberately want a fresh take (e.g. you
    changed the prompt).
    """
    selection = db.get(models.Selection, payload.selection_id)
    if selection is None:
        raise HTTPException(404, "selection not found")

    node_links = selection.node_links
    node_ids = [link.node_id for link in node_links]
    signature = _selection_signature(selection.id, node_ids)

    if not payload.force_regenerate:
        existing = store.find_by_selection_signature(signature)
        if existing is not None:
            return existing

    nodes = [db.get(models.Node, nid) for nid in node_ids]
    section_texts = [(n.heading, n.body_text) for n in nodes]

    status, test_cases, raw_output = generate_test_cases(section_texts)

    record = {
        "id": str(uuid4()),
        "selection_id": selection.id,
        "selection_signature": signature,
        "status": status,
        "test_cases": [tc.model_dump() for tc in test_cases],
        "raw_llm_output": raw_output,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_snapshot": [
            {"node_id": n.id, "logical_id": n.logical_id, "content_hash": n.content_hash}
            for n in nodes
        ],
    }
    store.append(record)
    return record


@router.get(
    "/generations/{generation_id}",
    response_model=schemas.GenerationOut,
    summary="Get a generated result",
)
def get_generation(generation_id: str):
    record = store.get(generation_id)
    if record is None:
        raise HTTPException(404, "generation not found")
    return record


@router.get(
    "/generations/by-selection/{selection_id}",
    response_model=list[schemas.GenerationOut],
    summary="List generations for a selection",
)
def get_generations_by_selection(selection_id: int):
    return store.find_by_selection_id(selection_id)


@router.get(
    "/generations/by-node/{node_id}",
    response_model=list[schemas.GenerationOut],
    summary="List generations linked to a node",
)
def get_generations_by_node(node_id: int):
    return store.find_by_node_id(node_id)


@router.get(
    "/generations/{generation_id}/staleness",
    response_model=schemas.StalenessOut,
    summary="Check whether a generation is stale",
    description="Reports whether the source text has changed since the test cases were generated.",
)
def get_generation_staleness(generation_id: str, db: Session = Depends(get_db)):
    record = store.get(generation_id)
    if record is None:
        raise HTTPException(404, "generation not found")
    return staleness.generation_staleness(db, record)
