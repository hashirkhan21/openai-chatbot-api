"""The real openai SDK against a local fake server: retries, timeouts, error mapping."""

import pytest

from app.llm import OpenAIChat

from .fake_openai import FakeOpenAI, error_body, response_body


@pytest.fixture
def fake():
    with FakeOpenAI() as f:
        yield f


def make(fake, timeout=5.0, retries=2, max_tokens=300):
    return OpenAIChat(
        api_key="sk-test",
        model="test-model",
        timeout=timeout,
        max_retries=retries,
        max_output_tokens=max_tokens,
        base_url=fake.base_url,
    )


INPUT = [{"role": "user", "content": "How much is the Team plan?"}]


def test_success_and_request_shape(fake):
    fake.add(200, response_body("The Team plan is $8 per user per month."))
    r = make(fake, max_tokens=321).reply("Be brief.", INPUT)
    assert r.ok and r.text == "The Team plan is $8 per user per month."
    assert r.response_id == "resp_test"
    req = fake.requests[0]
    assert req["path"] == "/v1/responses"
    assert req["headers"]["authorization"] == "Bearer sk-test"
    body = req["body"]
    assert body["model"] == "test-model"
    assert body["instructions"] == "Be brief."
    assert body["input"] == INPUT
    assert body["max_output_tokens"] == 321
    assert body["store"] is False


def test_retries_server_error_then_succeeds(fake):
    fake.add(500, error_body("boom", "server_error"))
    fake.add(503, error_body("busy", "server_error"))
    fake.add(200, response_body("Recovered."))
    r = make(fake, retries=2).reply("x", INPUT)
    assert r.ok and r.text == "Recovered."
    assert len(fake.requests) == 3


def test_rate_limit_after_retries_gives_reason(fake):
    for _ in range(3):
        fake.add(429, error_body("slow down", "rate_limit_exceeded"))
    r = make(fake, retries=2).reply("x", INPUT)
    assert not r.ok and r.error == "rate_limited" and r.text is None
    assert len(fake.requests) == 3  # first try + 2 retries


def test_timeout(fake):
    fake.add(200, response_body("too late"), delay=1.5)
    r = make(fake, timeout=0.3, retries=0).reply("x", INPUT)
    assert r.error == "timeout"


def test_timeout_then_retry_succeeds(fake):
    fake.add(200, response_body("too late"), delay=1.5)
    fake.add(200, response_body("Second try worked."))
    r = make(fake, timeout=0.5, retries=1).reply("x", INPUT)
    assert r.ok and r.text == "Second try worked."


@pytest.mark.parametrize(
    "status,reason",
    [(401, "auth"), (403, "permission"), (404, "model_not_found"), (400, "bad_request")],
)
def test_setup_errors_are_not_retried(fake, status, reason):
    fake.add(status, error_body("nope"))
    r = make(fake, retries=2).reply("x", INPUT)
    assert r.error == reason
    assert len(fake.requests) == 1


def test_connection_refused():
    chat = OpenAIChat(
        "sk-test",
        "m",
        timeout=1,
        max_retries=0,
        max_output_tokens=50,
        base_url="http://127.0.0.1:9/v1",
    )
    assert chat.reply("x", INPUT).error == "connection"


def test_empty_output_is_a_failure(fake):
    fake.add(200, response_body(""))
    assert make(fake).reply("x", INPUT).error == "empty"


def test_incomplete_keeps_partial_text(fake):
    fake.add(200, response_body("The steps are: 1. Open Settings", status="incomplete"))
    r = make(fake).reply("x", INPUT)
    assert r.ok and r.text.endswith("…")
