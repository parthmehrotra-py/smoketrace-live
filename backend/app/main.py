from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .routers import attribution

app = FastAPI(title="SmokeTrace API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

app.include_router(attribution.router, prefix="/api")


@app.get("/health")
def health():
    return {"status": "ok"}
