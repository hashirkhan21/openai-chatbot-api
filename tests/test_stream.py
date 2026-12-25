import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.llm import MockChat, ModelReply, OpenAIChat, StreamFailed
from app.main import create_app

SID = "stream-session-1"


def events(resp):
    lines = resp.text.splitlines()
    return [json.loads(line[len("data: "):]) for line in lines if line.startswith("data: ")]


def client(model, **overrides):
    settings = Settings(mode="mock", prompt_dir=ROOT / "prompts", **overrides)
    return TestClient(create_app(settings, model=model))


class Scripted:
    """A model whose stream yields the given pieces, then optionally fails."""

    model = "scripted"

    def __init__(self, pieces, fail=None):
        self.pieces, self.fail = pieces, fail

    def reply(self, instructions, input_items):
        return ModelReply("".join(self.pieces))

    def stream(self, instructions, input_items):
        yield from self.pieces
        if self.fail:
            raise StreamFailed(self.fail)


def test_mock_mode_streams_word_by_word_and_remembers_the_exchange():
    c = client(MockChat())
    r = c.post("/api/chat/stream", json={"session_id": SID, "message": "Hello"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = events(r)
    assert len(ev) > 3 and ev[-1] == {"done": True, "fallback": False}
    text = "".join(e["delta"] for e in ev if "delta" in e)
    history = c.post("/api/history", json={"session_id": SID}).json()["messages"]
    assert history == [{"role": "user", "text": "Hello"}, {"role": "assistant", "text": text}]


def test_failure_before_any_text_sends_the_fallback_and_saves_nothing():
    c = client(Scripted([], fail="timeout"), fallback_message="Sorry, try again.")
    ev = events(c.post("/api/chat/stream", json={"session_id": SID, "message": "Hi"}))
    assert ev == [{"delta": "Sorry, try again."}, {"done": True, "fallback": True}]
    assert c.post("/api/history", json={"session_id": SID}).json() == {"messages": []}


def test_failure_part_way_keeps_the_text_so_far():
    c = client(Scripted(["Our hours ", "are 9 to 5"], fail="connection"))
    ev = events(c.post("/api/chat/stream", json={"session_id": SID, "message": "Hours?"}))
    assert [e.get("delta") for e in ev[:-1]] == ["Our hours ", "are 9 to 5", " …"]
    assert ev[-1] == {"done": True, "fallback": False}
    saved = c.post("/api/history", json={"session_id": SID}).json()["messages"][1]["text"]
    assert saved == "Our hours are 9 to 5 …"


def test_a_model_without_streaming_sends_one_piece():
    class Plain:
        model = "plain"

        def reply(self, instructions, input_items):
            return ModelReply("Whole answer.")

    ev = events(client(Plain()).post("/api/chat/stream", json={"session_id": SID, "message": "Q"}))
    assert ev == [{"delta": "Whole answer."}, {"done": True, "fallback": False}]


def test_bad_input_and_rate_limit_are_refused_before_streaming():
    c = client(MockChat(), rate_limit_per_minute=1)
    assert c.post("/api/chat/stream", json={"session_id": SID, "message": "   "}).status_code == 400
    assert c.post("/api/chat/stream", json={"session_id": SID, "message": "one"}).status_code == 200
    assert c.post("/api/chat/stream", json={"session_id": SID, "message": "two"}).status_code == 429


def _openai_with(create):
    chat = OpenAIChat(api_key="k", model="m", timeout=5, max_retries=0, max_output_tokens=100)
    chat.client = SimpleNamespace(responses=SimpleNamespace(create=create))
    return chat


def test_openai_stream_yields_text_deltas_only():
    def create(**kwargs):
        assert kwargs["stream"] is True and kwargs["store"] is False
        return iter([SimpleNamespace(type="response.created"),
                     SimpleNamespace(type="response.output_text.delta", delta="Hel"),
                     SimpleNamespace(type="response.output_text.delta", delta="lo"),
                     SimpleNamespace(type="response.completed")])

    assert "".join(_openai_with(create).stream("i", [])) == "Hello"


def test_openai_stream_errors_become_short_reasons():
    def timeout(**kwargs):
        raise openai.APITimeoutError(request=httpx.Request("POST", "https://api.openai.com/v1/responses"))

    with pytest.raises(StreamFailed, match="timeout"):
        list(_openai_with(timeout).stream("i", []))

    def failed(**kwargs):
        return iter([SimpleNamespace(type="response.output_text.delta", delta="Hi"),
                     SimpleNamespace(type="response.failed")])

    with pytest.raises(StreamFailed, match="model_error"):
        list(_openai_with(failed).stream("i", []))
