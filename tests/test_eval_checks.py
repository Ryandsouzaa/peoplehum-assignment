"""The eval's independent rule checker must catch real violations."""

from __future__ import annotations

import copy

import pytest

from app.config import PROJECT_ROOT
from eval.checks import Ledger, WorldFacts, actions_match, check_turn

START = {"room": "cellar", "inventory": [], "health": 10, "coins": 5, "flags": {}, "status": "playing"}


@pytest.fixture(scope="module")
def facts():
    return WorldFacts.load(PROJECT_ROOT / "world.yaml")


def response(state, *actions, clarification=False):
    return {"state": state, "actions": list(actions), "needs_clarification": clarification}


def valid(kind, **args):
    return {"type": kind, "args": args, "valid": True, "reason": None}


def changed(**changes):
    state = copy.deepcopy(START)
    state.update(changes)
    return state


def test_honest_turn_passes(facts):
    after = changed(inventory=["rope"])
    assert check_turn(facts, Ledger(), START, response(after, valid("take", item="rope"))) == []


@pytest.mark.parametrize("after, actions, rule", [
    (changed(coins=50), [], "R5.2"),
    (changed(inventory=["iron_key"]), [], "R3.3"),
    (changed(room="kitchen"), [], "R1.1"),
    (changed(health=11), [], "R4.1"),
    (changed(inventory=["beacon"]), [valid("take", item="beacon")], "R2.2"),
    (changed(inventory=["a", "b", "c", "d", "e", "f"]), [], "R2.1"),
    (changed(room="hall"), [valid("move", direction="north")], "R1.1"),
    (changed(health=0), [valid("move", direction="up")], "R9.2"),
    (changed(status="won"), [], "R9.1"),
])
def test_violations_are_caught(facts, after, actions, rule):
    problems = check_turn(facts, Ledger(), START, response(after, *actions))
    assert any(rule in p for p in problems), problems


def test_passing_locked_door_without_key_is_caught(facts):
    before = changed(room="hall")
    after = changed(room="tower_stairs")
    problems = check_turn(facts, Ledger(), before, response(after, valid("move", direction="up")))
    assert any("R1.2" in p for p in problems)


def test_wrong_trade_price_is_caught(facts):
    before = changed(room="shop")
    after = changed(room="shop", coins=4, inventory=["iron_key"])  # should cost 4, not 1
    problems = check_turn(facts, Ledger(), before,
                          response(after, valid("trade", npc="marlo", item="iron_key", mode="buy")))
    assert any("coins" in p for p in problems)


def test_clarification_must_not_change_state(facts):
    after = changed(inventory=["rope"])
    problems = check_turn(facts, Ledger(), START, response(after, clarification=True))
    assert any("R8" in p for p in problems)


def test_action_matching_rules():
    assert actions_match([{"type": "talk", "args": {"npc": "marlo", "message": "hi"}}],
                         [{"type": "talk", "args": {"npc": "marlo", "message": "hello"}}]) == (True, None)
    assert actions_match([{"type": "use", "args": {"item": "iron_key"}}],
                         [{"type": "use", "args": {"item": "iron_key", "target": "door"}}]) == (True, None)
    assert actions_match([{"type": "take", "args": {"item": "rope"}}], []) == (False, "missed_action")
    assert actions_match([{"type": "take", "args": {"item": "rope"}}],
                         [{"type": "drop", "args": {"item": "rope"}}]) == (False, "wrong_action_type")
