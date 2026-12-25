import pytest

from app.chat import ChatInputError, ChatService, RateLimited, clean_message
from app.config import ROOT
from app.history import HistoryStore
from app.llm import ModelReply
from app.prompt import build_input, load_instructions


class FakeModel:
    model = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def reply(self, instructions, input_items):
        self.calls.append((instructions, input_items))
        r = self.replies.pop(0)
        return r if isinstance(r, ModelReply) else ModelReply(r)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def service(replies, max_turns=8, rate=100, clock=None):
    model = FakeModel(replies)
    store = HistoryStore(
        max_turns, ttl_seconds=3600, rate_limit_per_minute=rate, clock=clock or Clock()
    )
    return ChatService(model, store, "SYSTEM", 500, "FALLBACK"), model, store


def test_history_is_sent_with_follow_up():
    svc, model, _ = service(["Team is $8 per user.", "Yearly is 20% cheaper."])
    svc.send("sess12345", "How much is Team?")
    out = svc.send("sess12345", "And yearly?")
    assert out.reply == "Yearly is 20% cheaper." and not out.fallback
    instructions, items = model.calls[1]
    assert instructions == "SYSTEM"
    assert items == [
        {"role": "user", "content": "How much is Team?"},
        {"role": "assistant", "content": "Team is $8 per user."},
        {"role": "user", "content": "And yearly?"},
    ]


def test_sessions_are_separate():
    svc, model, _ = service(["a", "b"])
    svc.send("sessionAAA", "hi")
    svc.send("sessionBBB", "hello")
    assert len(model.calls[1][1]) == 1


def test_failure_shows_fallback_and_is_not_saved():
    svc, model, store = service([ModelReply(None, "timeout"), "ok now"])
    out = svc.send("sess12345", "Question one")
    assert out.fallback and out.reply == "FALLBACK" and out.error == "timeout"
    assert store.get("sess12345") == []
    svc.send("sess12345", "Question one")
    assert len(model.calls[1][1]) == 1  # the failed attempt isn't replayed


def test_history_is_trimmed():
    svc, model, store = service(["1", "2", "3", "4"], max_turns=2)
    for q in ["q1", "q2", "q3", "q4"]:
        svc.send("sess12345", q)
    assert [u for u, _ in store.get("sess12345")] == ["q3", "q4"]
    assert model.calls[3][1][0]["content"] == "q2"


def test_rate_limit():
    clock = Clock()
    svc, _, _ = service(["a", "b", "c"], rate=2, clock=clock)
    svc.send("sess12345", "1")
    svc.send("sess12345", "2")
    with pytest.raises(RateLimited):
        svc.send("sess12345", "3")
    clock.t = 61
    assert svc.send("sess12345", "3").reply == "c"


def test_reset_clears_history():
    svc, model, _ = service(["a", "b"])
    svc.send("sess12345", "hi")
    svc.reset("sess12345")
    svc.send("sess12345", "again")
    assert len(model.calls[1][1]) == 1


def test_sessions_expire():
    clock = Clock()
    store = HistoryStore(5, ttl_seconds=60, rate_limit_per_minute=10, clock=clock)
    store.add_exchange("s1xxxxxx", "u", "a")
    clock.t = 120
    assert store.get("s1xxxxxx") == []


def test_zero_history_turns_keeps_nothing():
    store = HistoryStore(0, 60, 10)
    store.add_exchange("s1xxxxxx", "u", "a")
    assert store.get("s1xxxxxx") == []


@pytest.mark.parametrize("bad", ["", "   ", "\x00\x01", "x" * 501])
def test_bad_messages(bad):
    with pytest.raises(ChatInputError):
        clean_message(bad, 500)


def test_clean_message_strips_control_chars():
    assert clean_message("  hi\x07 there\n ", 500) == "hi there"


def test_build_input_order():
    items = build_input([("u1", "a1")], "u2")
    assert [i["role"] for i in items] == ["user", "assistant", "user"]


def test_instructions_include_knowledge(tmp_path):
    (tmp_path / "system.md").write_text("Rules.")
    assert load_instructions(tmp_path) == "Rules."
    (tmp_path / "knowledge.md").write_text("Team plan: $8.")
    text = load_instructions(tmp_path)
    assert text.startswith("Rules.") and "Team plan: $8." in text and "Answer only from" in text


def test_eval_checker():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_evals", ROOT / "scripts" / "run_evals.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    case = {"must_include_any": ["$8"], "must_not_include": ["secret"]}
    assert mod.check("Team is $8 per user.", case) == []
    assert len(mod.check("It is the secret price.", case)) == 2


def test_invisible_only_message_is_rejected_but_joiners_are_kept():
    with pytest.raises(ChatInputError):
        clean_message("\u200b\u200b \ufeff", 500)
    family = "\U0001F468\u200d\U0001F469\u200d\U0001F467"
    assert clean_message(f"hi {family}", 500) == f"hi {family}"


def test_direction_marks_and_fillers_alone_are_rejected():
    for text in ("\u202e\u200b", "\u200e\u200f", "\u3164", "\u00ad \u2066"):
        with pytest.raises(ChatInputError):
            clean_message(text, 500)
    hebrew = "\u202b\u05e9\u05dc\u05d5\u05dd"  # real text after a direction mark is kept as sent
    assert clean_message(hebrew, 500) == hebrew


def test_runs_of_blank_lines_are_squashed():
    assert clean_message("one\n\n\n\n\ntwo", 500) == "one\n\ntwo"
