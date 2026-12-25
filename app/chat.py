"""Chat logic, independent of the web framework."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Protocol

from .history import HistoryStore
from .llm import ModelReply
from .prompt import build_input

log = logging.getLogger("chatbot.chat")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Invisible characters that make an empty box look non-empty. Only used for the emptiness
# check: zero-width joiners are needed in emoji, and ZWNJ in Persian and Urdu text.
_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")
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

    def send(self, session_id: str, message: str) -> ChatResult:
        text = clean_message(message, self.max_message_chars)
        if not self.history.allow(session_id):
            raise RateLimited()
        past = self.history.get(session_id)
        result = self.model.reply(self.instructions, build_input(past, text))
        if not result.ok:
            # The failed question is not saved, so a retry starts clean.
            return ChatResult(self.fallback_message, True, result.error)
        self.history.add_exchange(session_id, text, result.text)
        log.info(
            "session=%s turns=%d model=%s %.2fs",
            session_id[:8],
            len(past) + 1,
            self.model.model,
            result.seconds,
        )
        return ChatResult(result.text, False)

    def reset(self, session_id: str) -> None:
        self.history.clear(session_id)
