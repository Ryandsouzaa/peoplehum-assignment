"""The rule engine: validates and applies actions against RULES.md.

Everything that changes the game goes through `RuleEngine.apply`. It is pure:
it never mutates the state it is given, and returns a new state together with
an `ActionResult` saying whether the action was valid and why. No model is
involved anywhere in this module, so it is fully unit-testable (NFR-1).

Rule numbers in comments (R1.2 etc.) refer to RULES.md.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.engine.actions import ACTION_ARGS, Action, ActionResult
from app.engine.state import GameState
from app.engine.vocab import ROOM_WORDS, article, is_door_phrase, join_names, normalize_direction, the_place
from app.engine.world import Item, ItemUse, World


@dataclass
class Outcome:
    state: GameState
    result: ActionResult


@dataclass
class TurnOutcome:
    state: GameState
    results: list[ActionResult]

    @property
    def all_valid(self) -> bool:
        return all(r.valid for r in self.results)


class RuleEngine:
    def __init__(self, world: World):
        self.world = world

    # ------------------------------------------------------------------ API

    def new_game(self) -> GameState:
        return GameState.new(self.world)

    def apply(self, state: GameState, action: Action) -> Outcome:
        """Validate one action and, if it is valid, apply it to a copy of state."""
        if state.status != "playing":
            return self._reject(state, action, "game_over", "The game is over.")

        missing = self._missing_args(action)
        if missing:
            return self._reject(
                state, action, "missing_argument", f"That needs a {missing} to make sense."
            )

        # Handlers normalise arguments in place, so work on a copy of the action.
        action = action.model_copy(deep=True)
        handler = getattr(self, f"_do_{action.type}")
        new_state = state.copy_deep()
        result: ActionResult = handler(new_state, action)
        if not result.valid:
            # R8.2: a failed action changes nothing.
            return Outcome(state, result)
        self._check_end(new_state, result)
        return Outcome(new_state, result)

    def run(self, state: GameState, actions: list[Action]) -> TurnOutcome:
        """Run actions in order, stopping at the first failure or game end (R8.1)."""
        results: list[ActionResult] = []
        for action in actions:
            outcome = self.apply(state, action)
            results.append(outcome.result)
            state = outcome.state
            if not outcome.result.valid or state.status != "playing":
                break
        return TurnOutcome(state, results)

    # -------------------------------------------------------------- helpers

    @staticmethod
    def _missing_args(action: Action) -> str | None:
        required, optional = ACTION_ARGS[action.type]
        for name in required:
            if not action.args.get(name):
                return name
        if action.type == "move" and not (action.args.get("direction") or action.args.get("room")):
            return "direction"
        return None

    @staticmethod
    def _reject(state: GameState, action: Action, reason: str, message: str) -> Outcome:
        return Outcome(state, ActionResult(action=action, valid=False, reason=reason, message=message))

    @staticmethod
    def _fail(action: Action, reason: str, message: str) -> ActionResult:
        return ActionResult(action=action, valid=False, reason=reason, message=message)

    @staticmethod
    def _ok(action: Action, message: str, *events: dict) -> ActionResult:
        return ActionResult(action=action, valid=True, message=message, events=list(events))

    def _name(self, item_id: str) -> str:
        item = self.world.items.get(item_id)
        return item.name if item else item_id.replace("_", " ")

    def _change_health(self, state: GameState, delta: int) -> int:
        """Apply a health change, clamped to [0, max] (R4.1). Returns the real change."""
        before = state.health
        state.health = max(0, min(self.world.limits.max_health, state.health + delta))
        return state.health - before

    def _check_end(self, state: GameState, result: ActionResult) -> None:
        if state.health <= 0:  # R9.2
            state.status = "lost"
            result.events.append({"kind": "lost"})
            return
        win = self.world.win  # R9.1
        if state.room == win.room and all(state.flags.get(f) for f in win.required_flags):
            state.status = "won"
            result.events.append({"kind": "won"})

    def _visible_items(self, state: GameState) -> list[str]:
        return state.items_here() + state.inventory

    # -------------------------------------------------------------- actions

    def _do_move(self, state: GameState, action: Action) -> ActionResult:
        room = self.world.room(state.room)
        direction = normalize_direction(action.args.get("direction"))
        target_room = action.args.get("room")

        if direction is None and target_room:
            # Moving by room name works only through a direct exit (R1.1).
            if target_room == state.room:
                return self._fail(action, "already_here", f"You're already in {the_place(room.name)}.")
            matches = [d for d, dest in room.exits.items() if dest == target_room]
            if not matches:
                return self._fail(action, "no_exit", "You can't get there from here.")
            direction = matches[0]

        if direction is None or direction not in room.exits:
            return self._fail(action, "no_exit", "There's no way to go in that direction.")

        events: list[dict] = []
        lines: list[str] = []
        lock = room.locked.get(direction)
        if lock and not state.flags.get(lock.flag):
            if lock.key not in state.inventory:  # R1.2
                return self._fail(
                    action, "locked", f"The way {direction} is locked. You need the right key."
                )
            # Walking through with the key counts as using it: unlocked for good.
            state.flags[lock.flag] = True
            events.append({"kind": "unlocked", "direction": direction, "key": lock.key, "flag": lock.flag})
            lines.append(f"You unlock the way {direction} with the {self._name(lock.key)}.")

        destination = self.world.room(room.exits[direction])
        state.room = destination.id
        first_visit = destination.id not in state.visited
        if first_visit:
            state.visited.append(destination.id)
        events.insert(0, {"kind": "moved", "from": room.id, "to": destination.id,
                          "direction": direction, "first_visit": first_visit})

        lines.append(f"You go {direction} to {the_place(destination.name)}.")

        effect = destination.on_enter  # R1.3
        if effect:
            if effect.unless_carrying and effect.unless_carrying in state.inventory:
                if effect.safe_message:
                    lines.append(effect.safe_message)
            elif effect.health:
                change = self._change_health(state, effect.health)
                if effect.message:
                    lines.append(effect.message)
                lines.append(f"You lose {-change} health." if change < 0 else f"You gain {change} health.")
                events.append({"kind": "health_changed", "delta": change, "cause": destination.id})

        # Normalise the arguments so the API reports the canonical direction.
        action.args = {"direction": direction}
        return self._ok(action, " ".join(lines), *events)

    def _do_take(self, state: GameState, action: Action) -> ActionResult:
        item_id = action.args["item"]
        item = self.world.items.get(item_id)
        if item is None:
            return self._fail(action, "unknown_item", "You don't see anything like that here.")
        if item_id in state.inventory:
            return self._fail(action, "already_carrying", f"You're already carrying the {item.name}.")
        if item_id not in state.items_here():
            if state.room == self.world.shopkeeper.room and item_id in state.shop_stock:
                return self._fail(action, "must_buy",
                                  f"The {item.name} belongs to {self.world.shopkeeper.name}. You'd have to buy it.")
            return self._fail(action, "not_here", f"There's no {item.name} here.")
        if not item.portable:  # R2.2
            return self._fail(action, "not_portable", f"The {item.name} won't budge.")
        if len(state.inventory) >= self.world.limits.max_inventory:  # R2.1
            return self._fail(action, "inventory_full",
                              f"Your hands are full. You can carry at most {self.world.limits.max_inventory} things.")
        state.room_items[state.room].remove(item_id)
        state.inventory.append(item_id)
        state.last_item = item_id
        return self._ok(action, f"You take the {item.name}.", {"kind": "took", "item": item_id})

    def _do_drop(self, state: GameState, action: Action) -> ActionResult:
        item_id = action.args["item"]
        item = self.world.items.get(item_id)
        if item is None:
            return self._fail(action, "unknown_item", "You aren't carrying anything like that.")
        if item_id not in state.inventory:  # R2.3
            return self._fail(action, "not_carrying", f"You aren't carrying the {item.name}.")
        state.inventory.remove(item_id)
        state.room_items[state.room].append(item_id)
        state.last_item = item_id
        return self._ok(action, f"You put down the {item.name}.", {"kind": "dropped", "item": item_id})

    def _do_use(self, state: GameState, action: Action) -> ActionResult:
        item_id = action.args["item"]
        item = self.world.items.get(item_id)
        if item is None:
            return self._fail(action, "unknown_item", "You don't have anything like that.")
        # R7.1: carried items, or fixed items in this room.
        usable_here = item_id in state.inventory or (
            item_id in state.items_here() and not item.portable
        )
        if not usable_here:
            if item_id in state.items_here():
                return self._fail(action, "not_carrying", f"You'd need to pick up the {item.name} first.")
            return self._fail(action, "not_carrying", f"You don't have the {item.name}.")
        state.last_item = item_id

        target = self._normalize_target(action.args.get("target"))
        if target is not None:
            action.args["target"] = target
        else:
            action.args.pop("target", None)

        # Keys unlock doors in the current room (R1.2).
        room = self.world.room(state.room)
        locks_for_key = {d: lock for d, lock in room.locked.items() if lock.key == item_id}
        if locks_for_key and (target is None or target == "door" or target in locks_for_key):
            direction = target if target in locks_for_key else next(iter(locks_for_key))
            lock = locks_for_key[direction]
            if state.flags.get(lock.flag):
                return self._fail(action, "already_unlocked", f"The way {direction} is already unlocked.")
            state.flags[lock.flag] = True
            return self._ok(
                action,
                f"You turn the {item.name} in the lock. The way {direction} is now unlocked.",
                {"kind": "unlocked", "direction": direction, "key": item_id, "flag": lock.flag},
            )
        if any(lock.key == item_id for r in self.world.rooms.values() for lock in r.locked.values()):
            return self._fail(action, "no_effect", f"There's nothing here the {item.name} fits.")

        use = self._pick_use(state, item, target)
        if use is None:
            return self._fail(action, "no_effect", f"Using the {item.name} like that does nothing.")
        if use.target:
            action.args["target"] = use.target
            if use.target not in state.items_here():
                return self._fail(action, "target_not_here", f"There's no {self._name(use.target)} here.")
        if use.requires_room and state.room != use.requires_room:  # R7.2
            return self._fail(action, "no_effect", f"Using the {item.name} here does nothing.")
        missing = [f for f in use.requires_flags if not state.flags.get(f)]
        if missing:  # R7.3
            return self._fail(action, use.fail_reason,
                              use.fail_message or "Nothing happens. Something else must come first.")

        events: list[dict] = [{"kind": "used", "item": item_id, "target": use.target}]
        lines = [use.message or f"You use the {item.name}."]
        if use.health:
            change = self._change_health(state, use.health)
            events.append({"kind": "health_changed", "delta": change, "cause": item_id})
            if change > 0:
                lines.append(f"You gain {change} health.")
            elif change < 0:
                lines.append(f"You lose {-change} health.")
            else:
                lines.append("You already feel as well as you can.")
        for flag in use.sets_flags:
            state.flags[flag] = True
            events.append({"kind": "flag_set", "flag": flag})
        if use.consumes:  # R3.2
            if item_id in state.inventory:
                state.inventory.remove(item_id)
            else:
                state.room_items[state.room].remove(item_id)
            state.consumed.append(item_id)
            state.last_item = None
            events.append({"kind": "consumed", "item": item_id})
        return self._ok(action, " ".join(lines), *events)

    def _normalize_target(self, target: str | None) -> str | None:
        if not target:
            return None
        lowered = target.strip().lower()
        direction = normalize_direction(lowered)
        if direction:
            return direction
        if is_door_phrase(lowered):
            return "door"
        return target

    def _pick_use(self, state: GameState, item: Item, target: str | None) -> ItemUse | None:
        if target:
            return next((u for u in item.uses if u.target == target), None)
        untargeted = [u for u in item.uses if u.target is None]
        if untargeted:
            return untargeted[0]
        # "use the matches" next to the beacon: infer the only sensible target.
        here = state.items_here()
        targeted_here = [u for u in item.uses if u.target in here]
        if len(targeted_here) == 1:
            return targeted_here[0]
        return item.uses[0] if len(item.uses) == 1 else None

    def _do_talk(self, state: GameState, action: Action) -> ActionResult:
        npc = self.world.shopkeeper
        if action.args["npc"] != npc.id:
            return self._fail(action, "unknown_npc", "There's nobody like that to talk to.")
        if state.room != npc.room:
            return self._fail(action, "npc_not_here", f"{npc.name} isn't here.")
        message = action.args.get("message", "")
        return self._ok(action, f"You speak with {npc.name}.",
                        {"kind": "talked", "npc": npc.id, "message": message})

    def _do_trade(self, state: GameState, action: Action) -> ActionResult:
        npc = self.world.shopkeeper
        item_id, mode = action.args["item"], action.args["mode"].lower()
        action.args["mode"] = mode
        if action.args["npc"] != npc.id:
            return self._fail(action, "unknown_npc", "There's nobody like that to trade with.")
        if state.room != npc.room:  # R6.1
            return self._fail(action, "npc_not_here", f"{npc.name} isn't here to trade with.")
        item = self.world.items.get(item_id)
        if item is None:
            return self._fail(action, "unknown_item", f"{npc.name} has never heard of such a thing.")
        if mode == "buy":
            return self._buy(state, action, item)
        if mode == "sell":
            return self._sell(state, action, item)
        return self._fail(action, "invalid_mode", "You can either buy or sell.")

    def _buy(self, state: GameState, action: Action, item: Item) -> ActionResult:
        npc = self.world.shopkeeper
        if item.id not in state.shop_stock:  # R6.2
            return self._fail(action, "not_in_stock", f"{npc.name} doesn't have the {item.name} for sale.")
        price = state.shop_stock[item.id]
        if state.coins < price:
            return self._fail(action, "cannot_afford",
                              f"The {item.name} costs {price} coins and you only have {state.coins}.")
        if len(state.inventory) >= self.world.limits.max_inventory:
            return self._fail(action, "inventory_full", "Your hands are too full to carry anything more.")
        state.coins -= price
        del state.shop_stock[item.id]
        state.inventory.append(item.id)
        state.last_item = item.id
        return self._ok(action, f"You buy the {item.name} from {npc.name} for {price} coins.",
                        {"kind": "bought", "item": item.id, "price": price})

    def _sell(self, state: GameState, action: Action, item: Item) -> ActionResult:
        npc = self.world.shopkeeper
        if item.id not in state.inventory:  # R6.3
            return self._fail(action, "not_carrying", f"You aren't carrying the {item.name}.")
        if not item.sellable:  # R6.4
            return self._fail(action, "not_sellable", f"{npc.name} won't buy the {item.name}.")
        price = npc.buy_price(item)
        state.inventory.remove(item.id)
        state.shop_stock[item.id] = item.value
        state.coins += price
        state.last_item = None
        return self._ok(action, f"You sell the {item.name} to {npc.name} for {price} coins.",
                        {"kind": "sold", "item": item.id, "price": price})

    def _do_look(self, state: GameState, action: Action) -> ActionResult:
        target = (action.args.get("target") or "").strip()
        room = self.world.room(state.room)
        if not target or target.lower() in ROOM_WORDS or target in (room.id, room.name.lower()):
            action.args.pop("target", None)
            return self._ok(action, self.describe_room(state), {"kind": "looked", "target": None})

        npc = self.world.shopkeeper
        if target == npc.id:
            if state.room != npc.room:
                return self._fail(action, "npc_not_here", f"{npc.name} isn't here.")
            return self._ok(action, f"{npc.name}: {npc.personality}", {"kind": "looked", "target": npc.id})

        direction = normalize_direction(target)
        if direction:
            action.args["target"] = direction
            if direction not in room.exits:
                return self._fail(action, "no_exit", f"There's nothing to see {direction}.")
            dest = self.world.room(room.exits[direction])
            return self._ok(action, f"The way {direction} leads to {the_place(dest.name)}.",
                            {"kind": "looked", "target": direction})

        item = self.world.items.get(target)
        in_shop = state.room == npc.room and target in state.shop_stock
        if item is None or not (target in self._visible_items(state) or in_shop):
            return self._fail(action, "not_here", "You don't see that here.")
        state.last_item = target
        text = item.description or f"It's {article(item.name)}."
        if in_shop:
            text += f" {npc.name} is selling it for {state.shop_stock[target]} coins."
        return self._ok(action, text, {"kind": "looked", "target": target})

    def _do_inventory(self, state: GameState, action: Action) -> ActionResult:
        names = [article(self._name(i)) for i in state.inventory]
        held = f"You're carrying {join_names(names)}" if names else "You're carrying nothing"
        return self._ok(
            action,
            f"{held} ({len(state.inventory)}/{self.world.limits.max_inventory}), "
            f"with {state.coins} coins and {state.health} health.",
            {"kind": "inventory"},
        )

    # ------------------------------------------------------- descriptions

    def describe_room(self, state: GameState) -> str:
        room = self.world.room(state.room)
        parts = [f"{room.name}. {room.description}"]
        items = [article(self._name(i)) for i in state.items_here()]
        if items:
            parts.append(f"You see {join_names(items)}.")
        if state.room == self.world.shopkeeper.room:
            npc = self.world.shopkeeper
            wares = [f"{self._name(i)} ({p} coins)" for i, p in state.shop_stock.items()]
            parts.append(f"{npc.name} is here, selling {join_names(wares)}." if wares
                         else f"{npc.name} is here, but his shelves are bare.")
        exits = []
        for direction, dest in room.exits.items():
            lock = room.locked.get(direction)
            locked = lock is not None and not state.flags.get(lock.flag)
            exits.append(f"{direction} ({self.world.room(dest).name}{', locked' if locked else ''})")
        parts.append(f"Exits: {', '.join(exits)}.")
        return " ".join(parts)
