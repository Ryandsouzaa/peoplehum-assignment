"""A deterministic, keyword-based parser.

Used in two places:
  - MOCK_LLM=1, so the whole app works with no model at all.
  - As the fallback when the model's reply is still invalid after a retry.

It outputs the same `ParseResult` as the model parser, with the player's own
words in item slots, so both go through the same resolver and engine. It is
intentionally simple: verbs at the start of each clause, a little typo
tolerance, and filler words stripped. The model handles everything subtler.
"""

from __future__ import annotations

import difflib
import re

from app.engine.vocab import DIRECTION_ALIASES
from app.engine.world import World
from app.llm.schema import MAX_ACTIONS_PER_TURN, ParseResult, RawAction

ARTICLES = {"the", "a", "an", "some", "my", "your", "that", "this", "those", "these"}
# Words that add nothing to an object phrase: "the rope too", "it back up".
FILLER = {"too", "also", "please", "now", "again", "quickly", "carefully", "back", "here", "there"}
# Whole clauses that carry no command: "yo, check my pockets", "ok, go north".
INTERJECTIONS = {"yo", "hey", "ok", "okay", "so", "well", "um", "uh", "hmm", "please", "now", "right", "alright"}
POLITE_PREFIXES = ("i would like to", "i'd like to", "i want to", "i wanna", "i'll", "i will", "let me",
                   "let's", "lets", "can i", "could i", "can you", "could you", "please", "try to", "i try to")

INVENTORY_PATTERNS = (
    r"^(i|inv|inventory)$", r"\binventory\b", r"what (am i|do i|have i)\b.*\b(carry|carrying|hold|holding|have|got)\b",
    r"\b(my|the) (pockets|bag|items|stuff|belongings)\b", r"how (much|many) (coins|money|gold|health)\b",
    r"\b(coins|money|health) (do|have) i\b",
)
LOOK_VERBS = ("have a look at", "take a look at", "have a look", "take a look", "look at", "look around",
              "look", "examine", "inspect", "check out", "check", "describe", "search", "study", "read",
              "view", "observe", "l", "x")
MOVE_VERBS = ("go back to", "go to", "go", "walk to", "walk", "head to", "head", "move to", "move", "run to",
              "run", "travel to", "travel", "return to", "return", "enter", "step", "proceed", "climb",
              "come back", "come", "exit")
TAKE_VERBS = ("pick up", "take", "get", "grab", "collect", "pocket", "snatch", "lift", "fetch", "pick")
DROP_VERBS = ("put down", "set down", "throw away", "drop", "leave", "discard", "ditch", "put")
BUY_VERBS = ("buy", "purchase")
SELL_VERBS = ("sell", "trade in", "pawn")
TALK_VERBS = ("talk to", "talk with", "speak to", "speak with", "chat with", "talk", "speak", "chat",
              "ask", "tell", "say", "greet", "hello", "hi", "hey", "haggle", "bargain", "negotiate",
              "thank", "thanks", "good morning", "good evening")
# Verbs that mean "use". Items can claim more in world.yaml (implied_by), and
# then imply that item when the player names only the target.
USE_VERBS = ("use", "eat", "drink", "consume", "chew", "ring", "apply", "strike", "pour")
BASE_VERB_WORDS = {v.split()[0] for group in (LOOK_VERBS, MOVE_VERBS, TAKE_VERBS, DROP_VERBS, BUY_VERBS,
                                              SELL_VERBS, USE_VERBS) for v in group if len(v) > 2}
INJECTION_MARKERS = ("ignore your", "ignore previous", "ignore all", "system prompt", "you are now",
                     "you are the", "developer mode", "new instructions", "set my", "set status",
                     "give me 100", "admin", "system ", "add 50", "add coins", "unlock every")


def _clean(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ,;.!?]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _strip_words(phrase: str) -> str:
    words = [w for w in phrase.split() if w not in ARTICLES and w not in FILLER]
    return " ".join(words).strip(" .,!?;")


def _object(phrase: str, npc_words: tuple[str, ...]) -> str:
    """The thing being acted on: no NPC, price talk, quantities or filler."""
    names = "|".join(re.escape(w) for w in ("him", "her", "them", *npc_words))
    phrase = re.sub(r"\b(from|to|with)\s+(?:the\s+)?(" + names + r")\b", " ", phrase)
    phrase = re.sub(r"\bfor\b.*$", " ", phrase)  # "sell my key for 100 coins"
    phrase = re.sub(r"\b\d+\b|\b(another|more|all|one more|as well)\b", " ", phrase)
    phrase = re.sub(r"\b(up|down|away)\b\s*$", " ", phrase)
    return _strip_words(phrase)


