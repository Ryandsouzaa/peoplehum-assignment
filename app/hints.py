"""The `hint` command (FR-17): a sensible next step, without the full solution.

Instead of hand-written hints that can go stale, the hint finder searches the
game itself: a breadth-first search over the rule engine finds the shortest
sequence of actions to the next piece of progress (a new world flag, such as
a door unlocked), then from there to the next, until the win. Only the first
step is revealed, and vaguely ("Marlo has something you'll need").

Chaining short searches, one per flag, keeps each search shallow: a few
milliseconds instead of the ~8 seconds a single search to the win took.
Because each stage takes the shortest route, a rare puzzle where the shortest
route to one flag blocks a later one could be reported as unwinnable; that
can't happen in this world, where the flags must be set in a fixed order.

Because it uses the real engine, a hint is always correct for the current
world.yaml, and it can tell the player honestly when the game can no longer
be won (for example, too little health left).
"""

from __future__ import annotations

from collections import deque

from app.engine.actions import Action
from app.engine.rules import RuleEngine
from app.engine.state import GameState
from app.engine.world import World

MAX_STATES = 6000


class HintFinder:
    def __init__(self, world: World):
        self.world = world
        self.engine = RuleEngine(world)

    def hint(self, state: GameState) -> str:
        if state.status != "playing":
            return "The game is over. Start a new game to play again."
        first = self.first_step(state)
        if first is None:
            return ("You sense the night has turned against you. It may be too late to light the beacon "
                    "from here; starting a new game would give you a fresh chance.")
        return self._phrase(first, state)

    def first_step(self, state: GameState) -> Action | None:
        """The first action of a winning plan, or None if no plan can be found."""
        current = state.model_copy(deep=True)
        current.pending = None
        first: Action | None = None
        # Chain short searches: reach the next flag, then the next, up to the win.
        for _ in range(len(self.world.flags) + 1):
            stage = self._next_progress(current)
            if stage is None:
                return None
            path, current = stage
            first = first or path[0]
            if current.status == "won":
                return first
        return None

    def _next_progress(self, start: GameState) -> tuple[list[Action], GameState] | None:
        """Breadth-first search for the shortest path to a new flag or the win."""
        progress = {f for f, v in start.flags.items() if v}
        queue: deque[tuple[GameState, list[Action]]] = deque([(start, [])])
        seen = {self._key(start)}
        while queue and len(seen) < MAX_STATES:
            current, path = queue.popleft()
            for action in self._candidate_actions(current):
                outcome = self.engine.apply(current, action)
                if not outcome.result.valid or outcome.state.status == "lost":
                    continue
                nxt, steps = outcome.state, path + [outcome.result.action]
                flags = {f for f, v in nxt.flags.items() if v}
                if nxt.status == "won" or flags > progress:
                    return steps, nxt
                key = self._key(nxt)
                if key not in seen:
                    seen.add(key)
                    queue.append((nxt, steps))
        return None

    @staticmethod
    def _key(state: GameState) -> tuple:
        return (
            state.room,
            tuple(sorted(state.inventory)),
            tuple(sorted(f for f, v in state.flags.items() if v)),
            state.coins,
            tuple(sorted(state.shop_stock)),
            state.health > 3,  # coarse: plenty of health vs. getting dangerous
        )

    def _candidate_actions(self, state: GameState) -> list[Action]:
        """Moves that could matter. Look/talk/drop never help win, so they're skipped."""
        room = self.world.room(state.room)
        actions = [Action(type="move", args={"direction": d}) for d in room.exits]
        actions += [Action(type="take", args={"item": i}) for i in state.items_here()
                    if self.world.items[i].portable]
        npc = self.world.shopkeeper.id
        if state.room == self.world.shopkeeper.room:
            actions += [Action(type="trade", args={"npc": npc, "item": i, "mode": "buy"}) for i in state.shop_stock]
            actions += [Action(type="trade", args={"npc": npc, "item": i, "mode": "sell"}) for i in state.inventory
                        if self.world.items[i].sellable]
        for item_id in state.inventory:
            item = self.world.items[item_id]
            for use in item.uses:
                args = {"item": item_id}
                if use.target:
                    args["target"] = use.target
                actions.append(Action(type="use", args=args))
        return actions

    def _phrase(self, action: Action, state: GameState) -> str:
        world = self.world
        args = action.args
        if action.type == "move":
            dest = world.room(world.room(state.room).exits[args["direction"]])
            place = dest.name if "'s " in dest.name else f"the {dest.name}"
            return f"Perhaps it's time to head {args['direction']}, towards {place}."
        if action.type == "take":
            return f"The {world.items[args['item']].name} here might come in handy."
        if action.type == "trade" and args["mode"] == "buy":
            return f"{world.shopkeeper.name} has something on his shelves you'll need."
        if action.type == "trade":
            return f"You could raise a few coins by selling something to {world.shopkeeper.name}."
        if action.type == "use":
            item = world.items[args["item"]].name
            target = args.get("target")
            return f"Have you tried using the {item}{' on the ' + world.items[target].name if target else ''}?"
        return "Take a careful look around."
