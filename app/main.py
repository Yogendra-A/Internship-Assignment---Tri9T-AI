from fastapi import FastAPI

from app.database import Base, engine
from app import models  # noqa: F401
from app.routers import documents, selections, generations

Base.metadata.create_all(bind=engine)

OPENAPI_TAGS = [
    {
        "name": "documents",
        "description": "Upload manuals, browse sections, search text, and compare versions.",
    },
    {
        "name": "selections",
        "description": "Pin exact sections from a specific document version.",
    },
    {
        "name": "generations",
        "description": "Generate QA test cases and check whether they are stale.",
    },
]

app = FastAPI(
    title="Tri9T AI Internship Assignment",
    description=(
        "CT-200 manual workflow:\n\n"
        "1. Upload v1 using document name `CT-200`.\n"
        "2. Browse sections and create a selection.\n"
        "3. Upload v2 using the same document name.\n"
        "4. Generate QA cases and check staleness."
    ),
    openapi_tags=OPENAPI_TAGS,
)

app.include_router(documents.router)
app.include_router(selections.router)
app.include_router(generations.router)


@app.on_event("startup")
async def show_urls():
    print("API running at: http://127.0.0.1:8000")
    print("Swagger docs: http://127.0.0.1:8000/docs")


@app.get("/health")
def health():
    return {"status": "ok"}
