"""Load and validate world.yaml.

The world is read once at startup into typed, immutable-by-convention models.
Loading fails fast with a clear message if the file is inconsistent (an exit
to a room that doesn't exist, an item placed twice, and so on), so a broken
world can never reach a player.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Canonical directions. Anything a player says is normalised to one of these.
DIRECTIONS = ("north", "south", "east", "west", "up", "down")


class WorldError(ValueError):
    """Raised when world.yaml is missing, malformed or inconsistent."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Lock(_Model):
    key: str
    flag: str


class RoomEffect(_Model):
    """A health change applied every time the player enters a room (R1.3)."""

    health: int = 0
    unless_carrying: str | None = None
    message: str = ""
    safe_message: str = ""


class Room(_Model):
    id: str
    name: str
    description: str = ""
    exits: dict[str, str] = Field(default_factory=dict)
    locked: dict[str, Lock] = Field(default_factory=dict)
    items: list[str] = Field(default_factory=list)
    on_enter: RoomEffect | None = None

    @field_validator("locked", mode="before")
    @classmethod
    def _expand_lock_shorthand(cls, value, info):
        # Accept the brief's short form `locked: { up: iron_key }` as well as
        # `locked: { up: { key: iron_key, flag: ... } }`.
        if not isinstance(value, dict):
            return value
        room_id = info.data.get("id", "room")
        expanded = {}
        for direction, lock in value.items():
            if isinstance(lock, str):
                lock = {"key": lock, "flag": f"{room_id}_{direction}_unlocked"}
            expanded[direction] = lock
        return expanded


class ItemUse(_Model):
    """One thing `use <item> [on <target>]` can do (R7)."""

    target: str | None = None
    requires_room: str | None = None
    requires_flags: list[str] = Field(default_factory=list)
    sets_flags: list[str] = Field(default_factory=list)
    health: int = 0
    consumes: bool = False
    message: str = ""
    fail_reason: str = "missing_prerequisite"
    fail_message: str = ""


class Item(_Model):
    id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    # Verbs that imply this item when the player names only a target
    # ("light the beacon" -> the matches).
    implied_by: list[str] = Field(default_factory=list)
    description: str = ""
    portable: bool = True
    value: int = 0
    sellable: bool = True
    uses: list[ItemUse] = Field(default_factory=list)

    @property
    def names(self) -> set[str]:
        """Every lower-case phrase that can refer to this item."""
        return {self.id.lower(), self.id.replace("_", " ").lower(), self.name.lower()} | {
            a.lower() for a in self.aliases
        }


class Topic(_Model):
    words: list[str]
    reply: str


class ShopkeeperLines(_Model):
    """What the shopkeeper says in template narration."""

    greeting: str = "Welcome! Ask me what I'm selling."
    haggle: str = "My prices are fixed, friend."
    wares: str = "I'm selling {wares}."
    no_wares: str = "I've nothing left to sell."
    topics: list[Topic] = Field(default_factory=list)


class Shopkeeper(_Model):
    id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    room: str
    personality: str = ""
    stock: dict[str, int] = Field(default_factory=dict)
    buys_at: str = "half price, rounded down"
    lines: ShopkeeperLines = ShopkeeperLines()

    @property
    def names(self) -> set[str]:
        return {self.id.lower(), self.name.lower()} | {a.lower() for a in self.aliases}

    def buy_price(self, item: Item) -> int:
        """What the shopkeeper pays for an item: half its value, rounded down (R6.3)."""
        return item.value // 2


class Progress(_Model):
    none: str = "Nothing done yet."
    some: str = "{done} of {total} steps done."
    won: str = "All done."


class Story(_Model):
    """Text the player reads that isn't a room or an item."""

    title: str = "Text Adventure"
    intro: str = ""
    setting: str = ""
    examples: list[str] = Field(default_factory=lambda: ["look around", "what am I carrying?"])
    idle: str = "Nothing happens."
    progress: Progress = Progress()


class StartState(_Model):
    room: str
    health: int
    coins: int
    inventory: list[str] = Field(default_factory=list)


class Limits(_Model):
    max_inventory: int = 5
    max_health: int = 10


