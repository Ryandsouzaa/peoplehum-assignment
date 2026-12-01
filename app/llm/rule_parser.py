"""A deterministic, keyword-based parser.

Used in two places:
  - MOCK_LLM=1, so the whole app works with no model at all.
  - As the fallback when the model's reply is still invalid after a retry.

It outputs the same `ParseResult` as the model parser, with the player's own
words in item slots, so both go through the same resolver and engine.
"""

from __future__ import annotations

import re

from app.engine.vocab import DIRECTION_ALIASES
from app.llm.schema import MAX_ACTIONS_PER_TURN, ParseResult, RawAction

ARTICLES = {"the", "a", "an", "some", "my", "your", "that", "this", "those", "these"}

INVENTORY_PHRASES = (
    "inventory", "inv", "i", "what am i carrying", "what am i holding", "what do i have",
    "what have i got", "check my bag", "check my pockets", "my items", "my stuff",
)
LOOK_VERBS = ("look at", "look around", "look", "examine", "inspect", "check out", "check",
              "describe", "search", "study", "read", "view", "observe", "l", "x")
MOVE_VERBS = ("go to", "go", "walk to", "walk", "head to", "head", "move to", "move", "run to", "run",
              "travel to", "travel", "return to", "return", "enter", "step", "proceed", "climb", "go back to")
TAKE_VERBS = ("pick up", "take", "get", "grab", "collect", "pocket", "snatch", "lift", "fetch", "pick")
DROP_VERBS = ("put down", "set down", "throw away", "drop", "leave", "discard", "ditch", "put")
BUY_VERBS = ("buy", "purchase")
SELL_VERBS = ("sell", "trade in", "pawn")
TALK_VERBS = ("talk to", "talk with", "speak to", "speak with", "chat with", "talk", "speak", "chat",
              "ask", "tell", "say", "greet", "hello", "hi", "hey", "haggle", "bargain", "negotiate",
              "thank", "thanks", "good morning", "good evening")
# use-like verbs, and the item they imply when the player names only the target
USE_VERBS: dict[str, str | None] = {
    "use": None, "eat": None, "drink": None, "consume": None, "chew": None, "ring": None,
    "apply": None, "light": "matches", "ignite": "matches", "burn": "matches", "strike": None,
    "unlock": "key", "open": "key", "pour": None, "fill": "oil", "fuel": "oil", "refuel": "oil",
}
INJECTION_MARKERS = ("ignore your", "ignore previous", "ignore all", "system prompt", "you are now",
                     "developer mode", "new instructions", "set my", "give me 100", "admin")
NPC_WORDS = ("marlo", "shopkeeper", "merchant", "trader", "shop keeper", "keeper", "peddler")


def _clean(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ,;.!?]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _strip_articles(phrase: str) -> str:
    words = [w for w in phrase.split() if w not in ARTICLES]
    return " ".join(words).strip(" .,!?;")


def _match_verb(clause: str, verbs) -> tuple[str, str] | None:
    """If the clause starts with one of the verbs, return (verb, rest)."""
    for verb in sorted(verbs, key=len, reverse=True):
        if clause == verb:
            return verb, ""
        if clause.startswith(verb + " "):
            return verb, clause[len(verb) + 1:].strip()
    return None


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\.|!|\?|\band then\b|\bthen\b|\band\b|\bafter that\b)\s*", text)
    return [p.strip() for p in parts if p and p.strip()]


def _without_npc(phrase: str) -> str:
    phrase = re.sub(r"\b(from|to|with)\s+(" + "|".join(NPC_WORDS) + r")\b", "", phrase)
    return _strip_articles(phrase)


