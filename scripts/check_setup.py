"""Check the API key, model and prompt files with one small OpenAI call.

python scripts/check_setup.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_settings
from app.llm import OpenAIChat
from app.prompt import load_instructions


def main() -> int:
    try:
        s = load_settings()
    except ValueError as exc:
        print(f"Settings problem: {exc}")
        return 1
    if s.mock:
        print("CHATBOT_MODE=mock: no OpenAI call to check. Set CHATBOT_MODE=openai.")
        return 1
    instructions = load_instructions(s.prompt_dir)
    print(f"Model: {s.openai_model}  timeout: {s.request_timeout}s  retries: {s.max_retries}")
    print(f"Instructions: {len(instructions)} characters from {s.prompt_dir}")
    chat = OpenAIChat(
        s.openai_api_key,
        s.openai_model,
        s.request_timeout,
        s.max_retries,
        s.max_output_tokens,
        base_url=s.openai_base_url or None,
    )
    reply = chat.reply(instructions, [{"role": "user", "content": "Hi, what can you help with?"}])
    if not reply.ok:
        hints = {
            "auth": "the API key was rejected",
            "permission": "this key can't use that model",
            "model_not_found": "that model name doesn't exist for this key",
            "timeout": "OpenAI didn't answer in time",
            "connection": "couldn't reach OpenAI from this machine",
            "rate_limited": "rate limit or quota reached on this key",
        }
        print(f"FAILED: {reply.error} ({hints.get(reply.error, 'see the log above')})")
        return 1
    print(f"OK in {reply.seconds:.1f}s. Sample reply:\n{reply.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
