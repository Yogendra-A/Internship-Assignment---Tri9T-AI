"""
Staleness detection: was a generation created from text that has since
changed?

A generation's source_snapshot freezes, at generation time, the
(node_id, logical_id, content_hash) of every node it was built from.
At retrieval time we:
  1. Find the document's current latest DocumentVersion.
  2. For each snapshot entry, look up the Node row in that latest
     version sharing the same logical_id.
  3. If no such node exists -> the section was removed. Stale, flagged
     clearly as removal rather than edit.
  4. If it exists but content_hash differs -> stale, with a unified
     diff of old vs new body_text so a human can see what changed.
  5. If content_hash matches -> not stale.

Honesty about limits (also in APPROACH.md decision log): content_hash
is computed over heading+body_text as a whole. A one-word wording fix
and a changed numeric threshold both flip the hash identically -- we
deliberately do NOT try to semantically weight the diff (e.g. "numbers
changed = more severe"). We only tell you THAT it changed and show you
the diff; deciding whether a given change matters is left to the human
reviewing test cases, which we think is the right call for a QA
workflow where false confidence is worse than a extra manual glance.
"""
from __future__ import annotations

import difflib

from sqlalchemy.orm import Session

from app import models


def get_latest_version(db: Session, document_id: int) -> models.DocumentVersion | None:
    return (
        db.query(models.DocumentVersion)
        .filter(models.DocumentVersion.document_id == document_id)
        .order_by(models.DocumentVersion.version_number.desc())
        .first()
    )


def node_diff_summary(db: Session, node_id: int) -> dict:
    """
    Given ANY node_id (from any version), compare it to whatever node
    shares its logical_id in the latest version of the same document.
    """
    node = db.get(models.Node, node_id)
    if node is None:
        return {"changed": False, "exists_in_latest": False, "error": "node not found"}

    latest_version = get_latest_version(db, node.document_id)
    latest_node = (
        db.query(models.Node)
        .filter(
            models.Node.document_id == node.document_id,
            models.Node.version_id == latest_version.id,
            models.Node.logical_id == node.logical_id,
        )
        .first()
    )

    if latest_node is None:
        return {
            "changed": True,
            "exists_in_latest": False,
            "compared_version_number": latest_version.version_number,
            "old_heading": node.heading,
            "new_heading": None,
            "text_diff": None,
        }

    if latest_node.content_hash == node.content_hash:
        return {
            "changed": False,
            "exists_in_latest": True,
            "compared_version_number": latest_version.version_number,
            "old_heading": node.heading,
            "new_heading": latest_node.heading,
            "text_diff": "",
        }

    diff = "\n".join(
        difflib.unified_diff(
            node.body_text.splitlines(),
            latest_node.body_text.splitlines(),
            fromfile=f"v{node.version.version_number}",
            tofile=f"v{latest_version.version_number}",
            lineterm="",
        )
    )
    return {
        "changed": True,
        "exists_in_latest": True,
        "compared_version_number": latest_version.version_number,
        "old_heading": node.heading,
        "new_heading": latest_node.heading,
        "text_diff": diff,
    }


def generation_staleness(db: Session, generation_record: dict) -> dict:
    details = []
    any_stale = False
    for entry in generation_record.get("source_snapshot", []):
        diff = node_diff_summary(db, entry["node_id"])
        diff["node_id"] = entry["node_id"]
        diff["logical_id"] = entry["logical_id"]
        if diff.get("changed"):
            any_stale = True
        details.append(diff)
    return {
        "generation_id": generation_record["id"],
        "stale": any_stale,
        "details": details,
    }
