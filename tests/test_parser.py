import os
import tempfile

import fitz
import pytest

from app.parser import parse_pdf


def _make_pdf(lines: list[tuple[str, int]]) -> str:
    """lines: list of (text, font_size). Body text uses size 10."""
    doc = fitz.open()
    page = doc.new_page()
    y = 50
    for text, size in lines:
        page.insert_text((50, y), text, fontsize=size)
        y += size + 6
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    doc.save(path)
    doc.close()
    return path


def test_numbered_headings_build_correct_hierarchy():
    pdf = _make_pdf([
        ("1 Overview", 14),
        ("Some intro body text about the device.", 10),
        ("1.1 Intended Use", 12),
        ("This device measures blood pressure.", 10),
        ("1.2 Contraindications", 12),
        ("Do not use on patients under 12.", 10),
        ("2 Operation", 14),
        ("Operating instructions follow.", 10),
    ])
    try:
        nodes = parse_pdf(pdf)
        headings = [n.heading for n in nodes]
        # Parser stores numbering separately (n.numbering) from the clean
        # heading text -- "1 Overview" -> numbering="1", heading="Overview".
        assert "Overview" in headings
        assert "Intended Use" in headings

        overview = next(n for n in nodes if n.heading == "Overview")
        intended_use = next(n for n in nodes if n.heading == "Intended Use")
        assert intended_use.numbering == "1.1"
        assert intended_use.level == 2
        assert overview.level == 1
        # 1.1's parent should be "1 Overview"
        parent = nodes[intended_use.parent_index]
        assert parent.heading == "Overview"
        assert "measures blood pressure" in intended_use.body_text
    finally:
        os.remove(pdf)


def test_duplicate_sibling_headings_produce_distinct_nodes():
    """Two identically-named subsections under different parents must
    become two distinct nodes with correct, different parents."""
    pdf = _make_pdf([
        ("1 Setup", 14),
        ("1.1 Notes", 12),
        ("Setup-related notes here.", 10),
        ("2 Maintenance", 14),
        ("2.1 Notes", 12),
        ("Maintenance-related notes here.", 10),
    ])
    try:
        nodes = parse_pdf(pdf)
        note_nodes = [n for n in nodes if n.heading == "Notes"]
        assert len(note_nodes) == 2
        parents = {nodes[n.parent_index].heading for n in note_nodes}
        assert parents == {"Setup", "Maintenance"}
        # distinct content -> distinct hashes even though headings match
        assert note_nodes[0].content_hash != note_nodes[1].content_hash
    finally:
        os.remove(pdf)


def test_content_hash_changes_when_body_text_changes():
    pdf_a = _make_pdf([("1 Overview", 14), ("Version A body text.", 10)])
    pdf_b = _make_pdf([("1 Overview", 14), ("Version B body text.", 10)])
    try:
        nodes_a = parse_pdf(pdf_a)
        nodes_b = parse_pdf(pdf_b)
        assert nodes_a[0].content_hash != nodes_b[0].content_hash
        assert nodes_a[0].path == nodes_b[0].path  # heading/path unchanged
    finally:
        os.remove(pdf_a)
        os.remove(pdf_b)
