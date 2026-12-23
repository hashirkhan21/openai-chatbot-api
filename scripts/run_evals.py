"""Run the chatbot through evals/cases.json and check each reply.

Talks to a running server, so it tests the whole path (prompt, history, API):

    uvicorn app.main:create_app --factory --port 8000   # in one terminal
    python scripts/run_evals.py --url http://127.0.0.1:8000

Re-run it after every prompt change. Checks are simple text rules on purpose:
easy to read, easy to add your own users' questions to.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

import httpx

CASES = Path(__file__).resolve().parent.parent / "evals" / "cases.json"


def check(reply: str, case: dict) -> list[str]:
    low = reply.lower()
    problems = []
    want = case.get("must_include_any") or []
    if want and not any(w.lower() in low for w in want):
        problems.append(f"expected one of {want}")
    for bad in case.get("must_not_include") or []:
        if bad.lower() in low:
            problems.append(f"should not contain {bad!r}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--cases", default=str(CASES))
    args = ap.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    failed = 0
    with httpx.Client(base_url=args.url, timeout=90) as http:
        for case in cases:
            sid = uuid.uuid4().hex
            reply = ""
            for turn in case["turns"]:
                r = http.post("/api/chat", json={"session_id": sid, "message": turn})
                r.raise_for_status()
                data = r.json()
                reply = data["reply"]
                if data["fallback"]:
                    break
            problems = ["got the fallback message"] if data["fallback"] else check(reply, case)
            status = "PASS" if not problems else "FAIL"
            failed += bool(problems)
            print(f"{status}  {case['name']}")
            print(f"      Q: {case['turns'][-1]}")
            print(f"      A: {reply}")
            for p in problems:
                print(f"      ! {p}")
    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
