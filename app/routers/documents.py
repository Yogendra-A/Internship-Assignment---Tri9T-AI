import shutil
import tempfile

from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from sqlalchemy.orm import Session

from app import models, schemas, staleness
from app.database import get_db
from app.ingestion import ingest_pdf

router = APIRouter(tags=["documents"])


@router.post(
    "/documents/{document_name}/ingest",
    response_model=schemas.DocumentVersionOut,
    summary="Upload a manual as a new document version",
    description=(
        "Use `CT-200` as the document name for both PDFs. Uploading "
        "ct200_manual.pdf creates version 1; uploading ct200_manual_v2.pdf "
        "with the same name creates version 2."
    ),
)
def ingest(document_name: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Ingests `file` as the next version of the document named
    `document_name`. If a document with this name already has versions,
    the new one is matched against the current latest (see
    app/versioning.py) rather than replacing it.
    """
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    version = ingest_pdf(db, document_name, tmp_path, file.filename)
    return version


@router.get(
    "/documents/{document_id}/sections",
    response_model=list[schemas.NodeSummary],
    summary="List top-level sections",
    description="Returns the top-level sections for the requested version. Leave version empty to use the latest version.",
)
def list_top_level_sections(document_id: int, version: int | None = None, db: Session = Depends(get_db)):
    doc_version = _resolve_version(db, document_id, version)
    nodes = (
        db.query(models.Node)
        .filter(models.Node.version_id == doc_version.id, models.Node.parent_id.is_(None))
        .order_by(models.Node.order_index)
        .all()
    )
    return [_to_summary(db, n) for n in nodes]


@router.get(
    "/nodes/{node_id}",
    response_model=schemas.NodeOut,
    summary="Get one section with its full text",
)
def get_node(node_id: int, db: Session = Depends(get_db)):
    node = db.get(models.Node, node_id)
    if node is None:
        raise HTTPException(404, "node not found")
    return node


@router.get(
    "/nodes/{node_id}/children",
    response_model=list[schemas.NodeSummary],
    summary="List a section's child sections",
)
def get_node_children(node_id: int, db: Session = Depends(get_db)):
    node = db.get(models.Node, node_id)
    if node is None:
        raise HTTPException(404, "node not found")
    children = (
        db.query(models.Node)
        .filter(models.Node.parent_id == node_id)
        .order_by(models.Node.order_index)
        .all()
    )
    return [_to_summary(db, n) for n in children]


@router.get(
    "/documents/{document_id}/search",
    response_model=list[schemas.NodeSummary],
    summary="Search headings and section text",
    description="Searches the selected document version. Leave version empty to search the latest version.",
)
def search_nodes(document_id: int, q: str, version: int | None = None, db: Session = Depends(get_db)):
    doc_version = _resolve_version(db, document_id, version)
    like = f"%{q}%"
    nodes = (
        db.query(models.Node)
        .filter(
            models.Node.version_id == doc_version.id,
            (models.Node.heading.ilike(like)) | (models.Node.body_text.ilike(like)),
        )
        .order_by(models.Node.order_index)
        .all()
    )
    return [_to_summary(db, n) for n in nodes]


@router.get(
    "/nodes/{node_id}/diff",
    response_model=schemas.DiffSummary,
    summary="Check whether a section changed",
    description="Compares this node with the matching node in the latest document version.",
)
def node_diff(node_id: int, db: Session = Depends(get_db)):
    """Has this node changed compared to the latest version of the document?"""
    return staleness.node_diff_summary(db, node_id)


def _resolve_version(db: Session, document_id: int, version: int | None) -> models.DocumentVersion:
    q = db.query(models.DocumentVersion).filter_by(document_id=document_id)
    if version is not None:
        q = q.filter_by(version_number=version)
    else:
        q = q.order_by(models.DocumentVersion.version_number.desc())
    result = q.first()
    if result is None:
        raise HTTPException(404, "document/version not found")
    return result


def _to_summary(db: Session, node: models.Node) -> schemas.NodeSummary:
    has_children = db.query(models.Node).filter_by(parent_id=node.id).first() is not None
    out = schemas.NodeSummary.model_validate(node)
    out.has_children = has_children
    return out
