"""Small helpers for writing engine tests tersely."""

from __future__ import annotations

from app.engine.actions import Action
from app.engine.rules import RuleEngine
from app.engine.state import GameState


def act(action_type: str, **args: str) -> Action:
    """Build an action tersely: act("take", item="rope")."""
    return Action(type=action_type, args=args)


def play(engine: RuleEngine, state: GameState, *actions: Action) -> GameState:
    """Apply actions one by one, failing the test if any is rejected."""
    for action in actions:
        outcome = engine.apply(state, action)
        assert outcome.result.valid, f"{action.describe()} rejected: {outcome.result.reason}"
        state = outcome.state
    return state
