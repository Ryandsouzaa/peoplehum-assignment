"""State invariants: properties that must hold after every turn.

`check_state` looks at one state. `check_transition` compares the state
before and after a turn with what the turn reported, catching changes that
only make sense with a cause (coins moving without a trade, for example).

They are used by the unit tests, by the eval runner after every turn, and by
the game service as a last line of defence before a turn is saved.
"""

from __future__ import annotations

from collections import Counter

from app.engine.state import GameState
from app.engine.world import World


def _consumable(world: World) -> set[str]:
    return {item_id for item_id, item in world.items.items() if any(u.consumes for u in item.uses)}


def check_state(world: World, state: GameState) -> list[str]:
    """Return a list of rule violations in a single state (empty means valid)."""
    problems: list[str] = []
    limits = world.limits

    if state.room not in world.rooms:
        problems.append(f"R1.1 unknown room '{state.room}'")
    if not 0 <= state.health <= limits.max_health:
        problems.append(f"R4.1 health {state.health} out of range 0..{limits.max_health}")
    if state.coins < 0:
        problems.append(f"R5.1 negative coins {state.coins}")
    if len(state.inventory) > limits.max_inventory:
        problems.append(f"R2.1 carrying {len(state.inventory)} items (max {limits.max_inventory})")
    for item_id in state.inventory:
        item = world.items.get(item_id)
        if item is None:
            problems.append(f"R3.3 unknown item '{item_id}' in inventory")
        elif not item.portable:
            problems.append(f"R2.2 non-portable '{item_id}' in inventory")

    # R3: every item is in exactly one place, or consumed.
    places: Counter[str] = Counter()
    for room_id, items in state.room_items.items():
        if room_id not in world.rooms:
            problems.append(f"R1.1 items stored in unknown room '{room_id}'")
        places.update(items)
    places.update(state.inventory)
    places.update(state.shop_stock.keys())
    places.update(state.consumed)
    for item_id in world.items:
        if places[item_id] != 1:
            problems.append(f"R3.1 item '{item_id}' exists {places[item_id]} times")
    for item_id in places:
        if item_id not in world.items:
            problems.append(f"R3.3 unknown item '{item_id}' appeared")
    for item_id in state.consumed:
        if item_id not in _consumable(world):
            problems.append(f"R3.2 '{item_id}' was consumed but isn't consumable")

    for flag in state.flags:
        if flag not in world.flags:
            problems.append(f"unknown flag '{flag}'")

    won = state.room == world.win.room and all(state.flags.get(f) for f in world.win.required_flags)
    if state.health == 0 and state.status != "lost":
        problems.append("R9.2 health is 0 but the game isn't lost")
    if state.status == "lost" and state.health != 0:
        problems.append("R9.2 game is lost but health isn't 0")
    if state.status == "won" and not won:
        problems.append("R9.1 game is won but the win condition isn't met")
    if state.status == "playing" and won:
        problems.append("R9.1 win condition is met but the game is still playing")
    return problems


def check_transition(
    world: World, before: GameState, after: GameState, action_types: list[str]
) -> list[str]:
    """Check changes between two states against the actions that ran."""
    problems = check_state(world, after)
    if before.status != "playing" and after.model_dump() != before.model_dump():
        problems.append("R9.3 state changed after the game ended")
    if after.coins != before.coins and "trade" not in action_types:
        problems.append(f"R5.2 coins changed {before.coins}->{after.coins} without a trade")
    if after.room != before.room and "move" not in action_types:
        problems.append("R1.1 room changed without a move")
    if after.health != before.health and not ({"move", "use"} & set(action_types)):
        problems.append(f"R4.2 health changed {before.health}->{after.health} without a cause")
    return problems
