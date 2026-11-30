"""Shared test fixtures. Tests never need a model: MOCK_LLM is forced on."""

from __future__ import annotations

import os

os.environ["MOCK_LLM"] = "1"

import pytest  # noqa: E402

from app.config import PROJECT_ROOT  # noqa: E402
from app.engine.rules import RuleEngine  # noqa: E402
from app.engine.state import GameState  # noqa: E402
from app.engine.world import World, load_world  # noqa: E402


@pytest.fixture(scope="session")
def world() -> World:
    return load_world(PROJECT_ROOT / "world.yaml")


@pytest.fixture()
def engine(world: World) -> RuleEngine:
    return RuleEngine(world)


@pytest.fixture()
def state(engine: RuleEngine) -> GameState:
    return engine.new_game()
