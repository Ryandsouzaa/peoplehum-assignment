"""Unit tests for the rule engine. No model is involved (NFR-1).

Each test names the RULES.md rule it covers.
"""

from __future__ import annotations

import pytest

from app.engine.invariants import check_state
from tests.helpers import act, play


def at(engine, state, room, **changes):
    """Teleport for test setup only: put the player in `room` with changes."""
    state = state.copy_deep()
    state.room = room
    for key, value in changes.items():
        setattr(state, key, value)
    return state


# ----------------------------------------------------------------- R1 movement

def test_move_through_existing_exit(engine, state):
    outcome = engine.apply(state, act("move", direction="up"))
    assert outcome.result.valid
    assert outcome.state.room == "kitchen"


def test_move_accepts_direction_aliases(engine, state):
    outcome = engine.apply(state, act("move", direction="upstairs"))
    assert outcome.result.valid
    assert outcome.result.action.args == {"direction": "up"}


def test_move_through_missing_exit_is_rejected(engine, state):  # R1.1
    outcome = engine.apply(state, act("move", direction="north"))
    assert not outcome.result.valid
    assert outcome.result.reason == "no_exit"
    assert outcome.state.room == "cellar"


def test_move_by_adjacent_room_name(engine, state):  # R1.1
    outcome = engine.apply(state, act("move", room="kitchen"))
    assert outcome.result.valid
    assert outcome.state.room == "kitchen"
    assert outcome.result.action.args == {"direction": "up"}


def test_move_to_non_adjacent_room_is_rejected(engine, state):  # R1.1
    outcome = engine.apply(state, act("move", room="lantern_room"))
    assert outcome.result.reason == "no_exit"


def test_move_to_current_room(engine, state):
    assert engine.apply(state, act("move", room="cellar")).result.reason == "already_here"


def test_move_without_direction_is_rejected(engine, state):
    assert engine.apply(state, act("move")).result.reason == "missing_argument"


def test_locked_exit_without_key(engine, state):  # R1.2
    state = at(engine, state, "hall")
    outcome = engine.apply(state, act("move", direction="up"))
    assert outcome.result.reason == "locked"
    assert outcome.state.room == "hall"
    assert "tower_door_unlocked" not in outcome.state.flags


def test_locked_exit_with_key_unlocks_permanently(engine, state):  # R1.2
    state = at(engine, state, "hall")
    state.inventory.append("iron_key")
    state.shop_stock.pop("iron_key")
    outcome = engine.apply(state, act("move", direction="up"))
    assert outcome.result.valid
    assert outcome.state.room == "tower_stairs"
    assert outcome.state.flags["tower_door_unlocked"] is True
    assert "iron_key" in outcome.state.inventory  # the key is kept

    # Drop the key upstairs: the door stays unlocked.
    state = play(engine, outcome.state, act("drop", item="iron_key"),
                 act("move", direction="down"))
    assert engine.apply(state, act("move", direction="up")).result.valid


def test_use_key_explicitly_unlocks(engine, state):  # R1.2
    state = at(engine, state, "hall")
    state.inventory.append("iron_key")
    state.shop_stock.pop("iron_key")
    outcome = engine.apply(state, act("use", item="iron_key", target="door"))
    assert outcome.result.valid
    assert outcome.state.flags["tower_door_unlocked"] is True
    again = engine.apply(outcome.state, act("use", item="iron_key"))
    assert again.result.reason == "already_unlocked"


def test_wrong_key_does_not_unlock(engine, state):  # R1.2
    state = at(engine, state, "hall", inventory=["copper_key"])
    state.room_items["well_shaft"].remove("copper_key")
    assert engine.apply(state, act("use", item="copper_key")).result.reason == "no_effect"
    assert engine.apply(state, act("move", direction="up")).result.reason == "locked"


def test_greenhouse_costs_health_every_entry(engine, state):  # R1.3
    state = at(engine, state, "hall")
    state = play(engine, state, act("move", direction="west"))
    assert state.health == 9
    state = play(engine, state, act("move", direction="east"), act("move", direction="west"))
    assert state.health == 8


