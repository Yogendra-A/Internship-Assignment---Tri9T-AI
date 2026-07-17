"""
Data model.

Document          -- a logical document, e.g. "CT-200 Manual"
DocumentVersion   -- one ingested revision of a Document (v1, v2, ...)
Node              -- one heading/section, belongs to exactly one version.
                     `logical_id` is what ties the "same" section together
                     across versions (see app/versioning.py for how it's
                     assigned). Two Node rows in v1 and v2 that represent
                     the same section share a logical_id but are otherwise
                     completely separate rows -- v1 is never mutated.
Selection         -- a named, version-pinned set of Nodes a user picked.
SelectionNode     -- join table; each row pins one exact (node, version).

Why version-pinned selections work:
A Selection doesn't store "node logical_id X in latest version" -- it
stores actual foreign keys to specific Node rows, which belong to a
specific DocumentVersion and never change. So even after v3, v4, ... are
ingested, a Selection created against v1 still resolves to the exact v1
text. Staleness is a separate, derived question (see staleness.py):
"does this OLD selection's content differ from what's in the LATEST
version of the same logical section?"
"""
import datetime as dt

from sqlalchemy import (
    Column, Integer, String, Text, ForeignKey, DateTime, UniqueConstraint
)
from sqlalchemy.orm import relationship

from app.database import Base


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=lambda: dt.datetime.now(dt.timezone.utc))

    versions = relationship("DocumentVersion", back_populates="document")


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_number"),)

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False)
    version_number = Column(Integer, nullable=False)
    source_filename = Column(String, nullable=False)
    # Extracted document title (e.g. the manual's cover title), kept
    # separate from the Node tree -- it isn't a "section" and has no
    # body text of its own, but we don't want to lose it either.
    title = Column(String, nullable=False, default="")
    ingested_at = Column(DateTime, default=lambda: dt.datetime.now(dt.timezone.utc))

    document = relationship("Document", back_populates="versions")
    nodes = relationship("Node", back_populates="version")


class Node(Base):
    __tablename__ = "nodes"

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False)
    version_id = Column(Integer, ForeignKey("document_versions.id"), nullable=False)

    # Self-referential: parent lives in the SAME version.
    parent_id = Column(Integer, ForeignKey("nodes.id"), nullable=True)

    # Stable identity across versions. Assigned by the matcher in
    # versioning.py. Two nodes with the same logical_id in different
    # versions represent "the same section" (whether its text changed
    # or not -- see `content_hash` for that).
    logical_id = Column(String, nullable=False, index=True)

    heading = Column(String, nullable=False)
    level = Column(Integer, nullable=False)          # 1 = top-level, etc.
    order_index = Column(Integer, nullable=False)    # sibling order
    body_text = Column(Text, nullable=False, default="")

    # Materialized heading path, e.g. "1 > 1.2 > 1.2.3", used by the
    # matcher as its primary signal. See versioning.py docstring for why.
    path = Column(String, nullable=False)

    # sha256(heading + body_text). Used for staleness detection: if a
    # later version's node with the same logical_id has a different
    # content_hash, the section changed.
    content_hash = Column(String, nullable=False)

    version = relationship("DocumentVersion", back_populates="nodes")
    children = relationship("Node")


class Selection(Base):
    __tablename__ = "selections"

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False)
    version_id = Column(Integer, ForeignKey("document_versions.id"), nullable=False)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=lambda: dt.datetime.now(dt.timezone.utc))

    node_links = relationship("SelectionNode", back_populates="selection")


class SelectionNode(Base):
    __tablename__ = "selection_nodes"

    id = Column(Integer, primary_key=True)
    selection_id = Column(Integer, ForeignKey("selections.id"), nullable=False)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)

    selection = relationship("Selection", back_populates="node_links")
    node = relationship("Node")
