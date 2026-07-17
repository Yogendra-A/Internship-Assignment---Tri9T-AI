import os
import tempfile

from reportlab.pdfgen import canvas

from app.parser import parse_pdf

PAGE_HEIGHT = 792  # US Letter, points


def _make_pdf(lines: list[tuple[str, int, bool]]) -> str:
    """lines: list of (text, font_size, bold). One drawString per line."""
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    c = canvas.Canvas(path, pagesize=(612, 792))
    y = PAGE_HEIGHT - 50
    for text, size, bold in lines:
        font = "Helvetica-Bold" if bold else "Helvetica"
        c.setFont(font, size)
        c.drawString(50, y, text)
        y -= size + 10
        if y < 50:
            c.showPage()
            y = PAGE_HEIGHT - 50
    c.save()
    return path


def test_numbered_headings_build_correct_hierarchy():
    pdf = _make_pdf([
        ("1 Overview", 14, True),
        ("Some intro body text about the device.", 10, False),
        ("1.1 Intended Use", 12, True),
        ("This device measures blood pressure.", 10, False),
        ("1.2 Contraindications", 12, True),
        ("Do not use on patients under 12.", 10, False),
        ("2 Operation", 14, True),
        ("Operating instructions follow.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        overview = next(n for n in nodes if n.heading == "Overview")
        intended_use = next(n for n in nodes if n.heading == "Intended Use")
        assert intended_use.numbering == "1.1"
        assert intended_use.level == 2
        assert overview.level == 1
        parent = nodes[intended_use.parent_index]
        assert parent.heading == "Overview"
        assert "measures blood pressure" in intended_use.body_text
    finally:
        os.remove(pdf)


def test_numbered_list_items_are_not_mistaken_for_headings():
    """
    Real-document irregularity: body text can contain a numbered list
    ("1. Normal: ...", "2. Elevated: ...") that matches the same
    NUMBERING_RE pattern as a real heading. The disambiguator is
    boldness -- these list items are plain (non-bold) body text in
    the real manual, so a non-bold numbered line must never become a
    heading/node of its own.
    """
    pdf = _make_pdf([
        ("3.3 Result Display", 12, True),
        ("Classification is as follows:", 10, False),
        ("1. Normal: systolic < 120", 10, False),
        ("2. Elevated: systolic 120-129", 10, False),
        ("3.4 Auto Shutoff", 12, True),
        ("Powers off after 60 seconds.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        headings = [n.heading for n in nodes]
        assert "Result Display" in headings
        assert "Auto Shutoff" in headings
        # The numbered list items must NOT have become their own nodes.
        assert not any("Normal" in h or "Elevated" in h for h in headings)
        result_node = next(n for n in nodes if n.heading == "Result Display")
        assert "1. Normal: systolic < 120" in result_node.body_text
        assert "2. Elevated: systolic 120-129" in result_node.body_text
    finally:
        os.remove(pdf)


def test_bold_table_header_cells_are_not_mistaken_for_headings():
    """
    Real-document irregularity: table header cells ("Parameter",
    "Value", "Code", "Meaning") are bold and short, which would match
    a naive "bold + short text" heading heuristic -- but they are not
    numbered and not meaningfully larger than body text, so they must
    stay as body text, not become spurious heading nodes.
    """
    pdf = _make_pdf([
        ("2.1 General Specifications", 12, True),
        ("Parameter", 10, True),
        ("Value", 10, True),
        ("Pressure range", 10, False),
        ("0-299 mmHg", 10, False),
        ("2.2 Cuff Specifications", 12, True),
        ("Cuff details here.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        headings = [n.heading for n in nodes]
        assert "Parameter" not in headings
        assert "Value" not in headings
        specs_node = next(n for n in nodes if n.heading == "General Specifications")
        assert "Parameter" in specs_node.body_text
        assert "Value" in specs_node.body_text
    finally:
        os.remove(pdf)


def test_heading_level_can_skip_intermediate_levels():
    """
    Real-document irregularity: "2.1.1.1 Battery Life" appears
    directly under "2.1" with no "2.1.1" heading in between. The
    stack-based parent resolution must still nest it under 2.1
    correctly rather than erroring or mis-parenting.
    """
    pdf = _make_pdf([
        ("2.1 General Specifications", 12, True),
        ("Some spec text.", 10, False),
        ("2.1.1.1 Battery Life Under Typical Use", 10, True),
        ("Batteries last 300 cycles.", 10, False),
        ("2.2 Cuff Specifications", 12, True),
        ("Cuff details.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        battery_node = next(n for n in nodes if "Battery Life" in n.heading)
        assert battery_node.level == 4
        parent = nodes[battery_node.parent_index]
        assert parent.heading == "General Specifications"
    finally:
        os.remove(pdf)


def test_sections_out_of_numeric_order_still_get_correct_parent():
    """
    Real-document irregularity: this document's actual section 3
    contains subsections numbered 3.1, 3.2, 3.4, 3.3 in that literal
    reading order (not ascending). Hierarchy must be built from
    heading LEVEL (dot count), never from the numeral's value, so
    parenting is unaffected by this kind of reordering.
    """
    pdf = _make_pdf([
        ("3 Device Operation", 14, True),
        ("3.1 Powering On", 12, True),
        ("Power on text.", 10, False),
        ("3.2 Cuff Inflation", 12, True),
        ("Inflation text.", 10, False),
        ("3.4 Auto Shutoff", 12, True),
        ("Shutoff text.", 10, False),
        ("3.3 Result Display", 12, True),
        ("Result text.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        subsection_headings = [n.heading for n in nodes if n.level == 2]
        assert subsection_headings == [
            "Powering On", "Cuff Inflation", "Auto Shutoff", "Result Display",
        ]
        parent_headings = {nodes[n.parent_index].heading for n in nodes if n.level == 2}
        assert parent_headings == {"Device Operation"}
    finally:
        os.remove(pdf)


def test_multiline_title_extracted_separately_from_sections():
    """
    Real-document irregularity: the manual's cover title wraps across
    three separate lines and carries no numbering. It must be pulled
    out as the document title, not treated as a section node.
    """
    pdf = _make_pdf([
        ("CardioTrack CT-200 Home Blood", 22, True),
        ("Pressure Monitor", 22, True),
        ("1 Device Overview", 14, True),
        ("Intro text.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        assert title == "CardioTrack CT-200 Home Blood Pressure Monitor"
        headings = [n.heading for n in nodes]
        assert "CardioTrack CT-200 Home Blood" not in headings
        assert len(nodes) == 1
        assert nodes[0].heading == "Device Overview"
    finally:
        os.remove(pdf)


def test_duplicate_sibling_headings_produce_distinct_nodes():
    """Two identically-named subsections under different parents must
    become two distinct nodes with correct, different parents."""
    pdf = _make_pdf([
        ("1 Setup", 14, True),
        ("1.1 Notes", 12, True),
        ("Setup-related notes here.", 10, False),
        ("2 Maintenance", 14, True),
        ("2.1 Notes", 12, True),
        ("Maintenance-related notes here.", 10, False),
    ])
    try:
        title, nodes = parse_pdf(pdf)
        note_nodes = [n for n in nodes if n.heading == "Notes"]
        assert len(note_nodes) == 2
        parents = {nodes[n.parent_index].heading for n in note_nodes}
        assert parents == {"Setup", "Maintenance"}
        assert note_nodes[0].content_hash != note_nodes[1].content_hash
    finally:
        os.remove(pdf)


def test_content_hash_changes_when_body_text_changes():
    pdf_a = _make_pdf([("1 Overview", 14, True), ("Version A body text.", 10, False)])
    pdf_b = _make_pdf([("1 Overview", 14, True), ("Version B body text.", 10, False)])
    try:
        _, nodes_a = parse_pdf(pdf_a)
        _, nodes_b = parse_pdf(pdf_b)
        assert nodes_a[0].content_hash != nodes_b[0].content_hash
        assert nodes_a[0].path == nodes_b[0].path  # heading/path unchanged
    finally:
        os.remove(pdf_a)
        os.remove(pdf_b)
