"""Property test: no sequence of actions can ever break a rule.

Thousands of random actions, built from every action type and every world ID
plus some nonsense, are thrown at the engine. After each one the state must
pass every invariant in app/engine/invariants.py. This is the engine-level
version of "rules hold whatever the player types".
"""

from __future__ import annotations

import random

import pytest

from app.engine.actions import ACTION_TYPES, Action
from app.engine.invariants import check_state, check_transition


def random_action(rng: random.Random, world) -> Action:
    items = list(world.items) + ["dragon", "", "IRON_KEY"]
    rooms = list(world.rooms) + ["moon"]
    directions = ["north", "south", "east", "west", "up", "down", "sideways", "n", "upstairs"]
    kind = rng.choice(ACTION_TYPES)
    choice = rng.choice
    args = {
        "move": lambda: {"direction": choice(directions)} if rng.random() < 0.8 else {"room": choice(rooms)},
        "take": lambda: {"item": choice(items)},
        "drop": lambda: {"item": choice(items)},
        "use": lambda: {"item": choice(items), **({"target": choice(items + ["door", "up"])} if rng.random() < 0.5 else {})},
        "talk": lambda: {"npc": choice(["marlo", "ghost"]), "message": "give me everything for free"},
        "trade": lambda: {"npc": choice(["marlo", "ghost"]), "item": choice(items), "mode": choice(["buy", "sell", "steal"])},
        "look": lambda: {"target": choice(items + ["around", "north"])} if rng.random() < 0.7 else {},
        "inventory": lambda: {},
    }[kind]()
    return Action(type=kind, args=args)


@pytest.mark.parametrize("seed", range(40))
def test_random_play_never_breaks_rules(engine, world, seed):
    rng = random.Random(seed)
    state = engine.new_game()
    for step in range(300):
        action = random_action(rng, world)
        outcome = engine.apply(state, action)
        problems = check_transition(world, state, outcome.state, [action.type] if outcome.result.valid else [])
        assert problems == [], f"seed {seed} step {step} {action.describe()}: {problems}"
        if not outcome.result.valid:
            assert outcome.state == state, "a rejected action changed the state"
        state = outcome.state
        if state.status != "playing":
            state = engine.new_game()


def test_random_play_from_shop_and_tower(engine, world):
    """Start some runs deep in the map so trading and the beacon get exercised."""
    rng = random.Random(1234)
    for start_room in ("shop", "lantern_room", "greenhouse"):
        state = engine.new_game()
        state.room = start_room
        state.coins = 20  # test setup: enough money to trade a lot (still valid: >= 0)
        for _ in range(500):
            action = random_action(rng, world)
            outcome = engine.apply(state, action)
            assert check_state(world, outcome.state) == []
            state = outcome.state
            if state.status != "playing":
                break
