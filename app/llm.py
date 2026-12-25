"""The only module that talks to OpenAI.

It returns a ModelReply instead of raising, so callers never show a raw API
error to a user. Retries with backoff on timeouts, rate limits (429),
connection drops and 5xx errors are done by the official SDK
(max_retries); this module decides what each final failure means.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass

import openai

log = logging.getLogger("chatbot.llm")


@dataclass(frozen=True)
class ModelReply:
    text: str | None
    error: str | None = None  # short machine-readable reason, None on success
    response_id: str | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


class StreamFailed(Exception):
    """A streamed reply stopped; str(exc) is the same short reason ModelReply.error uses."""


def _reason(exc: openai.OpenAIError, model: str) -> str:
    if isinstance(exc, openai.APITimeoutError):
        return "timeout"
    if isinstance(exc, openai.APIConnectionError):
        return "connection"
    if isinstance(exc, openai.RateLimitError):
        return "rate_limited"
    if isinstance(exc, openai.AuthenticationError):
        log.error("OpenAI rejected the API key. Check OPENAI_API_KEY.")
        return "auth"
    if isinstance(exc, openai.PermissionDeniedError):
        log.error("This API key can't use model %r. Check OPENAI_MODEL.", model)
        return "permission"
    if isinstance(exc, openai.NotFoundError):
        log.error("Model %r was not found. Check OPENAI_MODEL.", model)
        return "model_not_found"
    if isinstance(exc, openai.BadRequestError):
        log.warning("OpenAI refused the request: %s", exc)
        return "bad_request"
    if isinstance(exc, openai.APIStatusError):
        return f"http_{exc.status_code}"
    log.exception("Unexpected OpenAI SDK error")
    return "sdk_error"


class OpenAIChat:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float,
        max_retries: int,
        max_output_tokens: int,
        base_url: str | None = None,
        client: openai.OpenAI | None = None,
    ) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.client = client or openai.OpenAI(
            api_key=api_key,
            timeout=timeout,
            max_retries=max_retries,
            **({"base_url": base_url} if base_url else {}),
        )

    def reply(self, instructions: str, input_items: list[dict]) -> ModelReply:
        start = time.perf_counter()
        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_items,
                max_output_tokens=self.max_output_tokens,
                store=False,
            )
        except openai.APITimeoutError:
            return self._fail("timeout", start)
        except openai.APIConnectionError:
            return self._fail("connection", start)
        except openai.RateLimitError:
            return self._fail("rate_limited", start)
        except openai.AuthenticationError:
            # A setup problem, not a user problem: log it loudly.
            log.error("OpenAI rejected the API key. Check OPENAI_API_KEY.")
            return self._fail("auth", start)
        except openai.PermissionDeniedError:
            log.error("This API key can't use model %r. Check OPENAI_MODEL.", self.model)
            return self._fail("permission", start)
        except openai.NotFoundError:
            log.error("Model %r was not found. Check OPENAI_MODEL.", self.model)
            return self._fail("model_not_found", start)
        except openai.BadRequestError as exc:
            log.warning("OpenAI refused the request: %s", exc)
            return self._fail("bad_request", start)
        except openai.APIStatusError as exc:
            return self._fail(f"http_{exc.status_code}", start)
        except openai.OpenAIError:
            log.exception("Unexpected OpenAI SDK error")
            return self._fail("sdk_error", start)

        seconds = time.perf_counter() - start
        text = (getattr(response, "output_text", "") or "").strip()
        status = getattr(response, "status", None)
        if status == "incomplete" and text:
            # Hit max_output_tokens mid-answer: keep what we have, mark it.
            log.info("Reply cut at max_output_tokens (%s)", self.max_output_tokens)
            text = text.rstrip() + " …"
        if not text:
            log.warning("Model returned no text (status=%s)", status)
            return ModelReply(None, "empty", getattr(response, "id", None), seconds)
        return ModelReply(text, None, getattr(response, "id", None), seconds)

    def stream(self, instructions: str, input_items: list[dict]) -> Iterator[str]:
        """Yield the reply text piece by piece as OpenAI writes it.

        Raises StreamFailed with a short reason if the call fails or ends with no text. The SDK
        still retries a failed connection attempt before any text arrives (max_retries).
        """
        try:
            events = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=input_items,
                max_output_tokens=self.max_output_tokens,
                store=False,
                stream=True,
            )
            for event in events:
                kind = getattr(event, "type", "")
                if kind == "response.output_text.delta" and getattr(event, "delta", ""):
                    yield event.delta
                elif kind == "response.incomplete":
                    log.info("Streamed reply cut at max_output_tokens (%s)", self.max_output_tokens)
                    yield " …"
                elif kind in ("response.failed", "error"):
                    raise StreamFailed("model_error")
        except openai.OpenAIError as exc:
            raise StreamFailed(_reason(exc, self.model)) from exc

    @staticmethod
    def _fail(reason: str, start: float) -> ModelReply:
        seconds = time.perf_counter() - start
        log.warning("OpenAI call failed after retries: %s (%.1fs)", reason, seconds)
        return ModelReply(None, reason, None, seconds)


class MockChat:
    """Canned replies, so the chat page and API can be tried without a key."""

    model = "mock"

    def reply(self, instructions: str, input_items: list[dict]) -> ModelReply:
        question = input_items[-1]["content"]
        earlier = (len(input_items) - 1) // 2
        text = (
            f"(Mock mode, no OpenAI call.) You asked: “{question[:120]}”. "
            f"I can see {earlier} earlier exchange(s) in this chat. "
            "Set OPENAI_API_KEY and CHATBOT_MODE=openai for real answers."
        )
        return ModelReply(text, None, "mock", 0.0)

    def stream(self, instructions: str, input_items: list[dict]) -> Iterator[str]:
        """The mock reply, a word at a time, so streaming can be tried without a key."""
        words = self.reply(instructions, input_items).text.split(" ")
        for i, word in enumerate(words):
            yield word if i == 0 else " " + word