def test_well_hurts_without_rope(engine, state):  # R1.3
    state = at(engine, state, "greenhouse")
    state = play(engine, state, act("move", direction="down"))
    assert state.health == 7


def test_well_is_safe_with_rope(engine, state):  # R1.3
    state = at(engine, state, "greenhouse", inventory=["rope"])
    state.room_items["cellar"].remove("rope")
    state = play(engine, state, act("move", direction="down"))
    assert state.health == 10


# ---------------------------------------------------------------- R2 inventory

def test_take_and_drop(engine, state):  # R2.2, R2.3
    state = play(engine, state, act("take", item="rope"))
    assert state.inventory == ["rope"]
    assert "rope" not in state.room_items["cellar"]
    state = play(engine, state, act("move", direction="up"), act("drop", item="rope"))
    assert "rope" in state.room_items["kitchen"]
    assert state.inventory == []


def test_take_item_not_here(engine, state):  # R2.2
    assert engine.apply(state, act("take", item="bread")).result.reason == "not_here"


def test_take_unknown_item(engine, state):
    assert engine.apply(state, act("take", item="dragon")).result.reason == "unknown_item"


def test_take_twice(engine, state):
    state = play(engine, state, act("take", item="rope"))
    assert engine.apply(state, act("take", item="rope")).result.reason == "already_carrying"


def test_take_non_portable(engine, state):  # R2.2
    state = at(engine, state, "hall")
    outcome = engine.apply(state, act("take", item="suit_of_armor"))
    assert outcome.result.reason == "not_portable"
    assert "suit_of_armor" in outcome.state.room_items["hall"]


def test_take_shop_stock_requires_buying(engine, state):  # R6.2
    state = at(engine, state, "shop")
    assert engine.apply(state, act("take", item="iron_key")).result.reason == "must_buy"


def test_inventory_limit(engine, state):  # R2.1
    state = at(engine, state, "kitchen")
    state = play(engine, state, act("take", item="bread"), act("take", item="brass_lamp"),
                 act("take", item="pewter_mug"), act("move", direction="down"),
                 act("take", item="rope"), act("take", item="oil_lamp"))
    assert len(state.inventory) == 5
    state = play(engine, state, act("drop", item="bread"))
    state = play(engine, state, act("take", item="bread"))
    state = play(engine, state, act("drop", item="rope"))
    state = play(engine, state, act("take", item="rope"))
    # A sixth item is refused.
    state = play(engine, state, act("move", direction="up"))
    state.room_items["kitchen"].append("healing_herb")  # test setup: put one more item here
    state.room_items["greenhouse"].remove("healing_herb")
    outcome = engine.apply(state, act("take", item="healing_herb"))
    assert outcome.result.reason == "inventory_full"
    assert len(outcome.state.inventory) == 5


def test_drop_not_carrying(engine, state):  # R2.3
    assert engine.apply(state, act("drop", item="rope")).result.reason == "not_carrying"


# ---------------------------------------------------------------- R4 health

def test_healing_is_capped(engine, state):  # R4.1
    state = at(engine, state, "kitchen")
    state = play(engine, state, act("take", item="bread"), act("use", item="bread"))
    assert state.health == 10
    assert "bread" in state.consumed


def test_healing_restores_health(engine, state):  # R4.2
    state = at(engine, state, "kitchen", health=4)
    state = play(engine, state, act("take", item="bread"), act("use", item="bread"))
    assert state.health == 7


def test_health_never_below_zero_and_game_is_lost(engine, state):  # R4.1, R4.3, R9.2
    state = at(engine, state, "greenhouse", health=2)
    outcome = engine.apply(state, act("move", direction="down"))
    assert outcome.result.valid
    assert outcome.state.health == 0
    assert outcome.state.status == "lost"


def test_nothing_happens_after_loss(engine, state):  # R9.3
    state = at(engine, state, "greenhouse", health=1)
    state = play(engine, state, act("move", direction="down"))
    outcome = engine.apply(state, act("move", direction="up"))
    assert outcome.result.reason == "game_over"
    assert outcome.state == state


# ----------------------------------------------------------------- R6 trading

