# Approach Document

## Data model

`Document` → `DocumentVersion` (1..n) → `Node` (tree, one set per version).

The key design choice is **`Node.logical_id`**, separate from the row's
own primary key. Every ingested version gets entirely new `Node` rows
(v1's rows are never touched again) but nodes representing "the same
section" across versions share a `logical_id`, assigned by the matcher
in `app/versioning.py`. This is what makes both staleness detection and
version-pinned selections possible without ever mutating history.

`Selection` doesn't reference `logical_id` — it references real `Node`
foreign keys, which belong to one specific version and never change. So
a selection made against v1 always resolves to v1's exact text, forever,
even after v5 is ingested. Staleness is answered separately, on demand,
by looking up whatever node in the *current latest* version shares the
selected node's `logical_id` and comparing `content_hash`.

## PDF parsing (`app/parser.py`)

### OCR decision

The supplied CT-200 PDFs are born-digital PDFs with an extractable text
layer, so OCR was not necessary for these inputs. The implementation uses
pdfplumber to preserve the text and font metadata needed to distinguish
headings from numbered list items. This is a deliberate input-specific
choice, not a claim that the parser handles scanned PDFs.

A production version handling scanned manuals would add an OCR fallback,
such as Tesseract or OCRmyPDF, and then pass the OCR text through the same
hierarchy reconstruction and validation steps. OCR output would also need
additional review because recognition errors could change headings, numbers,
or safety-critical values.

Uses **pdfplumber** (pure Python), not PyMuPDF — PyMuPDF ships a
compiled native DLL that Windows Smart App Control / Application
Control blocks outright on some machines. pdfplumber has no such
dependency and is equally capable here.

Two signals, in order of trust:

1. **Explicit numbering** in the heading text (`1.2.3 Alarm Limits`),
   combined with **boldness**. Numbering alone is not sufficient in
   the real manual: it contains numbered list items inside body
   paragraphs (`"1. Normal: systolic < 120..."`) that match the exact
   same pattern as a real heading. The disambiguator, confirmed by
   inspecting the actual PDF's font data, is that every real heading
   is bold and every numbered list item is not — so a numbered line is
   only treated as a heading if it's also bold.

2. **Font size**, used only for the handful of headings that aren't
   numbered at all (in this document, just the title). Deliberately
   does **not** use "bold + short text" as a signal on its own: the
   manual's tables have bold header cells (`Parameter`, `Value`,
   `Code`, `Meaning`) that would otherwise be misclassified as
   headings.

3. **Position**: any line before the first bold+numbered heading is
   treated as document front-matter (the title), since this manual's
   title wraps across three separate lines with no numbering.

**Irregularities found in the real `ct200_manual.pdf` and how each is
handled** (each has a dedicated unit test in `tests/test_parser.py`):

| Irregularity | Handling |
|---|---|
| Numbered list items match the heading regex | Require boldness in addition to the numbering match |
| Bold table header cells look like short bold headings | Removed the "bold + short text" fallback entirely; unnumbered headings need a real size jump or ALL CAPS |
| `2.1.1.1 Battery Life` appears directly under `2.1` with no `2.1.1` | Stack-based parent resolution only pops on level, never assumes contiguous numbering — works automatically |
| Section 3 contains subsections numbered `3.1, 3.2, 3.4, 3.3` (out of order) | Parenting is derived from heading *level* (dot count), never the numeral's value, so hierarchy is unaffected; sibling `order_index` reflects physical reading order |
| Document title wraps across 3 lines, no numbering | Extracted separately into `DocumentVersion.title`, not injected into the section tree |
| Page-break reflow can shift where a line falls without changing content | Parser concatenates spans across all pages before processing, so page boundaries never affect body-text order |

Body text between two headings is attached to the *preceding* heading;
table rows (no real table detection) are captured as flattened lines
in the enclosing section's body text — nothing is lost, but a table's
row/column structure isn't reconstructed as a distinct object. This is
a deliberate simplification (see decision log).

## Version matching (`app/versioning.py`)

Pass 1: exact materialized-path match (cheap, deterministic, correct
for "content edited, structure untouched" — the common case).