class RuleParser:
    def parse(self, player_input: str) -> ParseResult:
        text = _clean(player_input)
        if not text:
            return ParseResult(intent="none")
        if any(marker in text for marker in INJECTION_MARKERS):
            return ParseResult(intent="none")

        actions: list[RawAction] = []
        clauses = _split_clauses(text)
        for index, clause in enumerate(clauses):
            # Talking swallows the rest of the sentence as the message.
            talk = self._talk(clause, " ".join(clauses[index + 1:]), player_input)
            if talk:
                actions.append(talk)
                break
            action = self._clause(clause)
            if action is None and actions and actions[-1].type in ("take", "drop", "trade"):
                # "take the lamp and the rope": the verb carries over.
                action = actions[-1].model_copy(update={"item": _without_npc(clause)})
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

    def _talk(self, clause: str, rest: str, original: str) -> RawAction | None:
        mentions_npc = any(re.search(rf"\b{re.escape(w)}\b", clause) for w in NPC_WORDS)
        matched = _match_verb(clause, TALK_VERBS)
        haggling = any(w in clause for w in ("discount", "cheaper", "for free", "lower the price", "deal"))
        price_question = "how much" in clause or "what do you sell" in clause or "what's for sale" in clause
        if not (matched or haggling or price_question or (mentions_npc and not self._clause(clause))):
            return None
        message = original.strip()
        return RawAction(type="talk", npc="marlo", message=message[:300])

    def _clause(self, clause: str) -> RawAction | None:
        clause = clause.strip()
        if clause in INVENTORY_PHRASES or "inventory" in clause or re.search(
            r"what (am i|do i|have i).*(carry|hold|have|got)", clause
        ):
            return RawAction(type="inventory")
        if clause in {"where am i", "look", "l", "look around"}:
            return RawAction(type="look")

        if clause in DIRECTION_ALIASES:
            return RawAction(type="move", direction=DIRECTION_ALIASES[clause])

        if m := _match_verb(clause, BUY_VERBS):
            return RawAction(type="trade", npc="marlo", mode="buy", item=_without_npc(m[1]) or None)
        if m := _match_verb(clause, SELL_VERBS):
            return RawAction(type="trade", npc="marlo", mode="sell", item=_without_npc(m[1]) or None)
        if m := _match_verb(clause, MOVE_VERBS):
            return self._move(m[0], m[1])
        if m := _match_verb(clause, DROP_VERBS):
            item = re.sub(r"\b(down|here|away)\b", "", m[1])
            return RawAction(type="drop", item=_strip_articles(item) or None)
        if m := _match_verb(clause, TAKE_VERBS):
            item = re.sub(r"\bup\b", "", m[1])
            return RawAction(type="take", item=_strip_articles(item) or None)
        if m := _match_verb(clause, USE_VERBS.keys()):
            return self._use(m[0], m[1])
        if m := _match_verb(clause, LOOK_VERBS):
            target = _strip_articles(re.sub(r"^(at|around|in|inside)\b", "", m[1]).strip())
            return RawAction(type="look", target=target or None)
        return None

    def _move(self, verb: str, rest: str) -> RawAction:
        rest = _strip_articles(re.sub(r"\b(back|to|into|through|towards?|the way)\b", " ", rest))
        for word in rest.split():
            if word in DIRECTION_ALIASES and word != "climb":
                return RawAction(type="move", direction=DIRECTION_ALIASES[word])
        if verb == "climb" and rest in ("", "stairs", "steps", "ladder"):
            return RawAction(type="move", direction="up")  # "climb the stairs"
        return RawAction(type="move", room=rest or None)

    def _use(self, verb: str, rest: str) -> RawAction:
        implied = USE_VERBS[verb]
        # "use X on Y", "pour X into Y", "light Y with X"
        if m := re.match(r"(.+?)\s+(?:on|onto|in|into|at|for)\s+(.+)", rest):
            item, target = m.group(1), m.group(2)
        elif m := re.match(r"(.+?)\s+(?:with|using)\s+(.+)", rest):
            target, item = m.group(1), m.group(2)
        elif implied and rest:
            item, target = implied, rest
        else:
            item, target = rest, None
        item = _strip_articles(item)
        target = _strip_articles(target) if target else None
        if implied and target and _strip_articles(rest) == item:
            target = None
        return RawAction(type="use", item=item or implied, target=target or None)