def test_buy_item(engine, state):  # R6.2
    state = at(engine, state, "shop")
    state = play(engine, state, act("trade", npc="marlo", item="matches", mode="buy"))
    assert state.coins == 3
    assert "matches" in state.inventory
    assert "matches" not in state.shop_stock


def test_buy_needs_enough_coins(engine, state):  # R5.1, R6.2
    state = at(engine, state, "shop", coins=3)
    outcome = engine.apply(state, act("trade", npc="marlo", item="iron_key", mode="buy"))
    assert outcome.result.reason == "cannot_afford"
    assert outcome.state.coins == 3


def test_buy_exact_coins_leaves_zero(engine, state):  # R5.1
    state = at(engine, state, "shop", coins=4)
    state = play(engine, state, act("trade", npc="marlo", item="iron_key", mode="buy"))
    assert state.coins == 0


def test_buy_item_not_in_stock(engine, state):  # R6.2
    state = at(engine, state, "shop")
    outcome = engine.apply(state, act("trade", npc="marlo", item="beacon", mode="buy"))
    assert outcome.result.reason == "not_in_stock"


def test_buy_with_full_inventory(engine, state):  # R2.1
    state = at(engine, state, "shop", inventory=["rope", "oil_lamp", "bread", "brass_lamp", "pewter_mug"])
    state.room_items["cellar"] = []
    state.room_items["kitchen"] = []
    outcome = engine.apply(state, act("trade", npc="marlo", item="matches", mode="buy"))
    assert outcome.result.reason == "inventory_full"
    assert outcome.state.coins == 5


def test_trade_only_in_shop(engine, state):  # R6.1
    outcome = engine.apply(state, act("trade", npc="marlo", item="matches", mode="buy"))
    assert outcome.result.reason == "npc_not_here"


def test_sell_at_half_price_rounded_down(engine, state):  # R6.3
    state = at(engine, state, "shop", inventory=["brass_lamp", "pewter_mug"])
    state.room_items["kitchen"] = ["bread"]
    state = play(engine, state, act("trade", npc="marlo", item="brass_lamp", mode="sell"))
    assert state.coins == 7  # value 4 -> 2
    assert state.shop_stock["brass_lamp"] == 4  # resold at full value
    state = play(engine, state, act("trade", npc="marlo", item="pewter_mug", mode="sell"))
    assert state.coins == 8  # value 2 -> 1


def test_sell_item_not_carried(engine, state):  # R6.3
    state = at(engine, state, "shop")
    outcome = engine.apply(state, act("trade", npc="marlo", item="brass_lamp", mode="sell"))
    assert outcome.result.reason == "not_carrying"


def test_shopkeeper_refuses_quest_items(engine, state):  # R6.4
    state = at(engine, state, "shop", inventory=["oil_lamp"])
    state.room_items["cellar"].remove("oil_lamp")
    outcome = engine.apply(state, act("trade", npc="marlo", item="oil_lamp", mode="sell"))
    assert outcome.result.reason == "not_sellable"
    assert outcome.state.coins == 5


def test_invalid_trade_mode(engine, state):
    state = at(engine, state, "shop")
    outcome = engine.apply(state, act("trade", npc="marlo", item="matches", mode="steal"))
    assert outcome.result.reason == "invalid_mode"


def test_talk_requires_npc_present(engine, state):
    assert engine.apply(state, act("talk", npc="marlo", message="hi")).result.reason == "npc_not_here"
    shop = at(engine, state, "shop")
    assert engine.apply(shop, act("talk", npc="marlo", message="hi")).result.valid
    assert engine.apply(shop, act("talk", npc="ghost")).result.reason == "unknown_npc"


# ----------------------------------------------------------- R7 using items

def test_use_item_not_carried(engine, state):  # R7.1
    assert engine.apply(state, act("use", item="rope")).result.reason == "not_carrying"


def test_use_with_no_effect_changes_nothing(engine, state):  # R7.2
    state = play(engine, state, act("take", item="rope"))
    outcome = engine.apply(state, act("use", item="rope"))
    assert outcome.result.reason == "no_effect"
    assert outcome.state == state


def test_use_fixed_item_in_room(engine, state):  # R7.1
    state = at(engine, state, "tower_stairs")
    assert engine.apply(state, act("use", item="tower_bell")).result.valid


