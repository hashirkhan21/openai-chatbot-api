import pytest

from app.config import load_settings

KEYS = [
    "OPENAI_API_KEY",
    "CHATBOT_MODE",
    "OPENAI_MODEL",
    "OPENAI_TIMEOUT_SECONDS",
    "OPENAI_MAX_RETRIES",
    "MAX_HISTORY_TURNS",
    "ALLOWED_ORIGINS",
    "PROMPT_DIR",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)


def test_missing_key_is_a_clear_error():
    with pytest.raises(ValueError, match="OPENAI_API_KEY is not set"):
        load_settings(env_file=None)


def test_mock_mode_needs_no_key(monkeypatch):
    monkeypatch.setenv("CHATBOT_MODE", "mock")
    assert load_settings(env_file=None).mock


def test_values_are_read(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.4")
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.com, https://b.com")
    s = load_settings(env_file=None)
    assert s.openai_model == "gpt-5.4" and s.request_timeout == 12.5
    assert s.allowed_origins == ("https://a.com", "https://b.com")


def test_allowed_origins_are_tidied_and_checked(monkeypatch):
    monkeypatch.setenv("CHATBOT_MODE", "mock")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://shop.example.com/, http://localhost:3000,,")
    s = load_settings(env_file=None)
    assert s.allowed_origins == ("https://shop.example.com", "http://localhost:3000")
    for bad in ["shop.example.com", "https://shop.example.com/chat", "ftp://x.com"]:
        monkeypatch.setenv("ALLOWED_ORIGINS", bad)
        with pytest.raises(ValueError, match="ALLOWED_ORIGINS"):
            load_settings(env_file=None)


@pytest.mark.parametrize(
    "name,value",
    [
        ("OPENAI_MAX_RETRIES", "ten"),
        ("OPENAI_MAX_RETRIES", "9"),
        ("OPENAI_TIMEOUT_SECONDS", "0"),
        ("CHATBOT_MODE", "turbo"),
    ],
)
def test_bad_values(monkeypatch, name, value):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        load_settings(env_file=None)


def test_dotenv_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text('# comment\nOPENAI_API_KEY="sk-from-file"\nMAX_HISTORY_TURNS=3\n')
    s = load_settings(env_file=env)
    assert s.openai_api_key == "sk-from-file" and s.max_history_turns == 3


def test_dotenv_handles_export_comments_and_quotes(tmp_path, monkeypatch):
    from app.config import _load_dotenv

    for k in ("DOT_A", "DOT_B", "DOT_C", "DOT_D"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "\ufeffexport DOT_A=gpt-mini  # cheaper model\n"
        "DOT_B=\"has # hash\"  # comment\n"
        "DOT_C='single'\n"
        "DOT_D=plain\n",
        encoding="utf-8",
    )
    _load_dotenv(env)
    import os

    assert os.environ["DOT_A"] == "gpt-mini"
    assert os.environ["DOT_B"] == "has # hash"
    assert os.environ["DOT_C"] == "single"
    assert os.environ["DOT_D"] == "plain"
