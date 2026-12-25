"""Settings, read once from environment variables (or a .env file)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _origins(raw: str) -> tuple[str, ...]:
    """ALLOWED_ORIGINS as browsers send them: scheme and host, no path or trailing slash.

    "https://shop.example.com/" is fixed to "https://shop.example.com"; a browser's Origin
    header never ends in "/", so the slash would quietly block the widget. An entry with no
    scheme ("shop.example.com") is an error, since it can never match.
    """
    out = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        if origin != "*" and not re.fullmatch(r"https?://[^/\s]+", origin):
            raise ValueError(
                f"ALLOWED_ORIGINS entry {item.strip()!r} should look like https://shop.example.com"
            )
        out.append(origin)
    return tuple(out)


def _load_dotenv(path: Path) -> None:
    """Tiny .env loader so the demo needs no extra package. Real env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in ('"', "'") and value[1:].find(value[0]) != -1:
            value = value[1:1 + value[1:].find(value[0])]  # quoted: keep exactly what's inside
        else:
            value = value.split(" #", 1)[0].strip()  # unquoted: drop an inline "# comment"
        os.environ.setdefault(key, value)


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from exc
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


def _float(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    openai_api_key: str = ""
    # Any model your key can use. Change it here, no code edits needed.
    openai_model: str = "gpt-5.4-mini"
    # Leave empty for api.openai.com. Set for a proxy or an OpenAI-compatible host.
    openai_base_url: str = ""
    # Seconds to wait for one OpenAI request before giving up on it.
    request_timeout: float = 20.0
    # Extra attempts on timeouts, rate limits (429) and server errors (5xx).
    max_retries: int = 2
    # How many past user+assistant exchanges are sent with each question.
    max_history_turns: int = 8
    max_message_chars: int = 2000
    max_output_tokens: int = 500
    # Sessions idle longer than this are forgotten.
    session_ttl_minutes: int = 60
    # Messages one session may send per minute.
    rate_limit_per_minute: int = 20
    # Messages one client address may send per minute, across all its sessions (0 = off).
    # Session ids are made by the browser, so without this a script could use a new one each time.
    ip_rate_limit_per_minute: int = 60
    prompt_dir: Path = ROOT / "prompts"
    allowed_origins: tuple[str, ...] = field(default_factory=tuple)
    # "mock" runs the whole app with canned replies and no API key.
    mode: str = "openai"
    fallback_message: str = (
        "Sorry, I'm having trouble answering right now. "
        "Please try again in a moment, or contact our team directly."
    )

    @property
    def mock(self) -> bool:
        return self.mode == "mock"


def load_settings(env_file: Path | None = ROOT / ".env") -> Settings:
    if env_file is not None:
        _load_dotenv(env_file)
    mode = os.environ.get("CHATBOT_MODE", "openai").strip().lower() or "openai"
    if mode not in {"openai", "mock"}:
        raise ValueError(f"CHATBOT_MODE must be 'openai' or 'mock', got {mode!r}")
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if mode == "openai" and not key:
        raise ValueError(
            "OPENAI_API_KEY is not set. Put it in .env, or set CHATBOT_MODE=mock "
            "to try the chat page without a key."
        )
    origins = _origins(os.environ.get("ALLOWED_ORIGINS", ""))
    prompt_dir = Path(os.environ.get("PROMPT_DIR", "").strip() or ROOT / "prompts")
    if not (prompt_dir / "system.md").is_file():
        raise ValueError(f"PROMPT_DIR has no system.md: {prompt_dir}")
    defaults = Settings()
    return Settings(
        openai_api_key=key,
        openai_model=os.environ.get("OPENAI_MODEL", "").strip() or defaults.openai_model,
        openai_base_url=os.environ.get("OPENAI_BASE_URL", "").strip(),
        request_timeout=_float("OPENAI_TIMEOUT_SECONDS", defaults.request_timeout, 1, 120),
        max_retries=_int("OPENAI_MAX_RETRIES", defaults.max_retries, 0, 5),
        max_history_turns=_int("MAX_HISTORY_TURNS", defaults.max_history_turns, 0, 50),
        max_message_chars=_int("MAX_MESSAGE_CHARS", defaults.max_message_chars, 50, 20000),
        max_output_tokens=_int("MAX_OUTPUT_TOKENS", defaults.max_output_tokens, 50, 8000),
        session_ttl_minutes=_int("SESSION_TTL_MINUTES", defaults.session_ttl_minutes, 1, 1440),
        rate_limit_per_minute=_int("RATE_LIMIT_PER_MINUTE", defaults.rate_limit_per_minute, 1, 600),
        ip_rate_limit_per_minute=_int(
            "RATE_LIMIT_PER_IP_PER_MINUTE", defaults.ip_rate_limit_per_minute, 0, 10000
        ),
        prompt_dir=prompt_dir,
        allowed_origins=origins,
        mode=mode,
        fallback_message=os.environ.get("FALLBACK_MESSAGE", "").strip()
        or defaults.fallback_message,
    )
