"""Time the model server with the game's real prompts, to diagnose slow turns.

    .venv\\Scripts\\python.exe scripts\\check_model.py      (Windows)
    .venv/bin/python scripts/check_model.py                (macOS / Linux)

First it tries each known way of switching off Qwen3's thinking with a tiny
prompt, then runs the game's own parser and narrator code on a real command. For each call
it prints how long it took, tokens in and out, and whether the model spent
tokens "thinking". Add --quick to skip the slow real-prompt calls. It uses
the game's settings (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.engine.rules import RuleEngine  # noqa: E402
from app.engine.world import load_world  # noqa: E402
from app.llm.context import previous_turn_summary, scene_summary  # noqa: E402
from app.llm.client import LLMClient, LLMError  # noqa: E402
from app.llm.narrator import ModelNarrator, NarrationInput, check_narration  # noqa: E402
from app.llm.parser import ModelParser, build_user_message  # noqa: E402
from app.llm.schema import PARSE_JSON_SCHEMA  # noqa: E402
from app.resolver import Resolver  # noqa: E402

TIMEOUT_S = 600


def call(settings, label: str, messages, max_tokens: int, schema: bool, extra: dict | None = None) -> None:
    payload = {"model": settings.llm_model, "messages": messages, "temperature": 0,
               "max_tokens": max_tokens, "stream": False, **(extra or {})}
    if schema:
        payload["response_format"] = {"type": "json_schema",
                                      "json_schema": {"name": "game_actions", "schema": PARSE_JSON_SCHEMA}}
    started = time.perf_counter()
    try:
        response = httpx.post(f"{settings.llm_base_url}/chat/completions", json=payload, timeout=TIMEOUT_S,
                              headers={"Authorization": f"Bearer {settings.llm_api_key}"})
    except httpx.HTTPError as exc:
        print(f"\n[{label}] FAILED after {time.perf_counter() - started:.1f}s: {exc!r}")
        return
    elapsed = time.perf_counter() - started
    print(f"\n[{label}] HTTP {response.status_code} in {elapsed:.1f}s")
    try:
        body = response.json()
    except ValueError:
        print("  not JSON:", response.text[:300])
        return
    if response.status_code != 200:
        print("  error:", json.dumps(body)[:400])
        return
    message = body["choices"][0]["message"]
    content = message.get("content") or ""
    reasoning = message.get("reasoning") or message.get("reasoning_content") or ""
    usage = body.get("usage") or {}
    out_tokens = usage.get("completion_tokens")
    print(f"  tokens in: {usage.get('prompt_tokens')}, out: {out_tokens}"
          + (f"  ->  {out_tokens / elapsed:.1f} tokens/s overall" if out_tokens else ""))
    print(f"  thinking: {'YES, ' + str(len(reasoning)) + ' chars in a separate field' if reasoning else ''}"
          f"{'YES, <think> block in the reply' if '<think>' in content else ''}"
          f"{'none' if not reasoning and '<think>' not in content else ''}")
    print(f"  message fields: {sorted(message.keys())}")
    print(f"  reply: {content.strip()[:300]!r}")


THINKING_SWITCHES = {
    "A. /no_think in the message only": ({}, None),
    "B. + think: false (Ollama)": ({"think": False}, None),
    "C. + reasoning_effort: none": ({"reasoning_effort": "none"}, None),
    "D. + chat_template_kwargs enable_thinking: false (vLLM, llama.cpp)":
        ({"chat_template_kwargs": {"enable_thinking": False}}, None),
    "E. + empty <think></think> prefilled as the assistant": ({}, "<think>\n\n</think>\n\n"),
}


def main() -> None:
    settings = load_settings()
    world = load_world(settings.world_path)
    engine = RuleEngine(world)
    state = engine.new_game()
    print(f"model {settings.llm_model} at {settings.llm_base_url}")

    call(settings, "warm-up: loads the model into memory",
         [{"role": "user", "content": "Say hello.\n/no_think"}], 10, schema=False)

    print("\n=== Which switch turns thinking off? (tiny prompt, 60 tokens max) ===")
    tiny = [{"role": "user", "content": "Name one colour.\n/no_think"}]
    for label, (extra, prefill) in THINKING_SWITCHES.items():
        messages = tiny + ([{"role": "assistant", "content": prefill}] if prefill else [])
        call(settings, label, messages, 60, schema=False, extra=extra)

    if "--quick" in sys.argv:
        return
    print("\n=== The game's own parser and narrator (slow on CPU) ===")
    try:
        asyncio.run(game_calls(settings, world, engine, state))
    except LLMError as exc:
        print(f"\nmodel call failed: {exc}")


async def game_calls(settings, world, engine, state) -> None:
    client = LLMClient(dataclasses.replace(settings, llm_timeout_s=TIMEOUT_S))
    try:
        command = "take the oil lamp and the rope, then go up"
        user = build_user_message(scene_summary(world, state), previous_turn_summary(None), None, command)
        started = time.perf_counter()
        parse = await ModelParser(client, world).parse(user, time.monotonic() + TIMEOUT_S, TIMEOUT_S)
        print(f"\n[parser] {time.perf_counter() - started:.1f}s for {command!r}")
        for number, attempt in enumerate(parse.attempts, 1):
            print(f"  attempt {number}: {attempt.latency_ms / 1000:.1f}s, separate thinking: "
                  f"{attempt.thinking_chars} chars, error: {attempt.error}")
            print(f"    raw reply: {attempt.raw.strip()[:300]!r}")
        if not parse.ok:
            print("  parser FAILED both attempts; the game would use the rule parser")
            return
        print(f"  parsed: {[a.model_dump(exclude_none=True) for a in parse.result.actions]}")

        resolution = Resolver(world).resolve(parse.result.actions, state, model_input=command)
        outcome = engine.run(state, resolution.actions)
        data = NarrationInput(world, state, outcome.state, outcome.results)
        started = time.perf_counter()
        raw, text, thinking = await ModelNarrator(client).narrate(data, TIMEOUT_S)
        print(f"\n[narrator] {time.perf_counter() - started:.1f}s, separate thinking: {thinking} chars")
        print(f"  raw reply: {raw.strip()[:400]!r}")
        print(f"  narration: {text!r}")
        problem = check_narration(text, data)
        print(f"  truth check: {'OK' if problem is None else 'REJECTED, ' + problem + ' (template used instead)'}")
    finally:
        await client.close()


if __name__ == "__main__":
    main()
