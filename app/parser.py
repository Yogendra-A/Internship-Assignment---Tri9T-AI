"""
Turns a PDF into (document_title, flat_nodes) where flat_nodes is a
list of ParsedNode objects with parent/child relationships already
resolved (via `parent_index`, an index into the same list -- the
caller wires these into real Node rows once it has a version_id).

Uses pdfplumber (pure Python, built on pdfminer.six) rather than
PyMuPDF specifically because PyMuPDF ships a compiled native DLL that
gets blocked outright by Windows Smart App Control / Application
Control policies on some locked-down machines -- pdfplumber has no
such dependency.

Strategy (three signals, cross-checked against each other):
  1. Numbering pattern in the heading text itself, e.g. "1.2.3 Alarm
     Limits" -- the strongest signal, and gives both level and
     ordering directly. BUT numbering alone is not sufficient: this
     document (like most real manuals) also contains numbered LIST
     ITEMS inside body paragraphs (e.g. "1. Normal: systolic < 120...")
     that match the exact same pattern. The disambiguator is
     boldness -- every real heading in this document is bold, every
     numbered list item is not. A numbered-but-not-bold line is
     treated as body text, never as a heading.
  2. Font size, used only for the small number of headings that
     aren't numbered at all (currently just the document title). We
     deliberately do NOT use "bold + short text" as a heading signal
     on its own, because this document's tables have bold header
     cells ("Parameter", "Value", "Code", "Meaning") that are visually
     identical to a heading by that test and would be misclassified.
  3. Position: anything before the first bold+numbered heading is
     assumed to be front-matter (title) rather than a section, since
     the title in this document isn't numbered and wraps across
     several lines.

This is deliberately NOT a generic PDF parser -- see SKILL/assignment
note. Known irregularities discovered in the real CT-200 manual and
how they're handled are listed in APPROACH.md; each has a matching
unit test in tests/test_parser.py.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import pdfplumber

NUMBERING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.+)$")

# Words within this many points of vertical position are considered
# part of the same visual line (handles tiny sub-pixel jitter between
# words pdfplumber reports on the same printed line).
LINE_TOLERANCE = 2.0


@dataclass
class ParsedNode:
    heading: str
    level: int
    body_text: str = ""
    parent_index: int | None = None   # index into the flat list this came from
    order_index: int = 0
    path: str = ""                    # filled in after tree is built
    numbering: str | None = None      # e.g. "1.2.3", None if unnumbered
    content_hash: str = field(default="", init=False)

    def finalize_hash(self):
        h = hashlib.sha256()
        h.update((self.heading.strip() + "\n" + self.body_text.strip()).encode("utf-8"))
        self.content_hash = h.hexdigest()


def _extract_lines(pdf_path: str):
    """Yield (text, size, is_bold, page_num) for every visual line in the doc."""
    with pdfplumber.open(pdf_path) as pdf:
        for page_num, page in enumerate(pdf.pages):
            words = page.extract_words(extra_attrs=["size", "fontname"])
            if not words:
                continue
            words.sort(key=lambda w: (round(w["top"], 1), w["x0"]))

            current_line: list[dict] = []
            current_line_top: float | None = None

            def emit():
                if not current_line:
                    return None
                text = " ".join(w["text"] for w in current_line).strip()
                if not text:
                    return None
                size = current_line[0]["size"]
                is_bold = "bold" in current_line[0]["fontname"].lower()
                return text, size, is_bold, page_num

            for w in words:
                top = w["top"]
                if current_line_top is None or abs(top - current_line_top) <= LINE_TOLERANCE:
                    current_line.append(w)
                    current_line_top = current_line[0]["top"]
                else:
                    result = emit()
                    if result:
                        yield result
                    current_line = [w]
                    current_line_top = w["top"]
            result = emit()
            if result:
                yield result


def _looks_like_unnumbered_heading(text: str, size: float, body_size_mode: float) -> bool:
    """
    Fallback for headings that carry no numbering at all (this
    document only needs this for the title, but kept general for
    Appendix/Glossary-style headings other manuals might have).

    Deliberately does NOT treat "bold + short text" alone as a
    heading signal -- this document's table header cells ("Parameter",
    "Value", "Code") are bold and short but are not headings. Font
    size must be meaningfully larger than the body text, or the line
    must be a multi-word all-caps phrase.
    """
    if len(text) > 120:
        return False
    if size > body_size_mode + 1.0:
        return True
    if text.isupper() and 2 <= len(text.split()) <= 10:
        return True
    return False


def parse_pdf(pdf_path: str) -> tuple[str, list[ParsedNode]]:
    lines = list(_extract_lines(pdf_path))
    if not lines:
        return "", []

    # Body font size = mode of all sizes (headings are the minority/outliers).
    sizes = [round(s, 1) for _, s, _, _ in lines]
    body_size_mode = max(set(sizes), key=sizes.count)

    flat: list[ParsedNode] = []
    stack: list[tuple[int, int]] = []  # (level, index into flat)
    current_body_buffer: list[str] = []
    title_parts: list[str] = []
    seen_first_heading = False
    order_counters: dict[int, int] = {}

    def flush_body():
        if flat and current_body_buffer:
            flat[-1].body_text = (
                flat[-1].body_text + "\n" + "\n".join(current_body_buffer)
            ).strip()
        current_body_buffer.clear()

    for text, size, is_bold, page_num in lines:
        m = NUMBERING_RE.match(text)

        # A numbered heading MUST be bold -- this is what separates a
        # real heading ("1.2.3 Alarm Limits") from a numbered list
        # item inside body text ("1. Normal: systolic < 120...").
        if m and is_bold:
            numbering, heading_text = m.group(1), m.group(2)
            level = numbering.count(".") + 1
            seen_first_heading = True
        elif not seen_first_heading:
            # Front matter before the first real section heading --
            # this document's title, which wraps across several lines
            # and carries no numbering at all.
            title_parts.append(text)
            continue
        elif not m and _looks_like_unnumbered_heading(text, size, body_size_mode):
            numbering, heading_text = None, text
            level = 1 if size > body_size_mode + 3 else 2
        else:
            # Either a numbered-but-not-bold list item, or ordinary
            # body text (including table cell text) -- both go into
            # the body of whichever heading is currently open.
            current_body_buffer.append(text)
            continue

        flush_body()

        # Pop stack until we find the right parent level. Note: this
        # is robust to sections appearing out of numeric order (e.g.
        # this document's real 3.1, 3.2, 3.4, 3.3 sequence) because
        # it only ever looks at LEVEL, never at the numeral value --
        # each still gets the correct parent, just in physical reading
        # order rather than numeric order for sibling order_index.
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_index = stack[-1][1] if stack else None

        order_counters[level] = order_counters.get(level, 0) + 1
        node = ParsedNode(
            heading=heading_text,
            level=level,
            parent_index=parent_index,
            order_index=order_counters[level],
            numbering=numbering,
        )
        flat.append(node)
        stack.append((level, len(flat) - 1))

    flush_body()

    # Build materialized paths and finalize hashes.
    for i, node in enumerate(flat):
        chain = []
        n = node
        while n is not None:
            chain.append(n.heading)
            n = flat[n.parent_index] if n.parent_index is not None else None
        node.path = " > ".join(reversed(chain))
        node.finalize_hash()

    title = " ".join(title_parts).strip()
    return title, flat
