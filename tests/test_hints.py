"""The hint finder (FR-17)."""

from __future__ import annotations

from app.hints import HintFinder
from tests.test_rules import WALKTHROUGH


def test_hint_points_somewhere_sensible_at_the_start(world, engine):
    assert "Old Kitchen" in HintFinder(world).hint(engine.new_game())


def test_hints_exist_along_the_whole_walkthrough(world, engine):
    finder = HintFinder(world)
    state = engine.new_game()
    for action in WALKTHROUGH:
        assert finder.first_step(state) is not None
        state = engine.apply(state, action).state
    assert "over" in finder.hint(state)


def test_hint_when_the_game_can_no_longer_be_won(world, engine):
    state = engine.new_game()
    state.room = "greenhouse"
    state.health = 1  # every route onwards passes through damage
    state.room_items["greenhouse"].remove("healing_herb")
    state.consumed.append("healing_herb")
    state.room_items["kitchen"].remove("bread")
    state.consumed.append("bread")
    assert "no way to win" in HintFinder(world).hint(state)
