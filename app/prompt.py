"""Builds the instructions sent to the model.

prompts/system.md holds how the bot behaves. prompts/knowledge.md (optional)
holds the facts it may answer from: product, hours, policies, links. Edit the
two files to fit your app; no code change is needed.
"""

from __future__ import annotations

from pathlib import Path


def load_instructions(prompt_dir: Path) -> str:
    system = (prompt_dir / "system.md").read_text(encoding="utf-8").strip()
    knowledge_file = prompt_dir / "knowledge.md"
    if knowledge_file.is_file():
        knowledge = knowledge_file.read_text(encoding="utf-8").strip()
        if knowledge:
            system += (
                "\n\n# Reference information\n"
                "Answer only from this information. If it does not cover the question, "
                "say you don't know and offer the contact option.\n\n" + knowledge
            )
    return system


def build_input(history: list[tuple[str, str]], message: str) -> list[dict]:
    """The conversation as Responses API input items, oldest first."""
    items: list[dict] = []
    for user_text, assistant_text in history:
        items.append({"role": "user", "content": user_text})
        items.append({"role": "assistant", "content": assistant_text})
    items.append({"role": "user", "content": message})
    return items
