"""A minimal client for an OpenAI-compatible chat completions API.

It is ~100 lines of plain httpx rather than an SDK or agent framework, so
every request the game makes is visible here: the URL, the payload, the
timeout and how failures are classified.

- Connection errors, timeouts and 5xx responses raise `LLMUnavailable`; the
  API turns that into a 503 and the game state is left untouched (NFR-4).
- Qwen3's "thinking" is turned off with its /no_think switch, and any
  <think>...</think> block that still appears is stripped before parsing.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings

THINK_BLOCK = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)


class LLMError(Exception):
    """The model answered, but not usefully (bad request, empty reply...)."""


class LLMUnavailable(LLMError):
    """The model server can't be reached, timed out or failed."""


@dataclass
class LLMReply:
    text: str
    raw: str
    latency_ms: float
    usage: dict[str, Any] = field(default_factory=dict)


def strip_thinking(text: str) -> str:
    return THINK_BLOCK.sub("", text or "").strip()


class LLMClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            transport=transport,
        )
        # Some OpenAI-compatible servers don't support json_schema output. If
        # one rejects it, we fall back to plain JSON mode for the rest of the run.
        self._json_schema_supported = True

    async def close(self) -> None:
        await self._client.aclose()

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        max_tokens: int,
        timeout_s: float,
        json_schema: dict[str, Any] | None = None,
    ) -> LLMReply:
        messages = [dict(m) for m in messages]
        if self.settings.llm_disable_thinking:
            # Qwen3's documented soft switch; other models ignore it.
            messages[-1]["content"] = messages[-1]["content"] + "\n/no_think"

        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_schema is not None:
            if self._json_schema_supported:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "game_actions", "schema": json_schema},
                }
            else:
                payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        response = await self._post(payload, timeout_s)
        if response.status_code == 400 and json_schema is not None and self._json_schema_supported:
            self._json_schema_supported = False
            payload["response_format"] = {"type": "json_object"}
            response = await self._post(payload, max(1.0, timeout_s - (time.perf_counter() - started)))
        latency_ms = (time.perf_counter() - started) * 1000

        if response.status_code >= 500:
            raise LLMUnavailable(f"model server error {response.status_code}")
        if response.status_code >= 400:
            raise LLMError(f"model server rejected the request ({response.status_code}): {response.text[:200]}")
        try:
            body = response.json()
            raw = body["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected response shape: {response.text[:200]}") from exc
        return LLMReply(text=strip_thinking(raw), raw=raw, latency_ms=latency_ms, usage=body.get("usage") or {})

    async def _post(self, payload: dict[str, Any], timeout_s: float) -> httpx.Response:
        try:
            return await self._client.post("/chat/completions", json=payload, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"model timed out after {timeout_s:.1f}s") from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"model unreachable: {exc.__class__.__name__}") from exc