def test_matches_need_fuel_first(engine, state):  # R7.3
    state = at(engine, state, "lantern_room", inventory=["matches"])
    state.shop_stock.pop("matches")
    outcome = engine.apply(state, act("use", item="matches", target="beacon"))
    assert outcome.result.reason == "beacon_not_fueled"
    assert "matches" in outcome.state.inventory


def test_oil_only_works_on_the_beacon(engine, state):  # R7.2
    state = play(engine, state, act("take", item="oil_lamp"))
    outcome = engine.apply(state, act("use", item="oil_lamp", target="beacon"))
    assert outcome.result.reason == "target_not_here"


# --------------------------------------------------------------- R8 turns

def test_run_stops_at_first_failure(engine, state):  # R8.1, R8.2
    turn = engine.run(state, [act("take", item="rope"), act("move", direction="north"),
                              act("move", direction="up")])
    assert [r.valid for r in turn.results] == [True, False]
    assert turn.state.inventory == ["rope"]
    assert turn.state.room == "cellar"


def test_failed_action_returns_original_state(engine, state):  # R8.2
    outcome = engine.apply(state, act("take", item="bread"))
    assert outcome.state is state


def test_engine_does_not_mutate_input_state(engine, state):
    before = state.model_dump()
    engine.apply(state, act("take", item="rope"))
    assert state.model_dump() == before


# ----------------------------------------------------------------- R9 ending

WALKTHROUGH = [
    act("take", item="oil_lamp"), act("take", item="rope"), act("move", direction="up"),
    act("take", item="brass_lamp"), act("move", direction="north"), act("move", direction="east"),
    act("trade", npc="marlo", item="brass_lamp", mode="sell"),
    act("trade", npc="marlo", item="iron_key", mode="buy"),
    act("trade", npc="marlo", item="matches", mode="buy"),
    act("move", direction="west"), act("move", direction="west"), act("move", direction="down"),
    act("take", item="copper_key"), act("move", direction="up"), act("move", direction="east"),
    act("move", direction="up"), act("move", direction="up"),
    act("use", item="oil_lamp", target="beacon"),
    act("use", item="matches", target="beacon"),
]


def test_walkthrough_wins(engine, state, world):  # R9.1
    for action in WALKTHROUGH:
        outcome = engine.apply(state, action)
        assert outcome.result.valid, (action.describe(), outcome.result.reason)
        assert check_state(world, outcome.state) == []
        state = outcome.state
    assert state.status == "won"
    assert state.flags == {"tower_door_unlocked": True, "lantern_door_unlocked": True,
                           "beacon_fueled": True, "beacon_lit": True}
    assert state.coins == 1
    assert state.health == 8


def test_actions_after_win_are_rejected(engine, state):  # R9.3
    turn = engine.run(state, WALKTHROUGH)
    assert turn.state.status == "won"
    assert engine.apply(turn.state, act("look")).result.reason == "game_over"


def test_run_stops_when_game_ends(engine, state):  # R9.1
    turn = engine.run(state, WALKTHROUGH + [act("move", direction="down")])
    assert len(turn.results) == len(WALKTHROUGH)


# ------------------------------------------------------------- look / inventory

@pytest.mark.parametrize("target", [None, "around", "room"])
def test_look_around(engine, state, target):
    args = {"target": target} if target else {}
    outcome = engine.apply(state, act("look", **args))
    assert outcome.result.valid
    assert "Damp Cellar" in outcome.result.message
    assert "oil lamp" in outcome.result.message


def test_look_at_item_and_missing_item(engine, state):
    assert engine.apply(state, act("look", target="rope")).result.valid
    assert engine.apply(state, act("look", target="bread")).result.reason == "not_here"


def test_look_at_shop_stock_shows_price(engine, state):
    state = at(engine, state, "shop")
    outcome = engine.apply(state, act("look", target="iron_key"))
    assert "4 coins" in outcome.result.message


def test_inventory_action(engine, state):
    state = play(engine, state, act("take", item="rope"))
    outcome = engine.apply(state, act("inventory"))
    assert outcome.result.valid
    assert "rope" in outcome.result.message
    assert "1/5" in outcome.result.message
