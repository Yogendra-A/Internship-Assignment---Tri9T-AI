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

Two signals, in order of trust:
1. **Explicit numbering** in the heading text (`1.2.3 Alarm Limits`) —
   parsed with a regex, gives both level and order directly. Most
   reliable because it survives font-rendering inconsistencies.
2. **Font size / boldness** (via PyMuPDF span data) — fallback for
   unnumbered headings (Appendix, Glossary, etc.) and a sanity check.

Body text between two headings is attached to the *preceding* heading.
Tree structure comes from a level stack: when a new heading's level is
`<=` the top of the stack, we pop until we find its parent.

*This module will need a second pass once we've inspected the real
CT-200 PDF* — synthetic test PDFs can't reproduce every real-world
irregularity (multi-column layout, headers/footers repeating on every
page, inconsistent numbering, tables). Each irregularity found gets an
explicit unit test in `tests/test_parser.py`, per the assignment's
requirement of at least 3 tests targeting discovered edge cases.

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
a Pydantic `TestCase` schema. On parse/validation failure, retries with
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

**Name one input you did not handle, and what your system does when it
sees it.**
A PDF where a table spans a page break, so PyMuPDF's block/line
extraction interleaves table rows with the following section's heading
text. My parser has no table-detection logic at all right now — it will
silently absorb table row text into whichever heading's body_text
buffer is currently open, rather than erroring. This is the irregularity
I expect to hit first against the real CT-200 manual and haven't fixed
yet — see the TODO in `app/parser.py` once real-document quirks are in.
