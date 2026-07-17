"""
End-to-end smoke test: ingest v1, ingest v2 (with one section edited),
create a selection against v1, generate (mocked LLM), then confirm
staleness detection correctly flags the edited section.

Uses its own throwaway SQLite DB file and JSON store so it doesn't
touch the dev tri9t.db.
"""
import os
import tempfile

import pytest
from reportlab.pdfgen import canvas
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = "sqlite:///./test_integration.db"
os.environ["GENERATIONS_STORE_PATH"] = "./test_integration_store.json"

from app.main import app  # noqa: E402
from app import store as store_module  # noqa: E402

client = TestClient(app)

PAGE_HEIGHT = 792


def _make_pdf(lines):
    """lines: list of (text, size, bold)."""
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    c = canvas.Canvas(path, pagesize=(612, 792))
    y = PAGE_HEIGHT - 50
    for text, size, bold in lines:
        font = "Helvetica-Bold" if bold else "Helvetica"
        c.setFont(font, size)
        c.drawString(50, y, text)
        y -= size + 10
    c.save()
    return path


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    from app.database import engine
    engine.dispose()
    for f in ("./test_integration.db", "./test_integration_store.json"):
        if os.path.exists(f):
            try:
                os.remove(f)
            except PermissionError:
                pass


def test_full_flow(monkeypatch):
    v1_pdf = _make_pdf([
        ("1 Overview", 14, True),
        ("Device measures blood pressure via oscillometric method.", 10, False),
        ("1.1 Alarm Limits", 12, True),
        ("Systolic alarm threshold is 180 mmHg.", 10, False),
    ])
    v2_pdf = _make_pdf([
        ("1 Overview", 14, True),
        ("Device measures blood pressure via oscillometric method.", 10, False),
        ("1.1 Alarm Limits", 12, True),
        ("Systolic alarm threshold is 200 mmHg.", 10, False),  # <-- changed threshold
    ])

    try:
        # Ingest v1
        with open(v1_pdf, "rb") as f:
            r = client.post(
                "/documents/CT-200/ingest",
                files={"file": ("ct200_manual.pdf", f, "application/pdf")},
            )
        assert r.status_code == 200, r.text
        v1 = r.json()
        assert v1["version_number"] == 1
        document_id = v1["document_id"]

        # Browse v1 top-level sections
        r = client.get(f"/documents/{document_id}/sections?version=1")
        assert r.status_code == 200
        sections = r.json()
        assert len(sections) == 1
        assert sections[0]["heading"] == "Overview"

        r = client.get(f"/nodes/{sections[0]['id']}/children")
        children = r.json()
        assert children[0]["heading"] == "Alarm Limits"
        alarm_node_id_v1 = children[0]["id"]

        # Ingest v2 (threshold changed)
        with open(v2_pdf, "rb") as f:
            r = client.post(
                "/documents/CT-200/ingest",
                files={"file": ("ct200_manual_v2.pdf", f, "application/pdf")},
            )
        assert r.status_code == 200, r.text
        v2 = r.json()
        assert v2["version_number"] == 2

        # logical_id continuity: same node fetched again should share logical_id
        r = client.get(f"/nodes/{alarm_node_id_v1}")
        old_alarm_node = r.json()

        r = client.get(f"/documents/{document_id}/sections?version=2")
        r2 = client.get(f"/nodes/{r.json()[0]['id']}/children")
        new_alarm_node = r2.json()[0]
        assert new_alarm_node["logical_id"] == old_alarm_node["logical_id"]

        # Create a v1-pinned selection
        r = client.post("/selections", json={
            "document_id": document_id,
            "version_id": v1["id"],
            "name": "alarm-check",
            "node_ids": [alarm_node_id_v1],
        })
        assert r.status_code == 200, r.text
        selection = r.json()

        # Mock the LLM call so the test doesn't need a real API key.
        from app.schemas import TestCase
        monkeypatch.setattr(
            "app.routers.generations.generate_test_cases",
            lambda section_texts: (
                "ok",
                [TestCase(
                    title="Alarm triggers at threshold",
                    description="Verify systolic alarm fires at configured limit",
                    steps=["Set cuff pressure above threshold", "Observe alarm"],
                    expected_result="Alarm fires within 2s",
                    priority="high",
                )],
                None,
            ),
        )

        r = client.post("/generations", json={"selection_id": selection["id"]})
        assert r.status_code == 200, r.text
        generation = r.json()
        assert generation["status"] == "ok"
        assert len(generation["test_cases"]) == 1

        # Duplicate submission should return the SAME generation, not a new one.
        r = client.post("/generations", json={"selection_id": selection["id"]})
        assert r.json()["id"] == generation["id"]

        # Staleness: the v1 selection points at the OLD threshold text,
        # which differs from the current (v2) text -> should be stale.
        r = client.get(f"/generations/{generation['id']}/staleness")
        assert r.status_code == 200, r.text
        staleness = r.json()
        assert staleness["stale"] is True
        assert staleness["details"][0]["changed"] is True
        assert "200 mmHg" in staleness["details"][0]["text_diff"]

    finally:
        for p in (v1_pdf, v2_pdf):
            if os.path.exists(p):
                os.remove(p)
