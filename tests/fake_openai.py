"""A local stand-in for the OpenAI Responses endpoint.

Tests point the real openai SDK at it, so retries, timeouts and error
mapping are exercised over real HTTP, not mocked away.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def response_body(text: str, status: str = "completed", rid: str = "resp_test") -> dict:
    output = []
    if text:
        output.append(
            {
                "type": "message",
                "id": "msg_test",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        )
    return {
        "id": rid,
        "object": "response",
        "created_at": 1766505600,
        "model": "test-model",
        "status": status,
        "output": output,
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
    }


def error_body(message: str, code: str = "error") -> dict:
    return {"error": {"message": message, "type": code, "code": code, "param": None}}


class FakeOpenAI:
    """Serves scripted replies in order: (status, json_body, delay_seconds, headers)."""

    def __init__(self) -> None:
        self.script: list[tuple[int, dict, float, dict]] = []
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep test output quiet
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.requests.append(
                    {
                        "path": self.path,
                        "body": body,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                if fake.script:
                    status, payload, delay, headers = fake.script.pop(0)
                else:
                    status, payload, delay, headers = 500, error_body("script empty"), 0, {}
                if delay:
                    time.sleep(delay)
                data = json.dumps(payload).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def add(self, status: int, body: dict, delay: float = 0.0, headers: dict | None = None):
        # A tiny retry-after keeps the SDK's backoff fast in tests.
        hdrs = {"retry-after-ms": "10"} if status >= 400 else {}
        hdrs.update(headers or {})
        self.script.append((status, body, delay, hdrs))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