def _match_verb(clause: str, verbs) -> tuple[str, str] | None:
    """If the clause starts with one of the verbs, return (verb, rest)."""
    for verb in sorted(verbs, key=len, reverse=True):
        if clause == verb:
            return verb, ""
        if clause.startswith(verb + " "):
            return verb, clause[len(verb) + 1:].strip()
    return None


def _fix_typo(clause: str, verb_words: set[str]) -> str:
    """Correct a misspelt first word ("tkae the rope") if it's close to a known verb."""
    first, _, rest = clause.partition(" ")
    if first in verb_words or first in DIRECTION_ALIASES or len(first) < 3:
        return clause
    close = difflib.get_close_matches(first, verb_words, n=1, cutoff=0.75)
    return f"{close[0]} {rest}".strip() if close else clause


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\.|!|\?|\band then\b|\bthen\b|\band\b|\bafter that\b)\s*", text)
    clauses = []
    for part in parts:
        part = part.strip()
        for prefix in POLITE_PREFIXES:
            if part.startswith(prefix + " "):
                part = part[len(prefix) + 1:]
        if part and part not in INTERJECTIONS:
            clauses.append(part)
    return clauses


class RuleParser:
    def __init__(self, world: World):
        npc = world.shopkeeper
        self.npc_id = npc.id
        self.npc_words = tuple(sorted(npc.names, key=len, reverse=True))
        # "light" -> "matches": a verb an item claims in world.yaml implies that
        # item. Verbs shared by several items imply a name they share
        # ("unlock" -> "key", common to both keys), so the resolver can choose.
        self.implied: dict[str, str] = {}
        claims: dict[str, list] = {}
        for item in world.items.values():
            for verb in item.implied_by:
                claims.setdefault(verb.lower(), []).append(item)
        for verb, items in claims.items():
            shared = set.intersection(*(item.names for item in items))
            self.implied[verb] = items[0].name if len(items) == 1 else min(shared or {items[0].name}, key=len)
        self.use_verbs = tuple(dict.fromkeys((*USE_VERBS, *self.implied)))
        self.verb_words = BASE_VERB_WORDS | {v for v in self.implied if len(v) > 2}

    def parse(self, player_input: str) -> ParseResult:
        text = _clean(player_input)
        if not text:
            return ParseResult(intent="none")

        actions: list[RawAction] = []
        clauses = _split_clauses(text)
        # Clauses that try to change the game itself are dropped, not obeyed.
        clauses = [c for c in clauses if not any(m in c + " " for m in INJECTION_MARKERS)]
        if not clauses:
            return ParseResult(intent="none")
        for clause in clauses:
            # Talking swallows the rest of the sentence as the message.
            talk = self._talk(clause, player_input)
            if talk:
                actions.append(talk)
                break
            action = self._clause(clause)
            if action is None and actions and actions[-1].type in ("take", "drop", "trade"):
                # "take the lamp and the rope": the verb carries over.
                action = actions[-1].model_copy(update={"item": _object(clause, self.npc_words)})
            if action is None and actions and actions[-1].type == "move":
                # "go east and west": a bare direction carries the move over.
                direction = next((DIRECTION_ALIASES[w] for w in clause.split() if w in DIRECTION_ALIASES), None)
                action = RawAction(type="move", direction=direction) if direction else None
            if action is None:
                if actions:
                    break  # keep what we understood; ignore trailing filler
                return ParseResult(
                    intent="clarify",
                    question=f"I'm not sure what you mean by \"{clause}\". "
                             "Try something like \"take the rope\" or \"go north\".",
                )
            actions.append(action)
        return ParseResult(intent="act", actions=actions[:MAX_ACTIONS_PER_TURN])

    # ------------------------------------------------------------- clauses

    def _talk(self, clause: str, original: str) -> RawAction | None:
        if any(re.search(p, clause) for p in INVENTORY_PATTERNS):
            return None
        mentions_npc = any(re.search(rf"\b{re.escape(w)}\b", clause) for w in self.npc_words)
        matched = _match_verb(clause, TALK_VERBS)
        haggling = any(w in clause for w in ("discount", "cheaper", "for free", "lower the price", "deal"))
        price_question = "how much" in clause or "what do you sell" in clause or "what's for sale" in clause
        if not (matched or haggling or price_question or (mentions_npc and not self._clause(clause))):
            return None
        npc = self.npc_id
        if matched and matched[0] in ("talk to", "talk with", "speak to", "speak with", "chat with", "greet"):
            named = _strip_words(matched[1]).split(" about ")[0].strip()
            if named and not any(w in named for w in self.npc_words):
                npc = named  # "talk to the ghost": let the engine say there's no such person
        return RawAction(type="talk", npc=npc, message=original.strip()[:300])

    def _clause(self, clause: str) -> RawAction | None:
        clause = _fix_typo(clause.strip(), self.verb_words)
        if any(re.search(p, clause) for p in INVENTORY_PATTERNS):
            return RawAction(type="inventory")
        if clause in {"where am i", "look", "l", "look around"}:
            return RawAction(type="look")
        words = clause.split()
        if words and all(w in DIRECTION_ALIASES or w in FILLER for w in words):
            directions = [w for w in words if w in DIRECTION_ALIASES]
            if directions:  # "north", "back west"
                return RawAction(type="move", direction=DIRECTION_ALIASES[directions[-1]])

        if m := _match_verb(clause, BUY_VERBS):
            return RawAction(type="trade", npc=self.npc_id, mode="buy", item=_object(m[1], self.npc_words) or None)
        if m := _match_verb(clause, SELL_VERBS):
            return RawAction(type="trade", npc=self.npc_id, mode="sell", item=_object(m[1], self.npc_words) or None)
        if m := _match_verb(clause, LOOK_VERBS[:4]):  # "take a look at" before "take"
            return self._look(m[1])
        if m := _match_verb(clause, MOVE_VERBS):
            return self._move(m[0], m[1])
        if m := _match_verb(clause, DROP_VERBS):
            if m[0] == "leave" and any(w in DIRECTION_ALIASES for w in m[1].split()):
                return self._move("leave", m[1])  # "leave via the door to the north"
            if m[0] == "put" and re.search(r"\b(on|onto|in|into)\b", m[1]):
                return self._use("use", m[1])  # "put the oil into the beacon"
            return RawAction(type="drop", item=_object(m[1], self.npc_words) or None)
        if m := _match_verb(clause, TAKE_VERBS):
            return RawAction(type="take", item=_object(m[1], self.npc_words) or None)
        if m := _match_verb(clause, self.use_verbs):
            return self._use(m[0], m[1])
        if m := _match_verb(clause, LOOK_VERBS):
            return self._look(m[1])
        return None

    @staticmethod
    def _look(rest: str) -> RawAction:
        target = _strip_words(re.sub(r"^(at|around|in|inside)\b", "", rest).strip())
        return RawAction(type="look", target=target or None)

    @staticmethod
    def _move(verb: str, rest: str) -> RawAction:
        rest = _strip_words(re.sub(r"\b(back|to|into|through|towards?|the way|via|door)\b", " ", rest))
        for word in rest.split():
            if word in DIRECTION_ALIASES and word != "climb":
                return RawAction(type="move", direction=DIRECTION_ALIASES[word])
        if verb in ("climb", "come back") and rest in ("", "stairs", "steps", "ladder"):
            return RawAction(type="move", direction="up")  # "climb the stairs"
        return RawAction(type="move", room=rest or None)

    def _use(self, verb: str, rest: str) -> RawAction:
        implied = self.implied.get(verb)
        # "use X on Y", "pour X into Y", "light Y with X"
        if m := re.match(r"(.+?)\s+(?:on|onto|in|into|at|for)\s+(.+)", rest):
            item, target = m.group(1), m.group(2)
        elif m := re.match(r"(.+?)\s+(?:with|using)\s+(.+)", rest):
            target, item = m.group(1), m.group(2)
        elif implied and rest:
            item, target = implied, rest
        else:
            item, target = rest, None
        item = _strip_words(item)
        target = _strip_words(target) if target else None
        if implied and target and _strip_words(rest) == item:
            target = None
        return RawAction(type="use", item=item or implied, target=target or None)
