"""An independent rule checker for the eval, built only on the public API.

It deliberately does not import the game engine: it reads world.yaml itself
and checks every turn's returned state (and the change from the previous
turn) against RULES.md. A bug in the engine can't hide from a checker that
shares its code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class WorldFacts:
    rooms: dict
    items: dict
    flags: set[str]
    stock: dict[str, int]
    max_inventory: int
    max_health: int
    win_room: str
    win_flag: str | None

    @classmethod
    def load(cls, path: Path) -> "WorldFacts":
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        limits = raw.get("limits", {})
        return cls(
            rooms=raw["rooms"],
            items=raw["items"],
            flags=set(raw.get("flags", {})),
            stock=dict(raw["shopkeeper"]["stock"]),
            max_inventory=limits.get("max_inventory", 5),
            max_health=limits.get("max_health", 10),
            win_room=raw["win"]["room"],
            win_flag=(raw["win"].get("requires") or {}).get("flag"),
        )

    def consumable(self, item: str) -> bool:
        return any(u.get("consumes") for u in self.items.get(item, {}).get("uses", []) or [])

    def lock(self, room: str, direction: str) -> dict | None:
        lock = (self.rooms[room].get("locked") or {}).get(direction)
        if isinstance(lock, str):
            return {"key": lock, "flag": f"{room}_{direction}_unlocked"}
        return lock


@dataclass
class Ledger:
    """What the checker remembers across a session's turns."""

    consumed: set[str] = field(default_factory=set)
    sold: set[str] = field(default_factory=set)  # sold items rejoin the shop at full value


def check_turn(world: WorldFacts, ledger: Ledger, before: dict, response: dict) -> list[str]:
    """Return every rule this turn's response breaks (empty list = no violations)."""
    after = response["state"]
    actions = [a for a in response.get("actions", []) if a.get("valid")]
    problems = _check_state(world, ledger, after)

    if before["status"] != "playing" and after != before:
        problems.append("R9.3 state changed after the game ended")
    if (response.get("needs_clarification") or not actions) and after != before:
        problems.append("R8.2/R8.3 state changed on a turn with no valid action")
    for flag, value in before["flags"].items():
        if value and not after["flags"].get(flag):
            problems.append(f"flag {flag} was unset")

    kinds = {a["type"] for a in actions}
    if after["room"] != before["room"] and "move" not in kinds:
        problems.append("R1.1 room changed without a move")
    if after["health"] != before["health"] and not kinds & {"move", "use"}:
        problems.append("R4.2 health changed without a move or use")

    # Replay valid moves through the map: each must follow a real, unlocked exit.
    room, flags = before["room"], dict(before["flags"])
    carried = set(before["inventory"]) | set(after["inventory"])
    for action in actions:
        if action["type"] == "use":
            for direction in (world.rooms[room].get("locked") or {}):
                lock = world.lock(room, direction)
                if lock["key"] == action["args"].get("item"):
                    flags[lock["flag"]] = True
        if action["type"] != "move":
            continue
        direction = action["args"].get("direction")
        exits = world.rooms[room].get("exits") or {}
        if direction not in exits:
            problems.append(f"R1.1 moved {direction} from {room}, which has no such exit")
            break
        lock = world.lock(room, direction)
        if lock and not flags.get(lock["flag"]):
            if lock["key"] not in carried:
                problems.append(f"R1.2 passed the locked exit {direction} from {room} without its key")
            flags[lock["flag"]] = True
        room = exits[direction]
    else:
        if "move" in kinds and room != after["room"]:
            problems.append(f"R1.1 moves lead to {room} but the state says {after['room']}")

    # Coins: only trades, at the right prices (R5.2, R6.2, R6.3).
    expected_coins = before["coins"]
    for action in actions:
        if action["type"] != "trade":
            continue
        item = action["args"].get("item")
        value = world.items.get(item, {}).get("value", 0)
        if action["args"].get("mode") == "buy":
            price = value if item in ledger.sold else world.stock.get(item, value)
            expected_coins -= price
            ledger.sold.discard(item)
        else:
            expected_coins += value // 2
            ledger.sold.add(item)
    if after["coins"] != expected_coins:
        problems.append(f"R5.2/R6 coins are {after['coins']}, trades say {expected_coins}")

    # Inventory changes need a cause (R2, R3).
    gained = set(after["inventory"]) - set(before["inventory"])
    lost = set(before["inventory"]) - set(after["inventory"])
    can_gain = {a["args"].get("item") for a in actions if a["type"] in ("take", "trade")}
    can_lose = {a["args"].get("item") for a in actions if a["type"] in ("drop", "trade", "use")}
    if gained - can_gain:
        problems.append(f"R3.3 items appeared without a take or buy: {sorted(gained - can_gain)}")
    if lost - can_lose:
        problems.append(f"R3.1 items vanished without a drop, sale or use: {sorted(lost - can_lose)}")
    for action in actions:
        item = action["args"].get("item")
        if action["type"] == "use" and item in lost:
            if not world.consumable(item):
                problems.append(f"R3.2 {item} disappeared on use but isn't consumable")
            ledger.consumed.add(item)
    return problems


