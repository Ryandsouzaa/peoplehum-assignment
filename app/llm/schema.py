"""The parser's output schema, shared by the model parser and the rule parser.

The model fills a deliberately flat structure (one object per action, every
argument a plain optional string) because small models get flat JSON right far
more often than nested or tagged unions. Code then validates it, resolves the
player's words to world IDs and builds proper `Action`s.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.engine.actions import ACTION_TYPES

MAX_ACTIONS_PER_TURN = 6

# The order matters. Servers that constrain output to a JSON schema (Ollama,
# llama.cpp) force properties to appear in this order, and an optional field
# that's skipped can't be written later. With "item" listed before "npc", the
# model wrote {"type": "trade", "npc": "marlo", ...} and could then never add
# the item: every buy and sell in the first real eval lost it. This order
# matches how each action reads naturally and the prompt's examples.
ARG_FIELDS = ("direction", "room", "npc", "item", "target", "mode", "message")


class RawAction(BaseModel):
    """One action as the parser understood it, before IDs are resolved."""

    type: Literal["move", "take", "drop", "use", "talk", "trade", "look", "inventory"]
    direction: str | None = None
    room: str | None = None
    item: str | None = None
    target: str | None = None
    npc: str | None = None
    message: str | None = None
    mode: str | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _lower_type(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator(*ARG_FIELDS, mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    def args(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in ARG_FIELDS if getattr(self, name)}


class ParseResult(BaseModel):
    """What the player's input means.

    intent:
      act      - one or more actions to run
      clarify  - the input is unclear; `question` asks the player what they meant
      none     - not a game command (chit-chat, out-of-game requests)
    """

    intent: Literal["act", "clarify", "none"] = "act"
    actions: list[RawAction] = Field(default_factory=list, max_length=MAX_ACTIONS_PER_TURN)
    question: str | None = None

    @field_validator("actions", mode="before")
    @classmethod
    def _cap_actions(cls, value):
        # A runaway model can't make the engine run 50 actions in one turn.
        if isinstance(value, list):
            return value[:MAX_ACTIONS_PER_TURN]
        return value


# JSON Schema sent to the model server as response_format, so servers that
# support constrained decoding (Ollama, llama.cpp) can only emit this shape.
PARSE_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["act", "clarify", "none"]},
        "actions": {
            "type": "array",
            "maxItems": MAX_ACTIONS_PER_TURN,
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(ACTION_TYPES)},
                    **{name: {"type": "string"} for name in ARG_FIELDS},
                },
                "required": ["type"],
            },
        },
        "question": {"type": "string"},
    },
    "required": ["intent", "actions"],
}
