"""HTTP API and the demo chat page.

Run:  uvicorn app.main:create_app --factory --port 8000
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict, deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .chat import ChatInputError, ChatModel, ChatService, RateLimited
from .config import ROOT, Settings, load_settings
from .history import HistoryStore
from .llm import MockChat, OpenAIChat
from .prompt import load_instructions

STATIC = ROOT / "static"
SESSION_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class ChatRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_PATTERN)
    message: str = Field(max_length=20000)


class ChatResponse(BaseModel):
    reply: str
    fallback: bool


class HistoryRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_PATTERN)


class HistoryMessage(BaseModel):
    role: str  # "user" or "assistant"
    text: str


class HistoryResponse(BaseModel):
    messages: list[HistoryMessage]


class ResetRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_PATTERN)


def build_model(settings: Settings) -> ChatModel:
    if settings.mock:
        return MockChat()
    return OpenAIChat(
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
        max_output_tokens=settings.max_output_tokens,
        base_url=settings.openai_base_url or None,
    )


class AddressLimiter:
    """Messages per client address per minute, over all of that address's sessions.

    Behind a reverse proxy every request comes from the proxy's address: set FORWARDED_ALLOW_IPS
    to the proxy's IP so uvicorn reads the visitor's address from X-Forwarded-For.
    """

    def __init__(self, per_minute: int, max_clients: int = 10000, clock=time.monotonic) -> None:
        self.per_minute, self.max_clients, self._clock = per_minute, max_clients, clock
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, address: str) -> bool:
        if self.per_minute <= 0:
            return True
        now = self._clock()
        with self._lock:
            q = self._hits.pop(address, None) or deque()
            while q and now - q[0] >= 60:
                q.popleft()
            self._hits[address] = q  # most recent last, so the oldest address is dropped first
            while len(self._hits) > self.max_clients:
                self._hits.popitem(last=False)
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


def create_app(settings: Settings | None = None, model: ChatModel | None = None) -> FastAPI:
    settings = settings or load_settings()
    service = ChatService(
        model=model or build_model(settings),
        history=HistoryStore(
            max_turns=settings.max_history_turns,
            ttl_seconds=settings.session_ttl_minutes * 60,
            rate_limit_per_minute=settings.rate_limit_per_minute,
        ),
        instructions=load_instructions(settings.prompt_dir),
        max_message_chars=settings.max_message_chars,
        fallback_message=settings.fallback_message,
    )

    app = FastAPI(title="OpenAI chatbot API", version="1.0.0")
    app.state.service = service
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["POST", "GET"],
            allow_headers=["Content-Type"],
        )

    addresses = AddressLimiter(settings.ip_rate_limit_per_minute)

    def check_address(request: Request) -> None:
        if not addresses.allow(request.client.host if request.client else "unknown"):
            raise HTTPException(
                status_code=429, detail="Too many messages from this network. Please wait a minute."
            )

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(req: ChatRequest, request: Request) -> ChatResponse:
        check_address(request)
        try:
            result = service.send(req.session_id, req.message)
        except ChatInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RateLimited as exc:
            raise HTTPException(
                status_code=429, detail="You're sending messages quickly. Please wait a moment."
            ) from exc
        return ChatResponse(reply=result.reply, fallback=result.fallback)

    @app.post("/api/chat/stream")
    def chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
        """Same as /api/chat, but the reply arrives as server-sent events while it is written:
        data: {"delta": "..."} for each piece, then data: {"done": true, "fallback": false}."""
        check_address(request)
        try:
            text, items = service.prepare(req.session_id, req.message)
        except ChatInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RateLimited as exc:
            raise HTTPException(
                status_code=429, detail="You're sending messages quickly. Please wait a moment."
            ) from exc

        def events():
            for event in service.stream(req.session_id, text, items):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/history", response_model=HistoryResponse)
    def history(req: HistoryRequest) -> HistoryResponse:
        """The remembered exchanges, so the widget can show them again after a page reload.

        POST so the session id stays out of URLs and access logs.
        """
        messages = []
        for user_text, assistant_text in service.history.peek(req.session_id):
            messages.append(HistoryMessage(role="user", text=user_text))
            messages.append(HistoryMessage(role="assistant", text=assistant_text))
        return HistoryResponse(messages=messages)

    @app.post("/api/reset")
    def reset(req: ResetRequest) -> dict:
        service.reset(req.session_id)
        return {"ok": True}

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "mode": settings.mode, "model": service.model.model}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/chat-widget.js", include_in_schema=False)
    def widget() -> FileResponse:
        return FileResponse(STATIC / "chat-widget.js", media_type="text/javascript")

    return app
