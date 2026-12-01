"""A minimal client for an OpenAI-compatible chat completions API.

It is ~100 lines of plain httpx rather than an SDK or agent framework, so
every request the game makes is visible here: the URL, the payload, the
timeout and how failures are classified.

- Connection errors, timeouts and 5xx responses raise `LLMUnavailable`; the
  API turns that into a 503 and the game state is left untouched (NFR-4).
- Qwen3's "thinking" is switched off two ways: the /no_think soft switch
  (older Qwen3) and reasoning_effort "none" (honoured by Ollama for newer
  Qwen3 builds that ignore /no_think). Any <think>...</think> block that
  still appears is stripped, and thinking returned in a separate field is
  ignored and only counted.
- Optional features (json_schema output, reasoning_effort) are dropped
  automatically if a server rejects them with a 400.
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
    # Characters of thinking the server returned separately (e.g. Ollama's
    # "reasoning" field). Should be 0; shown in the debug panel.
    thinking_chars: int = 0


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks, and reasoning cut off by a stray </think>.

    With reasoning_effort "none", Ollama drops the opening <think> tag, so a
    model that reasons anyway can produce "We are to...</think>\n\nred".
    """
    text = THINK_BLOCK.sub("", text or "")
    if "</think>" in text.lower():
        text = text[text.lower().rindex("</think>") + len("</think>"):]
    return text.strip()


class LLMClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            transport=transport,
        )
        # Optional request features. Servers differ, so if one rejects a
        # feature with a 400 we drop it and remember for the rest of the run.
        self._json_schema_supported = True
        self._reasoning_effort_supported = True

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
        schema_name: str = "reply",
    ) -> LLMReply:
        messages = [dict(m) for m in messages]
        if self.settings.llm_disable_thinking:
            # Qwen3's soft switch. Newer Qwen3 builds ignore it; see below.
            messages[-1]["content"] = messages[-1]["content"] + "\n/no_think"

        started = time.perf_counter()
        for _ in range(3):  # at most: as built, without json_schema, without reasoning_effort
            payload = self._payload(messages, temperature, max_tokens, json_schema, schema_name)
            remaining = max(1.0, timeout_s - (time.perf_counter() - started))
            response = await self._post(payload, remaining)
            if response.status_code != 400 or not self._drop_rejected_feature(payload, response.text):
                break
        latency_ms = (time.perf_counter() - started) * 1000

        if response.status_code >= 500:
            raise LLMUnavailable(f"model server error {response.status_code}")
        if response.status_code >= 400:
            raise LLMError(f"model server rejected the request ({response.status_code}): {response.text[:200]}")
        try:
            body = response.json()
            message = body["choices"][0]["message"]
            raw = message.get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected response shape: {response.text[:200]}") from exc
        thinking = message.get("reasoning") or message.get("reasoning_content") or ""
        return LLMReply(text=strip_thinking(raw), raw=raw, latency_ms=latency_ms,
                        usage=body.get("usage") or {}, thinking_chars=len(thinking))

    def _payload(self, messages, temperature, max_tokens, json_schema, schema_name) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if self.settings.llm_disable_thinking and self._reasoning_effort_supported:
            # Ollama honours this for Qwen3 builds that always think. The model
            # may still reason in plain text, so callers also constrain the
            # reply with a JSON schema, which leaves no room for it.
            payload["reasoning_effort"] = "none"
        if json_schema is not None:
            if self._json_schema_supported:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "schema": json_schema},
                }
            else:
                payload["response_format"] = {"type": "json_object"}
        return payload

    def _drop_rejected_feature(self, payload: dict[str, Any], error_text: str) -> bool:
        """After a 400, turn off an optional feature and say whether there was one to drop.

        The feature the error names goes first; otherwise json_schema, then
        reasoning_effort, one per retry.
        """
        uses_schema = payload.get("response_format", {}).get("type") == "json_schema"
        uses_reasoning = "reasoning_effort" in payload
        names_reasoning = "reasoning" in error_text.lower()
        if uses_reasoning and (names_reasoning or not uses_schema):
            self._reasoning_effort_supported = False
            return True
        if uses_schema:
            self._json_schema_supported = False
            return True
        return False

    async def _post(self, payload: dict[str, Any], timeout_s: float) -> httpx.Response:
        try:
            return await self._client.post("/chat/completions", json=payload, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"model timed out after {timeout_s:.1f}s") from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"model unreachable: {exc.__class__.__name__}") from exc
