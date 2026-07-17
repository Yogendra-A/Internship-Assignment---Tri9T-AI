from __future__ import annotations

from sqlalchemy.orm import Session

from app import models
from app.parser import parse_pdf, ParsedNode
from app.versioning import MatchableNode, assign_logical_ids


def ingest_pdf(db: Session, document_name: str, pdf_path: str, filename: str) -> models.DocumentVersion:
    """
    Ingests pdf_path as the next version of `document_name`. Creates the
    Document if it doesn't exist yet. Matches nodes against the current
    latest version (if any) to assign logical_ids.
    """
    document = db.query(models.Document).filter_by(name=document_name).first()
    if document is None:
        document = models.Document(name=document_name)
        db.add(document)
        db.flush()

    prev_version = (
        db.query(models.DocumentVersion)
        .filter_by(document_id=document.id)
        .order_by(models.DocumentVersion.version_number.desc())
        .first()
    )
    next_version_number = (prev_version.version_number + 1) if prev_version else 1

    title, parsed_nodes = parse_pdf(pdf_path)

    version = models.DocumentVersion(
        document_id=document.id,
        version_number=next_version_number,
        source_filename=filename,
        title=title,
    )
    db.add(version)
    db.flush()

    if prev_version is not None:
        old_db_nodes = db.query(models.Node).filter_by(version_id=prev_version.id).all()
        old_matchable = [
            MatchableNode(
                index=n.id, path=n.path, heading=n.heading,
                level=n.level, order_index=n.order_index, logical_id=n.logical_id,
            )
            for n in old_db_nodes
        ]
        new_matchable = [
            MatchableNode(index=i, path=pn.path, heading=pn.heading,
                          level=pn.level, order_index=pn.order_index)
            for i, pn in enumerate(parsed_nodes)
        ]
        logical_id_map = assign_logical_ids(old_matchable, new_matchable)
    else:
        from uuid import uuid4
        logical_id_map = {i: str(uuid4()) for i in range(len(parsed_nodes))}

    # Persist nodes, translating ParsedNode.parent_index (index into the
    # flat parsed list) into real parent Node.id values.
    index_to_db_id: dict[int, int] = {}
    for i, pn in enumerate(parsed_nodes):
        parent_db_id = index_to_db_id.get(pn.parent_index) if pn.parent_index is not None else None
        node = models.Node(
            document_id=document.id,
            version_id=version.id,
            parent_id=parent_db_id,
            logical_id=logical_id_map[i],
            heading=pn.heading,
            level=pn.level,
            order_index=pn.order_index,
            body_text=pn.body_text,
            path=pn.path,
            content_hash=pn.content_hash,
        )
        db.add(node)
        db.flush()  # need node.id before children reference it as parent
        index_to_db_id[i] = node.id

    db.commit()
    db.refresh(version)
    return version
