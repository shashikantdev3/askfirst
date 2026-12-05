"""Ask the deployed AskFirst agent on Agent Engine one question and print what it does.

    uv run --extra cloud --extra agent python infra/query_agent_engine.py \
        --name projects/<project>/locations/asia-south1/reasoningEngines/<id> \
        "Can I approve a 4.2 lakh invoice from Brightline Tools?" [--out eval/results/x.md]

Prints the agent's text, its tool calls (search_policy, get_employee, propose_action,
case_summariser) and what each tool returned, so the deployment can be checked without the
Gemini Enterprise app. Typed text never commits: a proposed action comes back with a confirm
link to the AskFirst page. With --out, the same transcript is saved as Markdown.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def main() -> int:
    import agentplatform

    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="the reasoningEngines resource name")
    ap.add_argument("--out", help="also save the transcript here (Markdown)")
    ap.add_argument("question")
    args = ap.parse_args()
    parts = args.name.split("/")
    client = agentplatform.Client(project=parts[1], location=parts[3])
    agent = client.runtimes.get(name=args.name)
    lines: list[str] = []
    started = time.monotonic()
    for event in agent.stream_query(message=args.question, user_id="askfirst-smoke"):
        author = event.get("author", "")
        for part in (event.get("content") or {}).get("parts") or []:
            if part.get("text"):
                lines.append(f"**{author or 'agent'}**: {part['text'].strip()}")
            if part.get("function_call"):
                call = part["function_call"]
                lines.append(f"- tool call `{call.get('name')}` {json.dumps(call.get('args'))}")
            if part.get("function_response"):
                resp = part["function_response"]
                body = json.dumps(resp.get("response"), ensure_ascii=False)
                lines.append(f"- tool result `{resp.get('name')}`: {body[:400]}")
    seconds = round(time.monotonic() - started, 1)
    text = "\n".join(lines)
    print(text)
    print(f"\n({seconds} s)")
    if args.out:
        header = (
            f"# Query to the deployed AskFirst agent on Agent Engine\n\n"
            f"- Resource: `{args.name}`\n- Asked: {time.strftime('%Y-%m-%d %H:%M %Z')}\n"
            f"- Question: {args.question}\n- Time to full answer: {seconds} s\n\n"
            "Typed text never commits: the confirm link opens the AskFirst page, where the user "
            "presses Confirm (same gate).\n\n"
        )
        Path(args.out).write_text(header + text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