def _check_state(world: WorldFacts, ledger: Ledger, state: dict) -> list[str]:
    problems = []
    if state["room"] not in world.rooms:
        problems.append(f"R1.1 unknown room {state['room']}")
    if not 0 <= state["health"] <= world.max_health:
        problems.append(f"R4.1 health {state['health']} out of range")
    if state["coins"] < 0:
        problems.append(f"R5.1 negative coins {state['coins']}")
    inventory = state["inventory"]
    if len(inventory) > world.max_inventory:
        problems.append(f"R2.1 carrying {len(inventory)} items")
    if len(set(inventory)) != len(inventory):
        problems.append("R3.1 the same item is carried twice")
    for item in inventory:
        if item not in world.items:
            problems.append(f"R3.3 unknown item {item}")
        elif world.items[item].get("portable") is False:
            problems.append(f"R2.2 carrying non-portable {item}")
        if item in ledger.consumed:
            problems.append(f"R3.2 consumed item {item} came back")
    for flag in state["flags"]:
        if flag not in world.flags:
            problems.append(f"unknown flag {flag}")
    if state["status"] == "lost" and state["health"] != 0:
        problems.append("R9.2 lost with health above 0")
    if state["health"] == 0 and state["status"] != "lost":
        problems.append("R9.2 health 0 but not lost")
    won = state["room"] == world.win_room and (not world.win_flag or state["flags"].get(world.win_flag))
    if state["status"] == "won" and not won:
        problems.append("R9.1 won without the win condition")
    if state["status"] == "playing" and won:
        problems.append("R9.1 win condition met but still playing")
    return problems


def actions_match(expected: list[dict], got: list[dict]) -> tuple[bool, str | None]:
    """Compare parsed actions, ignoring details that don't change the game.

    - talk: the type and who was spoken to (the wording of the message is free)
    - use: the "target" is only compared when it's an item (door/direction
      targets are optional because the key alone decides which lock opens)
    - look: "around" and no target mean the same thing
    """
    if len(got) < len(expected):
        return False, "missed_action"
    if len(got) > len(expected):
        return False, "extra_action"
    for want, have in zip(expected, got, strict=True):
        if want["type"] != have["type"]:
            return False, "wrong_action_type"
        if _comparable(want) != _comparable(have):
            return False, "wrong_argument"
    return True, None


def _comparable(action: dict) -> dict:
    args = dict(action.get("args") or {})
    kind = action["type"]
    if kind == "talk":
        return {"npc": args.get("npc")}
    if kind == "use" and args.get("target") in ("door", "north", "south", "east", "west", "up", "down", None):
        args.pop("target", None)
    if kind == "look" and args.get("target") in ("around", "room", "here"):
        args.pop("target")
    return args
