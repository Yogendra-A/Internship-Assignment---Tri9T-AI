from fastapi import FastAPI

from app.database import Base, engine
from app import models  # noqa: F401  (registers models with Base)
from app.routers import documents, selections, generations

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Tri9T AI Internship Assignment",
    description="CT-200 manual -> browsable, versioned tree + QA test-case generation",
)

app.include_router(documents.router)
app.include_router(selections.router)
app.include_router(generations.router)


@app.get("/health")
def health():
    return {"status": "ok"}
