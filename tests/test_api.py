from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.llm import MockChat, ModelReply
from app.main import create_app


class FlakyModel:
    model = "flaky"

    def __init__(self):
        self.fail = False

    def reply(self, instructions, input_items):
        if self.fail:
            return ModelReply(None, "timeout")
        return ModelReply(f"echo: {input_items[-1]['content']}")


def client(model=None, **overrides):
    settings = Settings(mode="mock", prompt_dir=ROOT / "prompts", **overrides)
    return TestClient(create_app(settings, model=model or MockChat()))


SID = "a1b2c3d4e5f6"


def test_chat_round_trip():
    c = client(FlakyModel())
    r = c.post("/api/chat", json={"session_id": SID, "message": "Hello"})
    assert r.status_code == 200
    assert r.json() == {"reply": "echo: Hello", "fallback": False}


def test_fallback_is_200_with_flag():
    model = FlakyModel()
    model.fail = True
    r = client(model).post("/api/chat", json={"session_id": SID, "message": "Hello"})
    assert r.status_code == 200
    body = r.json()
    assert body["fallback"] is True and "try again" in body["reply"]


def test_empty_message_is_400():
    r = client().post("/api/chat", json={"session_id": SID, "message": "   "})
    assert r.status_code == 400 and r.json()["detail"] == "Please type a message."


def test_bad_session_id_is_422():
    r = client().post("/api/chat", json={"session_id": "../etc", "message": "hi"})
    assert r.status_code == 422


def test_rate_limit_is_429():
    c = client(rate_limit_per_minute=1)
    assert c.post("/api/chat", json={"session_id": SID, "message": "1"}).status_code == 200
    r = c.post("/api/chat", json={"session_id": SID, "message": "2"})
    assert r.status_code == 429


def test_mock_mode_remembers_history_and_reset():
    c = client()
    c.post("/api/chat", json={"session_id": SID, "message": "one"})
    r = c.post("/api/chat", json={"session_id": SID, "message": "two"})
    assert "1 earlier exchange" in r.json()["reply"]
    assert c.post("/api/reset", json={"session_id": SID}).json() == {"ok": True}
    r = c.post("/api/chat", json={"session_id": SID, "message": "three"})
    assert "0 earlier exchange" in r.json()["reply"]


def test_health_page_and_widget():
    c = client()
    assert c.get("/health").json() == {"ok": True, "mode": "mock", "model": "mock"}
    assert "chat-widget.js" in c.get("/").text
    w = c.get("/chat-widget.js")
    assert w.status_code == 200 and "javascript" in w.headers["content-type"]


def test_cors_only_for_listed_origins():
    c = client(allowed_origins=("https://app.example.com",))
    ok = c.options(
        "/api/chat",
        headers={"Origin": "https://app.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert ok.headers.get("access-control-allow-origin") == "https://app.example.com"
    bad = c.options(
        "/api/chat",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in bad.headers


def test_history_returns_remembered_exchanges_in_order():
    c = client(FlakyModel())
    c.post("/api/chat", json={"session_id": SID, "message": "Hello"})
    c.post("/api/chat", json={"session_id": SID, "message": "Prices?"})
    r = c.post("/api/history", json={"session_id": SID})
    assert r.status_code == 200
    assert r.json()["messages"] == [
        {"role": "user", "text": "Hello"},
        {"role": "assistant", "text": "echo: Hello"},
        {"role": "user", "text": "Prices?"},
        {"role": "assistant", "text": "echo: Prices?"},
    ]


def test_history_of_unknown_session_is_empty_and_not_created():
    c = client()
    r = c.post("/api/history", json={"session_id": "unknown-session-1"})
    assert r.json() == {"messages": []}
    assert len(c.app.state.service.history) == 0


def test_history_is_empty_after_reset_and_rejects_bad_ids():
    c = client(FlakyModel())
    c.post("/api/chat", json={"session_id": SID, "message": "Hello"})
    c.post("/api/reset", json={"session_id": SID})
    assert c.post("/api/history", json={"session_id": SID}).json() == {"messages": []}
    assert c.post("/api/history", json={"session_id": "bad id!"}).status_code == 422


def test_one_address_is_limited_across_sessions():
    c = client(ip_rate_limit_per_minute=3)
    codes = [
        c.post("/api/chat", json={"session_id": f"session-{i:04d}", "message": "hi"}).status_code
        for i in range(4)
    ]
    assert codes == [200, 200, 200, 429]
    r = c.post("/api/chat/stream", json={"session_id": "session-9999", "message": "hi"})
    assert r.status_code == 429


def test_address_limit_can_be_switched_off():
    c = client(ip_rate_limit_per_minute=0)
    for i in range(5):
        r = c.post("/api/chat", json={"session_id": f"session-{i:04d}", "message": "hi"})
        assert r.status_code == 200
