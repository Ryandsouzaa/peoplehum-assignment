"""Game state: everything that can change during play.

The full state tracks where every item is (rooms, inventory, the shop's stock,
consumed), so conservation (R3) can be checked at any time. The API only
exposes the six fields in `PublicState`, exactly as section 8 of the brief
specifies.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.engine.world import World

Status = Literal["playing", "won", "lost"]


class PublicState(BaseModel):
    """The state shape returned by /api/new and /api/turn."""

    room: str
    inventory: list[str]
    health: int
    coins: int
    flags: dict[str, bool]
    status: Status


class PendingClarification(BaseModel):
    """A question the game asked last turn and is waiting on (R8.3)."""

    question: str
    original_input: str = ""
    # The parsed actions from the unclear command, so an answer like "the
    # brass one" can fill the open slot and run the whole command.
    raw_actions: list[dict] = Field(default_factory=list)
    index: int = 0
    action_type: str = ""
    slot: str = ""
    candidates: list[str] = Field(default_factory=list)


class GameState(BaseModel):
    room: str
    inventory: list[str]
    health: int
    coins: int
    flags: dict[str, bool] = Field(default_factory=dict)
    status: Status = "playing"

    # Where every item that isn't carried currently is.
    room_items: dict[str, list[str]]
    shop_stock: dict[str, int]
    consumed: list[str] = Field(default_factory=list)

    # Bookkeeping that helps the parser and narrator; not game rules.
    turn: int = 0
    visited: list[str] = Field(default_factory=list)
    last_item: str | None = None
    pending: PendingClarification | None = None

    @classmethod
    def new(cls, world: World) -> "GameState":
        return cls(
            room=world.start.room,
            inventory=list(world.start.inventory),
            health=world.start.health,
            coins=world.start.coins,
            room_items={room_id: list(room.items) for room_id, room in world.rooms.items()},
            shop_stock=dict(world.shopkeeper.stock),
            visited=[world.start.room],
        )

    def public(self) -> PublicState:
        return PublicState(
            room=self.room,
            inventory=list(self.inventory),
            health=self.health,
            coins=self.coins,
            flags={k: v for k, v in self.flags.items() if v},
            status=self.status,
        )

    def copy_deep(self) -> "GameState":
        return self.model_copy(deep=True)

    def items_here(self) -> list[str]:
        return list(self.room_items.get(self.room, []))