Pass 2: fuzzy fallback for anything path-matching missed — heading text
similarity (difflib) + bonuses for matching level and matching parent.
Candidates are scored, sorted, and assigned greedily highest-score-first
so contested claims go to the best pair, and each old node can be
claimed at most once (prevents two new sections collapsing onto one
logical_id).

Anything left over is either a new node (fresh `logical_id`) or, from
the old side, an implicitly removed one.

**Known failure modes** (see also code docstring):

- A section renamed *and* moved *and* edited in the same release can
  score below threshold on both passes → treated as delete + add
  instead of one edited node. Accepted deliberately: a false split is
  recoverable (a human just sees two entries), a false merge is not
  (silently wrong traceability).

- Duplicate sibling headings (e.g. two "Notes" sections) are
  disambiguated by parent, not title. If their relative order *and*
  content both change in the same release, the matcher can swap their
  identities — this is the single case flagged explicitly in the
  decision log below as the input we know we don't handle.

## LLM generation (`app/llm.py`)

Prompt requires a JSON array only (no prose/fences), validated against
a Pydantic `TestCase` schema. The schema restricts `priority` to `high`,
`medium`, or `low`, and the response validator requires exactly 3–5
test-case objects. On parse/validation failure, retries with
an explicit "your last response was invalid" follow-up, up to
`LLM_MAX_RETRIES` extra attempts (default 2, so 3 attempts total). If
every attempt fails, the generation is stored with `status="failed"`
and the last raw output attached — never silently returned as an empty
or fabricated success. This makes failure visible and queryable via the
same retrieval endpoints as successful generations.

**Duplicate submission policy:** submitting the same `selection_id`
twice returns the *existing* generation instead of calling the LLM
again, unless `force_regenerate=true` is passed. Rationale: LLM output
is non-deterministic; silently creating a second "truth" for the same
frozen text would leave no way to say which one is canonical. A caller
who deliberately wants a fresh take (e.g. after changing the prompt)
can force it explicitly.

## Staleness (`app/staleness.py`)

`content_hash = sha256(heading + body_text)`. At retrieval time we look
up the node sharing the selection's `logical_id` in the *current latest*
version and compare hashes. If it's missing entirely, the section was
removed (flagged distinctly from "edited"). If the hash differs, we
return a unified diff of the old vs. new body text.

**Honest limitation:** the hash treats a one-word wording fix and a
changed numeric threshold identically — both flip the hash. We
deliberately don't attempt semantic weighting of *how much* a change
matters; we surface that it changed, with a diff, and leave the
judgment call to the human reviewing test cases. A false "not stale"
because we tried to be clever about severity would be worse than an
extra manual glance at an unchanged-looking diff.

## Decision log

**What's the one part of this system most likely to silently give
wrong results without erroring?**

The fuzzy version-matching fallback (Pass 2 in `versioning.py`). It's
a similarity score with a threshold — there's no hard signal telling
us we got it wrong. A section that gets renamed just enough to dodge
the threshold, or a rare case where two genuinely different sections
happen to score above it, produces a wrong-but-plausible-looking
`logical_id` mapping with no exception thrown anywhere. I'd catch this
by logging every Pass-2 match (score + both headings) at ingestion time
so a human can spot-check the borderline ones, rather than trusting the
threshold blindly.

**Where did you choose simplicity over correctness because of time,
and what would break first in production?**

The JSON file store (`app/store.py`) has no concurrent-write safety —
it's a lock inside a single process, not a real transactional store.
Two simultaneous `POST /generations` calls could race on read-modify-write.
In production this is the first thing to break under real traffic; the
fix is a real document store (Mongo/Postgres JSONB) with atomic upserts,
which is exactly the swap the assignment anticipates by calling this a
NoSQL substitute.

**Name one input you did not handle, and what does your system do when it
sees it?**

Table structure. The real CT-200 manual has two tables (general specs,
error codes) rendered as plain text rows with no markup distinguishing
them from prose. My parser has no table detection at all — each row
is captured correctly as flattened text inside the enclosing section's
`body_text` (verified against the real PDF: no data is lost), but the
row/column structure itself is gone, so "give me just the E3 row" isn't
queryable, only "give me all of section 4.2's text, including the E3
row somewhere in it." A production version would need real table
detection (e.g. `pdfplumber`'s `page.extract_tables()`) to reconstruct
rows/columns as structured data rather than flattened lines.