class WinCondition(_Model):
    room: str
    requires: dict[str, str] = Field(default_factory=dict)
    title: str = "You won"
    message: str = "You have won."

    @property
    def required_flags(self) -> list[str]:
        flag = self.requires.get("flag")
        return [flag] if flag else []


class LossInfo(_Model):
    title: str = "You lost"
    message: str = "You have lost."


class World(_Model):
    story: Story = Story()
    start: StartState
    limits: Limits = Limits()
    flags: dict[str, str] = Field(default_factory=dict)
    rooms: dict[str, Room]
    items: dict[str, Item]
    shopkeeper: Shopkeeper
    win: WinCondition
    loss: LossInfo = LossInfo()

    @model_validator(mode="before")
    @classmethod
    def _inject_ids(cls, data):
        # YAML keys are the IDs; copy them into each object for convenience.
        if isinstance(data, dict):
            for section in ("rooms", "items"):
                entries = data.get(section) or {}
                data[section] = {
                    key: {"id": key, **(value or {})} for key, value in entries.items()
                }
        return data

    @model_validator(mode="after")
    def _check_consistency(self) -> "World":
        problems: list[str] = []
        rooms, items = self.rooms, self.items

        def need_room(room_id: str, where: str) -> None:
            if room_id not in rooms:
                problems.append(f"{where}: unknown room '{room_id}'")

        def need_item(item_id: str, where: str) -> None:
            if item_id not in items:
                problems.append(f"{where}: unknown item '{item_id}'")

        def need_flag(flag: str, where: str) -> None:
            if flag not in self.flags:
                problems.append(f"{where}: flag '{flag}' is not declared under flags")

        for room in rooms.values():
            for direction, target in room.exits.items():
                if direction not in DIRECTIONS:
                    problems.append(f"room {room.id}: unknown direction '{direction}'")
                need_room(target, f"room {room.id} exit {direction}")
            for direction, lock in room.locked.items():
                if direction not in room.exits:
                    problems.append(f"room {room.id}: lock on missing exit '{direction}'")
                need_item(lock.key, f"room {room.id} lock")
                need_flag(lock.flag, f"room {room.id} lock")
            for item_id in room.items:
                need_item(item_id, f"room {room.id}")
            if room.on_enter and room.on_enter.unless_carrying:
                need_item(room.on_enter.unless_carrying, f"room {room.id} on_enter")

        for item in items.values():
            for use in item.uses:
                if use.target:
                    need_item(use.target, f"item {item.id} use target")
                if use.requires_room:
                    need_room(use.requires_room, f"item {item.id} use")
                for flag in use.requires_flags + use.sets_flags:
                    need_flag(flag, f"item {item.id} use")

        need_room(self.start.room, "start")
        need_room(self.shopkeeper.room, "shopkeeper")
        need_room(self.win.room, "win")
        for flag in self.win.required_flags:
            need_flag(flag, "win")
        for item_id in self.shopkeeper.stock:
            need_item(item_id, "shopkeeper stock")
        for item_id in self.start.inventory:
            need_item(item_id, "start inventory")

        # R3.1: every item starts in exactly one place.
        placements: dict[str, int] = {item_id: 0 for item_id in items}
        for room in rooms.values():
            for item_id in room.items:
                placements[item_id] = placements.get(item_id, 0) + 1
        for item_id in list(self.shopkeeper.stock) + list(self.start.inventory):
            placements[item_id] = placements.get(item_id, 0) + 1
        for item_id, count in placements.items():
            if count != 1:
                problems.append(f"item '{item_id}' is placed {count} times (must be exactly 1)")

        if problems:
            raise WorldError("world.yaml is inconsistent:\n  " + "\n  ".join(problems))
        return self

    # Lookups used throughout the engine.
    def room(self, room_id: str) -> Room:
        return self.rooms[room_id]

    def item(self, item_id: str) -> Item:
        return self.items[item_id]


def load_world(path: Path | str) -> World:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise WorldError(f"world file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise WorldError(f"world file is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise WorldError("world file must contain a mapping at the top level")
    try:
        return World.model_validate(raw)
    except WorldError:
        raise
    except ValueError as exc:  # pydantic.ValidationError subclasses ValueError
        raise WorldError(f"world file has invalid structure:\n{exc}") from exc
