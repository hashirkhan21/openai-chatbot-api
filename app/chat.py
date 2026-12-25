"""Chat logic, independent of the web framework."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from .history import HistoryStore
from .llm import ModelReply, StreamFailed
from .prompt import build_input

log = logging.getLogger("chatbot.chat")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Invisible characters that make an empty box look non-empty. Only used for the emptiness
# check: zero-width joiners are needed in emoji, and ZWNJ in Persian and Urdu text.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u180e\u200b-\u200f\u202a-\u202e"
    "\u2060-\u2064\u2066-\u206f\u3164\ufeff\uffa0]"
)  # zero-width, direction marks and Hangul fillers
_BLANK_LINES = re.compile(r"\n{3,}")


class ChatModel(Protocol):
    model: str

    def reply(self, instructions: str, input_items: list[dict]) -> ModelReply: ...


class ChatInputError(ValueError):
    """The user's message can't be sent (empty or too long)."""


class RateLimited(Exception):
    pass


@dataclass(frozen=True)
class ChatResult:
    reply: str
    fallback: bool  # True when the friendly fallback was shown instead of a model answer
    error: str | None = None


def clean_message(text: str, max_chars: int) -> str:
    text = _BLANK_LINES.sub("\n\n", _CONTROL.sub("", text or "")).strip()
    if not _INVISIBLE.sub("", text).strip():
        raise ChatInputError("Please type a message.")
    if len(text) > max_chars:
        raise ChatInputError(f"Please keep messages under {max_chars} characters.")
    return text


class ChatService:
    def __init__(
        self,
        model: ChatModel,
        history: HistoryStore,
        instructions: str,
        max_message_chars: int,
        fallback_message: str,
    ) -> None:
        self.model = model
        self.history = history
        self.instructions = instructions
        self.max_message_chars = max_message_chars
        self.fallback_message = fallback_message

    def prepare(self, session_id: str, message: str) -> tuple[str, list[dict]]:
        """Check the message and the rate limit; return the clean text and the model input.

        Raises ChatInputError or RateLimited, before anything is sent to the model.
        """
        text = clean_message(message, self.max_message_chars)
        if not self.history.allow(session_id):
            raise RateLimited()
        return text, build_input(self.history.get(session_id), text)

    def send(self, session_id: str, message: str) -> ChatResult:
        text, items = self.prepare(session_id, message)
        past = items[:-1]
        result = self.model.reply(self.instructions, items)
        if not result.ok:
            # The failed question is not saved, so a retry starts clean.
            return ChatResult(self.fallback_message, True, result.error)
        self.history.add_exchange(session_id, text, result.text)
        log.info(
            "session=%s turns=%d model=%s %.2fs",
            session_id[:8],
            len(past) // 2 + 1,
            self.model.model,
            result.seconds,
        )
        return ChatResult(result.text, False)

    def stream(self, session_id: str, text: str, items: list[dict]) -> Iterator[dict]:
        """Stream a reply as events: {"delta": "..."} pieces, then {"done": True, "fallback": bool}.

        Call prepare() first. If the model fails before any text, the fallback message is sent
        instead and nothing is saved. If it fails part-way, the text so far is kept and saved.
        """
        model_stream = getattr(self.model, "stream", None)
        parts: list[str] = []
        error = None
        try:
            if model_stream is None:  # a model without streaming: one piece with the whole reply
                result = self.model.reply(self.instructions, items)
                if not result.ok:
                    raise StreamFailed(result.error)
                pieces = [result.text]
            else:
                pieces = model_stream(self.instructions, items)
            for piece in pieces:
                parts.append(piece)
                yield {"delta": piece}
        except StreamFailed as exc:
            error = str(exc) or "stream_failed"
        reply = "".join(parts).strip()
        if not reply:
            log.warning("session=%s streamed reply failed: %s", session_id[:8], error or "empty")
            yield {"delta": self.fallback_message}
            yield {"done": True, "fallback": True}
            return
        if error:
            log.warning("session=%s stream stopped part-way: %s", session_id[:8], error)
            reply += " …"
            yield {"delta": " …"}
        self.history.add_exchange(session_id, text, reply)
        yield {"done": True, "fallback": False}

    def reset(self, session_id: str) -> None:
        self.history.clear(session_id)
