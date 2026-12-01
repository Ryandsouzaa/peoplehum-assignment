"""Shared word lists for turning player wording into canonical values."""

from __future__ import annotations

DIRECTION_ALIASES: dict[str, str] = {
    "n": "north", "north": "north", "northward": "north", "northwards": "north",
    "s": "south", "south": "south", "southward": "south", "southwards": "south",
    "e": "east", "east": "east", "eastward": "east", "eastwards": "east",
    "w": "west", "west": "west", "westward": "west", "westwards": "west",
    "u": "up", "up": "up", "upstairs": "up", "upward": "up", "upwards": "up",
    "climb": "up", "ascend": "up",
    "d": "down", "down": "down", "downstairs": "down", "downward": "down",
    "downwards": "down", "descend": "down",
}

# Words a player might use for "the door" when using a key.
DOOR_WORDS = {"door", "lock", "hatch", "gate", "keyhole", "trapdoor"}


def is_door_phrase(phrase: str) -> bool:
    """'door', 'the iron door', 'copper hatch': the last word names a door."""
    words = phrase.strip().lower().split()
    return bool(words) and words[-1] in DOOR_WORDS

# Words that mean "the room itself" for look.
ROOM_WORDS = {"around", "room", "here", "surroundings", "area", "place"}


def normalize_direction(word: str | None) -> str | None:
    if not word:
        return None
    return DIRECTION_ALIASES.get(word.strip().lower())


def article(name: str) -> str:
    """'an oil lamp', 'a rope', 'matches' (plural nouns take no article)."""
    if name.endswith("s") and not name.endswith("ss"):
        return name
    return ("an " if name[0].lower() in "aeiou" else "a ") + name


def join_names(names: list[str]) -> str:
    if not names:
        return "nothing"
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def the_place(name: str) -> str:
    """'the Great Hall', but 'Marlo's Curio Nook' (a possessive name takes no article)."""
    return name if "'s " in name else f"the {name}"
