"""Turn the player's words into world IDs, in code, and detect ambiguity (FR-13).

The parser copies the player's words ("lamp", "the key", "it"). This module
decides what they refer to, using what is actually in scope right now:
  - "take lamp" in a room with two lamps -> ask which one (R8.3)
  - "it" -> the last item the player handled, or ask if there isn't one
  - "head to the kitchen" -> the exit that leads there

Doing this in code instead of trusting the model means the game never guesses
on the player's behalf, and the logic is unit-testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.engine.actions import Action
from app.engine.state import GameState, PendingClarification
from app.engine.vocab import DIRECTION_ALIASES, ROOM_WORDS, is_door_phrase, normalize_direction
from app.engine.world import World
from app.llm.schema import RawAction

ARTICLES = {"the", "a", "an", "some", "my", "your", "that", "this", "those", "these", "one", "ones"}
PRONOUNS = {"it", "them", "that", "this", "that one", "this one", "the one"}
# Words in room names that never identify a room on their own.
STOPWORDS = {"the", "of", "a", "an", "room", "s"}


def normalize_phrase(phrase: str | None) -> str:
    if not phrase:
        return ""
    phrase = phrase.lower().replace("_", " ").replace("’", "'")
    phrase = re.sub(r"[^a-z0-9' ]", " ", phrase)
    words = [w for w in phrase.split() if w not in ARTICLES]
    return " ".join(words)


@dataclass
class Resolution:
    actions: list[Action] = field(default_factory=list)
    clarification: PendingClarification | None = None
    notes: list[str] = field(default_factory=list)  # for the debug panel


@dataclass
class _Run:
    """Working data for one call to Resolver.resolve."""

    state: GameState
    raw_actions: list[RawAction]
    model_input: str | None
    player_input: str | None
    recent_item: str | None
    resolution: Resolution = field(default_factory=Resolution)
    filled_items: set[str] = field(default_factory=set)


class Resolver:
    def __init__(self, world: World):
        self.world = world
        # Words in item names that end in "s" but aren't plurals ("matches").
        self._name_words = {w for item in world.items.values() for name in item.names
                            for w in normalize_phrase(name).split() if w.endswith("s")}
        # Words that identify each room: its ID's first word, plus words of its
        # name that no other room shares ("damp" -> cellar, "tower" -> stairs).
        name_words = {r: set(normalize_phrase(room.name).replace("'s", "").split()) - STOPWORDS
                      for r, room in world.rooms.items()}
        counts: dict[str, int] = {}
        for words in name_words.values():
            for w in words:
                counts[w] = counts.get(w, 0) + 1
        self._room_words = {r: {w for w in words if counts[w] == 1} | {r.split("_")[0]}
                            for r, words in name_words.items()}

    # ---------------------------------------------------------------- items

    def match_items(self, phrase: str, candidates: list[str]) -> list[str]:
        """Items in `candidates` the phrase could mean, best matches only."""
        phrase = normalize_phrase(phrase)
        if not phrase:
            return []
        exact = [i for i in candidates if phrase in {normalize_phrase(n) for n in self.world.items[i].names}]
        if exact:
            return list(dict.fromkeys(exact))
        words = set(phrase.split())
        # "keys" -> "key": plurals and quantities still name the item.
        words = {w[:-1] if w.endswith("s") and len(w) > 3 and w not in self._name_words else w
                 for w in words if not w.isdigit()}
        partial = []
        for item_id in candidates:
            for name in self.world.items[item_id].names:
                if words <= set(normalize_phrase(name).split()):
                    partial.append(item_id)
                    break
        return list(dict.fromkeys(partial))

    def _resolve_item(
        self, phrase: str, scopes: list[list[str]], recent_item: str | None
    ) -> tuple[str | None, list[str]]:
        """Return (item_id, []) when clear, or (None, candidates) when ambiguous.

        An unrecognisable phrase comes back unchanged as the "id", so the
        engine rejects it with unknown_item rather than us guessing.
        """
        cleaned = normalize_phrase(phrase)
        if phrase.strip().lower() in PRONOUNS or cleaned in PRONOUNS or cleaned == "":
            if recent_item:
                return recent_item, []
            return None, []
        if phrase in self.world.items:
            return phrase, []
        for scope in scopes:
            matches = self.match_items(phrase, scope)
            if len(matches) == 1:
                return matches[0], []
            if len(matches) > 1:
                return None, matches
        everywhere = self.match_items(phrase, list(self.world.items))
        if everywhere:
            return everywhere[0], []  # not in scope; the engine will say it isn't here
        return phrase.strip().lower().replace(" ", "_"), []

    def ambiguous_with_input(
        self, item_id: str, player_input: str, scope: list[str]
    ) -> list[str] | None:
        """Safety net for when a model answers with an ID the player didn't pin down.

        If the player's words only name things that several in-scope items
        share ("lamp" with an oil lamp and a brass lamp here), and nothing that
        is unique to the chosen item, the choice was a guess.
        """
        if item_id not in scope:
            return None
        text = " " + normalize_phrase(player_input) + " "
        others = [i for i in scope if i != item_id]
        chosen_names = {normalize_phrase(n) for n in self.world.items[item_id].names}
        unique_hit = shared_hit = False
        rivals: set[str] = set()
        for name in chosen_names:
            if not name or f" {name} " not in text:
                continue
            sharing = [o for o in others if name in {normalize_phrase(n) for n in self.world.items[o].names}]
            if sharing:
                shared_hit = True
                rivals.update(sharing)
            else:
                unique_hit = True
        if shared_hit and not unique_hit:
            return [item_id, *sorted(rivals)]
        return None

    # ---------------------------------------------------------------- rooms

    def resolve_room(self, phrase: str, state: GameState) -> str:
        """Map 'the kitchen', 'tower', 'shop' to a room ID, preferring adjacent rooms."""
        cleaned = normalize_phrase(phrase)
        if cleaned.replace(" ", "_") in self.world.rooms:
            return cleaned.replace(" ", "_")
        adjacent = list(dict.fromkeys(self.world.room(state.room).exits.values()))
        npc = self.world.shopkeeper
        candidates: list[str] = []
        for room_id in adjacent + [r for r in self.world.rooms if r not in adjacent]:
            room = self.world.room(room_id)
            words = set(self._room_words[room_id])
            if room_id == npc.room:
                words |= {"shop", "store"} | {normalize_phrase(n) for n in npc.names}
            if cleaned == normalize_phrase(room.name) or set(cleaned.split()) & words:
                candidates.append(room_id)
        return candidates[0] if candidates else cleaned.replace(" ", "_")

    # --------------------------------------------------------------- actions

    def resolve(
        self, raw_actions: list[RawAction], state: GameState, model_input: str | None = None,
        player_input: str | None = None,
    ) -> Resolution:
        """Resolve every action. Stops at the first ambiguity and returns a question.

        `model_input` is the player's text when the actions came from the
        model; it enables the safety nets for guessed IDs and directions.
        `player_input` (the player's text, from any parser) lets a missing
        item be filled from what the player actually named.
        """
        run = _Run(state=state, raw_actions=raw_actions, model_input=model_input,
                   player_input=player_input or model_input, recent_item=state.last_item)
        here, carried = state.items_here(), list(state.inventory)
        stock = list(state.shop_stock) if state.room == self.world.shopkeeper.room else []

        for index, raw in enumerate(raw_actions):
            args: dict[str, str] = {}

            def fill(slot: str, scopes: list[list[str]], guard_scope: list[str],
                     index=index, args=args) -> bool:
                return self._fill_item(run, index, slot, scopes, guard_scope, args)

            kind = raw.type
            ok = True
            if kind == "move":
                direction = normalize_direction(raw.direction) or normalize_direction(raw.room)
                if direction and run.model_input and not self._names_a_way(run.model_input, state):
                    # The model picked a direction the player never said ("go").
                    run.resolution.notes.append(f"model chose {direction}, but the input names no direction or place")
                    direction = None
                    raw = raw.model_copy(update={"direction": None, "room": None})
                if direction:
                    args["direction"] = direction
                elif raw.room:
                    args["room"] = self.resolve_room(raw.room, state)
                elif raw.direction:
                    args["direction"] = raw.direction.lower()
                else:  # "go" with no destination: ask rather than guess
                    run.resolution.clarification = PendingClarification(
                        question="Which way would you like to go?", action_type="move")
                    return run.resolution
            elif kind == "take":
                ok = fill("item", [here, stock, carried], here)
            elif kind == "drop":
                ok = fill("item", [carried, here], carried)
            elif kind == "use":
                ok = fill("item", [carried, here], carried + here) and fill(
                    "target", [here, carried], here + carried)
            elif kind == "look":
                if raw.target:
                    target = normalize_phrase(raw.target)
                    if target in ROOM_WORDS or normalize_direction(target):
                        args["target"] = normalize_direction(target) or target
                    elif self._npc_id(target):
                        args["target"] = self._npc_id(target)
                    else:
                        ok = fill("target", [here, carried, stock], here + carried + stock)
            elif kind in ("talk", "trade"):
                unknown_npc = normalize_phrase(raw.npc).replace(" ", "_")
                args["npc"] = self._npc_id(raw.npc) or unknown_npc or self.world.shopkeeper.id
                if kind == "talk":
                    args["message"] = (raw.message or "").strip()[:300]
                else:
                    mode = (raw.mode or "").strip().lower()
                    args["mode"] = {"purchase": "buy", "sale": "sell"}.get(mode, mode)
                    scopes = [stock, carried] if args["mode"] == "buy" else [carried, stock]
                    ok = fill("item", scopes, scopes[0])
            if not ok:
                return run.resolution
            run.resolution.actions.append(Action(type=kind, args=args))
        return run.resolution

    def _fill_item(self, run: "_Run", index: int, slot: str, scopes: list[list[str]],
                   guard_scope: list[str], args: dict[str, str]) -> bool:
        """Resolve one item slot of one action into `args`. False means a question was set."""
        raw = run.raw_actions[index]
        phrase = getattr(raw, slot)
        if phrase is None and slot == "item" and raw.type in ("take", "drop", "use", "trade"):
            return self._fill_missing_item(run, index, scopes, args)
        if phrase is None:
            return True
        if raw.type == "use" and slot == "target":
            direction = normalize_direction(phrase)
            if direction or is_door_phrase(normalize_phrase(phrase)):
                args[slot] = direction or "door"
                return True
        item_id, candidates = self._resolve_item(phrase, scopes, run.recent_item)
        if item_id and run.model_input and item_id == phrase:
            candidates = self.ambiguous_with_input(item_id, run.model_input, guard_scope) or []
            if candidates:
                run.resolution.notes.append(f"model chose {item_id} but the input could mean {candidates}")
                item_id = None
        if item_id is None and raw.type == "use" and slot == "item" and candidates:
            # "unlock the door" carrying two keys: if only one of them fits a
            # lock in this room, that's the one. Not a guess.
            fitting = self._keys_fitting_here(candidates, run.state)
            if len(fitting) == 1:
                item_id = fitting[0]
                run.resolution.notes.append(f"{item_id} is the only one of {candidates} that fits a lock here")
        if item_id is None:
            run.resolution.clarification = self._question(run.raw_actions, index, slot, phrase, candidates)
            return False
        args[slot] = item_id
        if item_id in self.world.items:
            # "it" now means this item, for the rest of the command.
            run.recent_item = item_id
        return True

    def _fill_missing_item(self, run: "_Run", index: int, scopes: list[list[str]], args: dict[str, str]) -> bool:
        """The parser left out the item ("buy" with no thing): take it from the player's own words.

        Items named in the input and in scope are used in the order they were
        mentioned, so "buy the iron key and the matches" fills two trades.
        With nothing to go on, ask.
        """
        raw = run.raw_actions[index]
        in_scope = list(dict.fromkeys(i for scope in scopes for i in scope))
        mentioned = self.items_mentioned(run.player_input or "", in_scope)
        unused = [i for i in mentioned if i not in run.filled_items]
        if unused:
            args["item"] = unused[0]
            run.filled_items.add(unused[0])
            run.recent_item = unused[0]
            run.resolution.notes.append(f"item missing from the parse; filled {unused[0]} from the player's words")
            return True
        verb = {"trade": raw.mode or "trade", "use": "use", "take": "take", "drop": "drop"}[raw.type]
        run.resolution.clarification = PendingClarification(
            question=f"What would you like to {verb}?", action_type=raw.type, slot="item")
        return False

    def items_mentioned(self, text: str, candidates: list[str]) -> list[str]:
        """Candidate items the text names, in the order they're first mentioned."""
        cleaned = " " + normalize_phrase(text) + " "
        found: list[tuple[int, str]] = []
        for item_id in candidates:
            positions = [cleaned.find(f" {normalize_phrase(n)} ") for n in self.world.items[item_id].names]
            positions = [p for p in positions if p >= 0]
            if positions:
                found.append((min(positions), item_id))
        return [item_id for _, item_id in sorted(found)]

    def _names_a_way(self, text: str, state: GameState) -> bool:
        """Does the player's text name a direction or a place to go?"""
        words = set(normalize_phrase(text).split())
        if words & set(DIRECTION_ALIASES):
            return True
        room = self.world.room(state.room)
        if len(set(room.exits)) == 1 and words & {"leave", "exit", "out", "outside"}:
            return True  # "leave the shop": there's only one way out
        npc = self.world.shopkeeper
        for room_id in self.world.rooms:
            names = set(self._room_words[room_id])
            names.add(room_id.split("_")[0])
            if room_id == npc.room:
                names |= {"shop", "store"}
            if words & names:
                return True
        return False

    def _keys_fitting_here(self, candidates: list[str], state: GameState) -> list[str]:
        locks = self.world.room(state.room).locked.values()
        return [c for c in candidates if any(lock.key == c for lock in locks)]

    def _npc_id(self, phrase: str | None) -> str | None:
        npc = self.world.shopkeeper
        cleaned = normalize_phrase(phrase)
        if not cleaned:
            return None
        if cleaned in {normalize_phrase(n) for n in npc.names} or npc.id in cleaned.split():
            return npc.id
        return None

    def _question(
        self, raw_actions: list[RawAction], index: int, slot: str, phrase: str, candidates: list[str]
    ) -> PendingClarification:
        if candidates:
            names = [f"the {self.world.items[c].name}" for c in candidates]
            question = f"Which do you mean: {', '.join(names[:-1])} or {names[-1]}?"
        else:
            question = f"What do you mean by \"{phrase}\"?"
        return PendingClarification(
            question=question,
            original_input="",
            action_type=raw_actions[index].type,
            slot=slot,
            candidates=candidates,
            raw_actions=[a.model_dump(exclude_none=True) for a in raw_actions],
            index=index,
        )

    def answer_clarification(self, pending: PendingClarification, answer: str) -> list[RawAction] | None:
        """If the answer names exactly one candidate, rebuild the original actions with it."""
        if not pending.candidates or len(normalize_phrase(answer).split()) > 5:
            return None
        cleaned = normalize_phrase(re.sub(r"\b(i mean|i meant|the one|one)\b", " ", answer.lower()))
        matches = self.match_items(cleaned, pending.candidates) if cleaned else []
        if len(matches) != 1:
            return None
        raw = [RawAction.model_validate(a) for a in pending.raw_actions]
        setattr(raw[pending.index], pending.slot, matches[0])
        return raw

