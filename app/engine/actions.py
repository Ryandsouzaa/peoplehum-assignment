"""The action set (brief section 5) and the result of running one action.

An `Action` is what the parser hands to the engine: a type plus arguments that
already use world IDs ("iron_key", "marlo", "north"). The engine validates and
applies it, returning an `ActionResult`.
"""

from __future__ import annotations

from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

ActionType = Literal["move", "take", "drop", "use", "talk", "trade", "look", "inventory"]
ACTION_TYPES: tuple[str, ...] = get_args(ActionType)

# Which arguments each action accepts. The first group is required.
ACTION_ARGS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "move": ((), ("direction", "room")),  # one of the two is required
    "take": (("item",), ()),
    "drop": (("item",), ()),
    "use": (("item",), ("target",)),
    "talk": (("npc",), ("message",)),
    "trade": (("npc", "item", "mode"), ()),
    "look": ((), ("target",)),
    "inventory": ((), ()),
}


class Action(BaseModel):
    type: ActionType
    args: dict[str, str] = Field(default_factory=dict)

    def describe(self) -> str:
        """Short human-readable form, used in logs and the debug panel."""
        args = " ".join(f"{k}={v}" for k, v in self.args.items())
        return f"{self.type}({args})"


class ActionResult(BaseModel):
    action: Action
    valid: bool
    reason: str | None = None
    # A plain, true sentence about what happened. The template narrator uses
    # it directly, and the model narrator must stay consistent with it.
    message: str = ""
    # Structured details (health change, coins paid, flags set...) for the
    # narrator and the debug panel.
    events: list[dict[str, Any]] = Field(default_factory=list)

    def api_view(self) -> dict[str, Any]:
        """The action entry in the /api/turn response (brief section 8)."""
        return {
            "type": self.action.type,
            "args": dict(self.action.args),
            "valid": self.valid,
            "reason": None if self.valid else self.reason,
        }
