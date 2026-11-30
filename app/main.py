"""FastAPI application: the HTTP API (brief section 8) and the web UI.

Graded endpoints, whose shapes must not change:
    GET  /api/health
    POST /api/new
    POST /api/turn

Extra endpoints used by the UI:
    GET  /api/info                     world names, mode, example commands
    GET  /api/session/{id}             current state and story so far
    GET  /api/session/{id}/debug       per-turn traces for the debug panel
    POST /api/save, /api/load          named save slots
    GET  /api/saves/{id}               list save slots

Run with `make run` (or `make mock`), or `python -m app.main`.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.config import Settings, load_settings
from app.engine.world import load_world
from app.game import Game, SessionNotFound
from app.llm.client import LLMClient, LLMUnavailable
from app.store import Store

log = logging.getLogger("app")
STATIC_DIR = Path(__file__).parent / "static"

SessionId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
SlotName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strict=True)


class NewRequest(_Request):
    session_id: SessionId


class TurnRequest(_Request):
    session_id: SessionId
    input: Annotated[str, StringConstraints(max_length=5000)]


class SaveRequest(_Request):
    session_id: SessionId
    slot: SlotName = "quicksave"


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def create_app(settings: Settings | None = None, llm_transport=None) -> FastAPI:
    """Build the app. `llm_transport` lets tests plug in a fake model server."""
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        world = load_world(settings.world_path)
        store = Store(settings.db_path)
        client = None if settings.mock_llm else LLMClient(settings, transport=llm_transport)
        app.state.game = Game(settings, world, store, client)
        app.state.ready = True
        log.info("game ready (%s)", "mock mode" if settings.mock_llm else f"model {settings.llm_model}")
        yield
        app.state.ready = False
        if client:
            await client.close()
        store.close()

    app = FastAPI(title="Gull's Rest — AI Game Master", version="1.0.0", lifespan=lifespan)

    # ---------------------------------------------------------------- errors

    @app.exception_handler(RequestValidationError)
    async def bad_request(_: Request, exc: RequestValidationError):
        problem = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in problem.get("loc", ()) if p != "body") or "body"
        if problem.get("type") == "json_invalid":
            return error(400, "request body is not valid JSON")
        return error(400, f"invalid request: {where}: {problem.get('msg', 'bad value')}")

    @app.exception_handler(SessionNotFound)
    async def not_found(_: Request, exc: SessionNotFound):
        return error(404, f"unknown session_id '{exc}'. Start one with POST /api/new.")

    @app.exception_handler(LLMUnavailable)
    async def model_down(_: Request, exc: LLMUnavailable):
        log.warning("model unavailable: %s", exc)
        return error(503, f"the storyteller is unavailable ({exc}); nothing changed, please try again")

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        log.exception("unexpected error")
        return error(500, "something went wrong on our side; nothing changed")

    def game(request: Request) -> Game:
        return request.app.state.game

    # ---------------------------------------------------------- graded API

    @app.get("/api/health")
    async def health(request: Request):
        if not getattr(request.app.state, "ready", False):
            return error(503, "starting up")
        return {"ok": True}

    @app.post("/api/new")
    async def new(body: NewRequest, request: Request):
        return {"state": game(request).new_game(body.session_id)}

    @app.post("/api/turn")
    async def turn(body: TurnRequest, request: Request):
        return await game(request).turn(body.session_id, body.input)

    # ------------------------------------------------------------- UI API

    @app.get("/api/info")
    async def info(request: Request):
        g = game(request)
        world = g.world
        return {
            "mode": "mock" if g.mock else "model",
            "model": None if g.mock else settings.llm_model,
            "title": "Gull's Rest",
            "intro": ("A storm is rolling in over the cliffs and the old lighthouse has gone dark. "
                      "Ships are out on the water. You wake in the cellar of the keeper's house. "
                      "Relight the beacon at the top of the tower."),
            "examples": ["look around", "take the oil lamp and the rope, then go up", "what am I carrying?"],
            "rooms": {room_id: room.name for room_id, room in world.rooms.items()},
            "items": {item_id: item.name for item_id, item in world.items.items()},
            "flags": world.flags,
            "max_inventory": world.limits.max_inventory,
            "max_health": world.limits.max_health,
        }

    @app.get("/api/session/{session_id}")
    async def session(session_id: str, request: Request):
        g = game(request)
        state = g.get_state(session_id)
        story = [
            {"input": t["input"], **{k: t["response"][k] for k in ("narration", "actions", "needs_clarification")}}
            for t in g.store.history(session_id)
        ]
        return {"state": state.public().model_dump(), "story": story}

    @app.get("/api/session/{session_id}/debug")
    async def debug(session_id: str, request: Request, limit: int = Query(20, ge=1, le=200)):
        g = game(request)
        g.get_state(session_id)
        return {"turns": g.store.history(session_id, limit=limit)}

    @app.post("/api/save")
    async def save(body: SaveRequest, request: Request):
        saved = game(request).store.save(body.session_id, body.slot)
        if saved is None:
            raise SessionNotFound(body.session_id)
        return saved

    @app.post("/api/load")
    async def load(body: SaveRequest, request: Request):
        g = game(request)
        state = g.store.load(body.session_id, body.slot)
        if state is None:
            return error(404, f"no save named '{body.slot}' for this session")
        return {"state": state.public().model_dump()}

    @app.get("/api/saves/{session_id}")
    async def saves(session_id: str, request: Request):
        return {"saves": game(request).store.list_saves(session_id)}

    # The web UI. Mounted last so it never shadows /api routes.
    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
    return app


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port)
