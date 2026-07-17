from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db

router = APIRouter(tags=["selections"])


@router.post(
    "/selections",
    response_model=schemas.SelectionOut,
    summary="Create a version-pinned selection",
    description="Use node IDs from the same document version. Save the returned selection ID for generation.",
)
def create_selection(payload: schemas.SelectionCreate, db: Session = Depends(get_db)):
    # Validate every node actually belongs to the stated document+version --
    # a selection is meaningless (and would break staleness lookups) if it
    # silently mixes nodes from different versions.
    nodes = db.query(models.Node).filter(models.Node.id.in_(payload.node_ids)).all()
    if len(nodes) != len(payload.node_ids):
        raise HTTPException(400, "one or more node_ids do not exist")
    for n in nodes:
        if n.document_id != payload.document_id or n.version_id != payload.version_id:
            raise HTTPException(
                400,
                f"node {n.id} does not belong to document {payload.document_id} "
                f"version {payload.version_id}",
            )

    selection = models.Selection(
        document_id=payload.document_id,
        version_id=payload.version_id,
        name=payload.name,
    )
    db.add(selection)
    db.flush()
    for node_id in payload.node_ids:
        db.add(models.SelectionNode(selection_id=selection.id, node_id=node_id))
    db.commit()
    db.refresh(selection)

    return schemas.SelectionOut(
        id=selection.id,
        document_id=selection.document_id,
        version_id=selection.version_id,
        name=selection.name,
        node_ids=payload.node_ids,
    )


@router.get(
    "/selections/{selection_id}",
    response_model=schemas.SelectionOut,
    summary="Get a saved selection",
)
def get_selection(selection_id: int, db: Session = Depends(get_db)):
    selection = db.get(models.Selection, selection_id)
    if selection is None:
        raise HTTPException(404, "selection not found")
    node_ids = [link.node_id for link in selection.node_links]
    return schemas.SelectionOut(
        id=selection.id,
        document_id=selection.document_id,
        version_id=selection.version_id,
        name=selection.name,
        node_ids=node_ids,
    )
