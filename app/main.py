"""FastAPI application entry point.

Run with `make run`, or `python -m app.main`.
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI

from app.config import load_settings


def create_app() -> FastAPI:
    app = FastAPI(title="Gull's Rest — AI Game Master", version="0.1.0")

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    return app


app = create_app()


if __name__ == "__main__":
    settings = load_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port)
