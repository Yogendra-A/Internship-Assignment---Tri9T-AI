from fastapi import FastAPI

from app.database import Base, engine
from app import models  # noqa: F401
from app.routers import documents, selections, generations

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Tri9T AI Internship Assignment",
    description="CT-200 manual -> browsable, versioned tree + QA test-case generation",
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
