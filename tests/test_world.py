"""Tests for loading and validating world.yaml (FR-1)."""

from __future__ import annotations

import copy

import pytest
import yaml

from app.config import PROJECT_ROOT
from app.engine.world import WorldError, load_world

RAW = yaml.safe_load((PROJECT_ROOT / "world.yaml").read_text(encoding="utf-8"))


def write_world(tmp_path, data):
    path = tmp_path / "world.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_world_matches_brief_sizes(world):
    assert len(world.rooms) == 8
    assert len(world.items) == 12
    assert sum(len(room.locked) for room in world.rooms.values()) == 2
    assert world.shopkeeper.id == "marlo"


def test_start_state(world):
    assert world.start.room == "cellar"
    assert (world.start.health, world.start.coins) == (10, 5)


def test_missing_file(tmp_path):
    with pytest.raises(WorldError, match="not found"):
        load_world(tmp_path / "nope.yaml")


def test_invalid_yaml(tmp_path):
    path = tmp_path / "world.yaml"
    path.write_text("rooms: [unclosed", encoding="utf-8")
    with pytest.raises(WorldError, match="not valid YAML"):
        load_world(path)


def test_exit_to_unknown_room_is_rejected(tmp_path):
    data = copy.deepcopy(RAW)
    data["rooms"]["cellar"]["exits"]["north"] = "attic"
    with pytest.raises(WorldError, match="unknown room 'attic'"):
        load_world(write_world(tmp_path, data))


def test_item_placed_twice_is_rejected(tmp_path):
    data = copy.deepcopy(RAW)
    data["rooms"]["kitchen"]["items"].append("rope")
    with pytest.raises(WorldError, match="'rope' is placed 2 times"):
        load_world(write_world(tmp_path, data))


def test_undeclared_flag_is_rejected(tmp_path):
    data = copy.deepcopy(RAW)
    data["items"]["matches"]["uses"][0]["sets_flags"] = ["mystery"]
    with pytest.raises(WorldError, match="flag 'mystery'"):
        load_world(write_world(tmp_path, data))


def test_lock_shorthand_from_brief(tmp_path):
    """The brief's excerpt writes locks as `locked: { up: iron_key }`."""
    data = copy.deepcopy(RAW)
    data["rooms"]["hall"]["locked"] = {"up": "iron_key"}
    data["flags"]["hall_up_unlocked"] = "Shorthand lock flag."
    world = load_world(write_world(tmp_path, data))
    lock = world.rooms["hall"].locked["up"]
    assert (lock.key, lock.flag) == ("iron_key", "hall_up_unlocked")


def test_changing_prices_needs_no_code_change(tmp_path):
    from app.engine.actions import Action
    from app.engine.rules import RuleEngine

    data = copy.deepcopy(RAW)
    data["shopkeeper"]["stock"]["matches"] = 5
    engine = RuleEngine(load_world(write_world(tmp_path, data)))
    state = engine.new_game()
    state.room = "shop"
    outcome = engine.apply(state, Action(type="trade", args={"npc": "marlo", "item": "matches", "mode": "buy"}))
    assert outcome.state.coins == 0
