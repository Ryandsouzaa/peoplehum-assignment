"""SQLite persistence: state survives a restart, saves and loads work (FR-2, FR-12)."""

from __future__ import annotations

from app.store import Store


def test_state_survives_reopening_the_database(tmp_path, engine):
    db = tmp_path / "game.db"
    store = Store(db)
    state = engine.new_game()
    store.new_game("g1", state)
    state.coins = 3
    state.turn = 1
    store.record_turn("g1", state, "buy something", {"narration": "x"}, {"trace": 1})
    store.close()

    reopened = Store(db)  # simulates an app restart
    assert reopened.get_game("g1").coins == 3
    assert reopened.history("g1")[0]["input"] == "buy something"


def test_unknown_session(tmp_path):
    assert Store(tmp_path / "g.db").get_game("nope") is None


def test_new_game_replaces_state_and_history(tmp_path, engine):
    store = Store(tmp_path / "g.db")
    state = engine.new_game()
    store.new_game("g1", state)
    changed = state.model_copy(update={"coins": 0})
    store.record_turn("g1", changed, "x", {}, {})
    store.new_game("g1", engine.new_game())
    assert store.get_game("g1").coins == 5
    assert store.history("g1") == []


def test_save_and_load_roll_back_state_and_history(tmp_path, engine):
    store = Store(tmp_path / "g.db")
    state = engine.new_game()
    store.new_game("g1", state)
    store.record_turn("g1", state.model_copy(update={"turn": 1}), "first", {}, {})
    assert store.save("g1", "slot1") is not None

    store.record_turn("g1", state.model_copy(update={"turn": 2, "coins": 1}), "second", {}, {})
    loaded = store.load("g1", "slot1")
    assert loaded.coins == 5
    assert store.get_game("g1").coins == 5
    assert [t["input"] for t in store.history("g1")] == ["first"]
    assert store.list_saves("g1")[0]["slot"] == "slot1"


def test_save_unknown_session_and_missing_slot(tmp_path, engine):
    store = Store(tmp_path / "g.db")
    assert store.save("nope", "slot") is None
    store.new_game("g1", engine.new_game())
    assert store.load("g1", "missing") is None
