"""The game service: runs one turn from player text to saved state.

    player text
      -> parse        model call 1 (or the rule parser in mock mode / as fallback)
      -> resolve      code: player's words -> world IDs, ambiguity -> question
      -> rule engine  code: validate and apply each action, stop at first failure
      -> invariants   code: re-check every rule on the new state
      -> narrate      model call 2 (or templates), checked against the facts
      -> save         state + history in one transaction, then the turn log

Nothing is saved until the very end, so a model timeout at any step leaves the
game exactly as it was (NFR-4).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.config import Settings
from app.engine.invariants import check_transition
from app.engine.rules import RuleEngine
from app.engine.state import GameState, PendingClarification
from app.engine.world import World
from app.hints import HintFinder
from app.llm.client import LLMClient, LLMError, LLMUnavailable
from app.llm.context import previous_turn_summary, scene_summary
from app.llm.narrator import (
    ModelNarrator,
    NarrationInput,
    TemplateNarrator,
    check_narration,
    complete_narration,
)
from app.llm.parser import ModelParser, build_user_message
from app.llm.rule_parser import RuleParser
from app.llm.schema import ParseResult
from app.resolver import Resolver
from app.store import Store
from app.turnlog import TurnLog

log = logging.getLogger("game")

MAX_INPUT_CHARS = 500
HELP_WORDS = {"help", "commands", "?", "what can i do", "how do i play"}
HINT_WORDS = {"hint", "hints", "give me a hint", "i'm stuck", "im stuck", "stuck", "clue"}


class SessionNotFound(Exception):
    pass


class Game:
    def __init__(self, settings: Settings, world: World, store: Store, client: LLMClient | None = None):
        self.settings = settings
        self.world = world
        self.store = store
        self.engine = RuleEngine(world)
        self.resolver = Resolver(world)
        self.rule_parser = RuleParser(world)
        self.templates = TemplateNarrator()
        self.hints = HintFinder(world)
        self.turn_log = TurnLog(settings.turn_log_path)
        self.client = client
        self.model_parser = ModelParser(client, world) if client else None
        self.model_narrator = ModelNarrator(client) if client else None
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def mock(self) -> bool:
        return self.model_parser is None

    # ------------------------------------------------------------- sessions

    def new_game(self, session_id: str) -> dict[str, Any]:
        state = self.engine.new_game()
        self.store.new_game(session_id, state)
        return state.public().model_dump()

    def get_state(self, session_id: str) -> GameState:
        state = self.store.get_game(session_id)
        if state is None:
            raise SessionNotFound(session_id)
        return state

    def _lock(self, session_id: str) -> asyncio.Lock:
        # One turn at a time per session, so two quick requests can't race.
        return self._locks.setdefault(session_id, asyncio.Lock())

    # ----------------------------------------------------------------- turn

    async def turn(self, session_id: str, player_input: str) -> dict[str, Any]:
        async with self._lock(session_id):
            return await self._turn(session_id, player_input)

    async def _turn(self, session_id: str, player_input: str) -> dict[str, Any]:
        started = time.monotonic()
        deadline = started + self.settings.turn_timeout_s
        state = self.get_state(session_id)
        text = " ".join(player_input.split())[:MAX_INPUT_CHARS]
        trace: dict[str, Any] = {
            "input": player_input,
            "mode": "mock" if self.mock else "model",
            "model": None if self.mock else self.settings.llm_model,
            "timings_ms": {},
        }

        # Turns that need no model call at all.
        if state.status != "playing":
            ended = "won" if state.status == "won" else "lost"
            return self._finish(session_id, state, state, text, trace, [],
                                f"The game is over: you {ended}. Start a new game to play again.",
                                started, record=True, advance=False)
        if not text:
            return self._finish(session_id, state, state, text, trace, [],
                                "The wind howls outside. What would you like to do?", started)
        lowered = text.lower().strip(" .!?")
        if lowered in HELP_WORDS:
            return self._finish(session_id, state, state, text, trace, [], self._help_text(), started)
        if lowered in HINT_WORDS:
            t0 = time.perf_counter()
            hint = await asyncio.to_thread(self.hints.hint, state)
            trace["timings_ms"]["hint"] = round((time.perf_counter() - t0) * 1000, 1)
            return self._finish(session_id, state, state, text, trace, [], hint, started)

        # 1. Understand the input.
        parse, source = await self._understand(session_id, state, text, deadline, trace)
        trace["parse_source"] = source
        trace["parsed"] = parse.model_dump(exclude_none=True)

        if parse.intent == "clarify":
            question = parse.question or "What would you like to do?"
            pending = PendingClarification(question=question, original_input=text)
            return self._clarify(session_id, state, text, trace, pending, started)
        if parse.intent == "none" or not parse.actions:
            return self._finish(session_id, state, state, text, trace, [],
                                f"Nothing happens. {self.world.story.idle} "
                                f"(Try something like \"{self.world.story.examples[0]}\".)", started)

        # 2. Resolve the player's words to world IDs.
        resolution = self.resolver.resolve(parse.actions, state, player_input=text,
                                           model_input=text if source == "model" else None)
        trace["resolved"] = [a.model_dump() for a in resolution.actions]
        if resolution.notes:
            trace["resolver_notes"] = resolution.notes
        if resolution.clarification:
            resolution.clarification.original_input = text
            return self._clarify(session_id, state, text, trace, resolution.clarification, started)

        # 3. Validate and apply, entirely in code.
        t0 = time.perf_counter()
        before = state.model_copy(deep=True)
        before.pending = None
        outcome = self.engine.run(before, resolution.actions)
        new_state = outcome.state
        problems = check_transition(self.world, before, new_state,
                                    [r.action.type for r in outcome.results if r.valid])
        trace["timings_ms"]["engine"] = round((time.perf_counter() - t0) * 1000, 2)
        trace["validation"] = [
            {"action": r.action.describe(), "valid": r.valid, "reason": r.reason, "message": r.message}
            for r in outcome.results
        ]
        if problems:
            # Should be impossible (the engine is tested against these checks),
            # but if it ever happens the turn is refused, never saved.
            log.error("invariant violation, turn refused: %s", problems)
            trace["invariant_violations"] = problems
            return self._finish(session_id, state, state, text, trace, [],
                                "Something holds you back, and nothing changes.", started)

        # 4. Narrate what actually happened.
        narration = await self._narrate(NarrationInput(self.world, before, new_state, outcome.results),
                                        deadline, trace)
        actions = [r.api_view() for r in outcome.results]
        return self._finish(session_id, state, new_state, text, trace, actions, narration, started)

    # -------------------------------------------------------------- steps

    async def _understand(self, session_id: str, state: GameState, text: str, deadline: float,
                          trace: dict) -> tuple[ParseResult, str]:
        # An answer to last turn's question ("the brass one") is resolved in code.
        if state.pending:
            raw = self.resolver.answer_clarification(state.pending, text)
            if raw:
                return ParseResult(intent="act", actions=raw), "clarification_answer"

        if self.mock:
            return self.rule_parser.parse(text), "rules"

        pending_text = None
        if state.pending:
            pending_text = (f'Last turn the player typed "{state.pending.original_input}" and the game asked: '
                            f'"{state.pending.question}". This input may be the answer.')
        recent = self.store.history(session_id, limit=1)
        user_message = build_user_message(
            scene_summary(self.world, state), previous_turn_summary(recent[-1] if recent else None),
            pending_text, text,
        )
        trace["parser_prompt"] = user_message
        t0 = time.perf_counter()
        try:
            result = await self.model_parser.parse(user_message, deadline, self.settings.llm_timeout_s)
        except LLMUnavailable:
            raise
        except LLMError as exc:
            trace["parser_error"] = str(exc)
            result = None
        trace["timings_ms"]["parse"] = round((time.perf_counter() - t0) * 1000, 1)
        if result is not None:
            trace["parser_attempts"] = [vars(a) for a in result.attempts]
            if result.ok:
                return self._cross_check(result.result, state, text, trace)
        # The model's reply was invalid twice: the rule parser takes over.
        return self.rule_parser.parse(text), "rules_fallback"

    def _cross_check(self, model: ParseResult, state: GameState, text: str,
                     trace: dict) -> tuple[ParseResult, str]:
        """Use the rule parser to recover what the model missed, never to overrule it.

        The first real eval showed the model's mistakes were mostly omissions:
        no action for "walk east" or "u", or only the first step of "go up,
        north and east". The rule parser is reliable on such plain commands.
        It's used only when the model found nothing it understood, or when it
        found the same actions plus more. A disagreement about what an action
        *is* always goes to the model.
        """
        rules = self.rule_parser.parse(text)
        if rules.intent != "act" or not rules.actions:
            return model, "model"
        if model.intent != "act" or not model.actions:
            trace["cross_check"] = "model found no action; the rule parser did"
            return rules, "rules_recovered"
        if len(rules.actions) <= len(model.actions):
            return model, "model"
        mine = self.resolver.resolve(model.actions, state, model_input=text, player_input=text)
        theirs = self.resolver.resolve(rules.actions, state, player_input=text)
        if mine.clarification or theirs.clarification:
            return model, "model"

        def key(action):
            args = {k: v for k, v in action.args.items() if k != "message"}
            return action.type, tuple(sorted(args.items()))

        if [key(a) for a in mine.actions] == [key(a) for a in theirs.actions[:len(mine.actions)]]:
            trace["cross_check"] = (f"model found {len(mine.actions)} action(s); the rule parser found "
                                    f"the same plus {len(theirs.actions) - len(mine.actions)} more")
            return rules, "rules_extended"
        return model, "model"

    async def _narrate(self, data: NarrationInput, deadline: float, trace: dict) -> str:
        template = self.templates.narrate(data)
        if self.mock:
            trace["narration_source"] = "template"
            return template
        if any(not r.valid for r in data.results):
            # The first real eval showed qwen3:4b invents events when an action
            # fails ("walk east" with no exit became "you lift the lamp"). A
            # refusal must be exactly right, so the engine's sentences tell it.
            trace["narration_source"] = "template_for_rejected_action"
            return template
        remaining = deadline - time.monotonic()
        if remaining < 1.0:
            raise LLMUnavailable("turn time budget used up before narration")
        t0 = time.perf_counter()
        try:
            raw, text, thinking_chars = await self.model_narrator.narrate(
                data, min(self.settings.llm_timeout_s, remaining))
        except LLMUnavailable:
            raise
        except LLMError as exc:
            trace["narrator_error"] = str(exc)
            trace["narration_source"] = "template_fallback"
            return template
        finally:
            trace["timings_ms"]["narrate"] = round((time.perf_counter() - t0) * 1000, 1)
        trace["narrator_raw"] = raw
        trace["narrator_thinking_chars"] = thinking_chars
        problem = check_narration(text, data)
        if problem:
            trace["narration_rejected"] = problem
            trace["narration_source"] = "template_fallback"
            return template
        trace["narration_source"] = "model"
        text, added = complete_narration(text, data)
        if added:
            trace["narration_completed_with"] = added
        return text

    # ------------------------------------------------------------- results

    def _clarify(self, session_id: str, state: GameState, text: str, trace: dict,
                 pending: PendingClarification, started: float) -> dict[str, Any]:
        new_state = state.model_copy(deep=True)
        new_state.pending = pending
        return self._finish(session_id, state, new_state, text, trace, [], pending.question, started,
                            clarification=True)

    def _finish(self, session_id: str, before: GameState, after: GameState, text: str, trace: dict,
                actions: list[dict], narration: str, started: float, *, clarification: bool = False,
                record: bool = True, advance: bool = True) -> dict[str, Any]:
        if advance:
            after = after.model_copy(deep=True)
            after.turn = before.turn + 1
            if not clarification:
                after.pending = None
        response = {
            "narration": narration,
            "actions": actions,
            "needs_clarification": clarification,
            "state": after.public().model_dump(),
        }
        trace["timings_ms"]["total"] = round((time.monotonic() - started) * 1000, 1)
        if record:
            turn_id = self.store.record_turn(session_id, after, text, response, trace)
            self.turn_log.write({"session_id": session_id, "turn_id": turn_id, "turn": after.turn,
                                 "response": response, "trace": trace})
        return response

    def _help_text(self) -> str:
        examples = ", ".join(f'"{e}"' for e in self.world.story.examples)
        return (f"Type what you want to do in your own words, for example {examples}. You can do several "
                f"things at once, talk to {self.world.shopkeeper.name}, buy and sell. "
                "Type \"hint\" if you're stuck.")
