# CT-200 Manual → Versioned, Browsable Tree + QA Test Case Generator

Turns the CardioTrack CT-200 manual into a structured, versioned tree,
lets you select sections and generate QA test-case ideas from an LLM,
and tracks whether previously generated test cases are still valid as
the document changes.

## Stack

- **FastAPI** + **Pydantic** — API layer
- **SQLAlchemy + SQLite** — document tree, versions, selections (relational,
  well-defined schema — a good fit for structured, queried data)
- **JSON file store** — LLM-generated test cases (variable-shaped, mostly
  read/written whole rather than queried by predicate — see
  `app/store.py` docstring for the full justification of this instead of
  MongoDB)
- **pdfplumber** — PDF parsing (pure Python, no compiled native DLL —
  chosen specifically to avoid PyMuPDF's DLL getting blocked by Windows
  Smart App Control / Application Control on locked-down machines)
- **Groq** — LLM provider for test case generation

The real `ct200_manual.pdf` and `ct200_manual_v2.pdf` are already in
`data/`.

## Setup

```bash
pip install -r requirements.txt

cp .env.example .env
# edit .env and set GROQ_API_KEY (free key: https://console.groq.com/keys)
```

## Running

```bash
uvicorn app.main:app --reload
```

API docs at `http://localhost:8000/docs` (Swagger UI — easiest way to
try every endpoint by hand).

## Running tests

```bash
python -m pytest tests/ -v
```

15 tests: 8 parser tests (each targeting one specific irregularity found
in the real CT-200 manual — numbered list items disguised as headings,
bold table-header cells, a heading level skipping a level, sections
appearing out of numeric order, a multi-line document title, duplicate
sibling headings, content-hash sensitivity), 6 version-matching tests
(exact + fuzzy + duplicate-heading disambiguation + removal), and a full
end-to-end integration test (ingest v1 → ingest v2 with an edited value →
create a v1-pinned selection → generate → confirm staleness correctly
flags the edit).

## Triggering the v1 → v2 re-ingestion flow

```bash
# v1
curl -F "file=@data/ct200_manual.pdf" http://localhost:8000/documents/CT-200/ingest

# v2 (matched against v1 automatically -- same document name)
curl -F "file=@data/ct200_manual_v2.pdf" http://localhost:8000/documents/CT-200/ingest
```

Re-ingesting under the same document name (`CT-200`) automatically
creates the next `DocumentVersion` and runs the node matcher
(`app/versioning.py`) against the current latest version. v1's nodes
are never mutated or deleted.

## End-to-end flow

1. `POST /documents/CT-200/ingest` (multipart file) — ingest a version
2. `GET /documents/{document_id}/sections?version=1` — browse top-level sections
3. `GET /nodes/{node_id}/children` — walk down the tree
4. `GET /documents/{document_id}/search?q=alarm` — search
5. `GET /nodes/{node_id}/diff` — has this node changed vs. the latest version?
6. `POST /selections` — pin a named set of nodes to a specific version
7. `POST /generations` — generate 3-5 QA test cases from a selection
8. `GET /generations/{id}` , `/generations/by-selection/{id}` , `/generations/by-node/{id}` — retrieval
9. `GET /generations/{id}/staleness` — has the underlying text changed since generation?

## Design docs

See `APPROACH.md` for the data model rationale, the version-matching
strategy and its known failure modes, the LLM prompt/retry design, and
the decision log.
