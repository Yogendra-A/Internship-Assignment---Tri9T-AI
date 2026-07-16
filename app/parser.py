"""
Turns a PDF into a flat list of ParsedNode objects with parent/child
relationships already resolved (via `parent_index`, an index into the
same list -- the caller wires these into real Node rows once it has a
version_id).

Strategy (two signals, cross-checked against each other):
  1. Numbering pattern in the heading text itself, e.g. "1.2.3 Alarm
     Limits" -- this is the strongest signal because it's explicit and
     survives font-rendering weirdness. We parse the dotted numeral to
     get both the level and the ordering.
  2. Font size / boldness, extracted via PyMuPDF's span-level dict, used
     as a fallback for headings that aren't numbered (e.g. "Appendix A",
     "Glossary") and as a sanity check against (1).

This is deliberately NOT a generic PDF parser -- see SKILL/assignment
note. It's tuned to documents that mix numbered technical sections with
occasional unnumbered ones, which is what a device manual looks like.
Known-handled irregularities are listed in APPROACH.md once we've
inspected the real CT-200 files; each one has a matching unit test in
tests/test_parser.py.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import fitz  # PyMuPDF

NUMBERING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.+)$")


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


# TODO (known gap, see APPROACH.md decision log): tables that span a
# page break can interleave with the following heading's text in
# PyMuPDF's line-level extraction. We don't detect tables at all yet --
# such rows are silently absorbed into whichever body_text buffer is
# currently open. Needs real table detection (e.g. page.find_tables())
# once we've seen how tables actually appear in the CT-200 manual.


def _extract_spans(pdf_path: str):
    """Yield (text, size, is_bold, page_num) for every line in the doc."""
    doc = fitz.open(pdf_path)
    for page_num, page in enumerate(doc):
        raw = page.get_text("dict")
        for block in raw.get("blocks", []):
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                if not spans:
                    continue
                text = "".join(s["text"] for s in spans).strip()
                if not text:
                    continue
                # Use the first span's formatting as representative of the line.
                size = spans[0]["size"]
                is_bold = bool(spans[0]["flags"] & 2**4)  # bit 4 = bold in PyMuPDF
                yield text, size, is_bold, page_num
    doc.close()


def _looks_like_heading(text: str, size: float, is_bold: bool, body_size_mode: float) -> bool:
    if NUMBERING_RE.match(text):
        return True
    if len(text) > 120:
        return False  # too long to be a heading
    if size > body_size_mode + 1.0:
        return True
    if is_bold and size >= body_size_mode and text == text.strip() and len(text.split()) <= 12:
        return True
    if text.isupper() and 2 <= len(text.split()) <= 10:
        return True
    return False


def parse_pdf(pdf_path: str) -> list[ParsedNode]:
    lines = list(_extract_spans(pdf_path))
    if not lines:
        return []

    # Body font size = mode of all sizes (headings are the minority/outliers).
    sizes = [round(s, 1) for _, s, _, _ in lines]
    body_size_mode = max(set(sizes), key=sizes.count)

    flat: list[ParsedNode] = []
    stack: list[tuple[int, int]] = []  # (level, index into flat)
    current_body_buffer: list[str] = []

    def flush_body():
        if flat and current_body_buffer:
            flat[-1].body_text = (
                flat[-1].body_text + "\n" + "\n".join(current_body_buffer)
            ).strip()
        current_body_buffer.clear()

    order_counters: dict[int, int] = {}

    for text, size, is_bold, page_num in lines:
        m = NUMBERING_RE.match(text)
        if m:
            numbering, heading_text = m.group(1), m.group(2)
            level = numbering.count(".") + 1
        elif _looks_like_heading(text, size, is_bold, body_size_mode):
            numbering, heading_text = None, text
            level = 1 if size > body_size_mode + 3 else 2
        else:
            current_body_buffer.append(text)
            continue

        flush_body()

        # Pop stack until we find the right parent level.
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
        parts = []
        idx = i
        chain = []
        n = node
        while n is not None:
            chain.append(n.heading)
            n = flat[n.parent_index] if n.parent_index is not None else None
        node.path = " > ".join(reversed(chain))
        node.finalize_hash()

    return flat
