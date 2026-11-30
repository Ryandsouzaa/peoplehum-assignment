"""Compact, fixed-size descriptions of the current scene for the model.

Both model calls get a summary of the *current* state plus the previous turn,
never the whole history, so prompt size stays flat however long the game
runs (FR-14, NFR-3).
"""

from __future__ import annotations

from app.engine.state import GameState
from app.engine.world import World


def _item_list(world: World, item_ids: list[str]) -> str:
    if not item_ids:
        return "none"
    return ", ".join(f"{i} ({world.items[i].name})" for i in item_ids)


def scene_summary(world: World, state: GameState) -> str:
    room = world.room(state.room)
    exits = []
    for direction, dest in room.exits.items():
        lock = room.locked.get(direction)
        locked = " [locked]" if lock and not state.flags.get(lock.flag) else ""
        exits.append(f"{direction} -> {dest} ({world.room(dest).name}){locked}")

    lines = [
        f"Location: {room.id} ({room.name})",
        f"Exits: {'; '.join(exits) or 'none'}",
        f"Items here: {_item_list(world, state.items_here())}",
        f"Carrying ({len(state.inventory)}/{world.limits.max_inventory}): {_item_list(world, state.inventory)}",
        f"Health: {state.health}/{world.limits.max_health}. Coins: {state.coins}.",
    ]
    npc = world.shopkeeper
    if state.room == npc.room:
        stock = ", ".join(f"{i} ({world.items[i].name}) {p} coins" for i, p in state.shop_stock.items())
        lines.append(f"People here: {npc.id} ({npc.name}, the shopkeeper). For sale: {stock or 'nothing'}.")
    else:
        lines.append("People here: none")
    return "\n".join(lines)


def previous_turn_summary(last_turn: dict | None) -> str:
    """One line about the previous turn, for resolving 'it', 'again', 'the other one'."""
    if not last_turn:
        return "Previous turn: none (this is the first command)."
    actions = last_turn.get("response", {}).get("actions", [])
    done = ", ".join(
        f"{a['type']}({', '.join(f'{k}={v}' for k, v in a['args'].items())})"
        f"{'' if a['valid'] else ' FAILED:' + str(a['reason'])}"
        for a in actions
    ) or "no actions"
    return f'Previous turn: player typed "{last_turn.get("input", "")}" -> {done}.'
