"""Ask the deployed AskFirst agent on Agent Engine one question and print what it does.

    uv run --extra cloud --extra agent python infra/query_agent_engine.py \
        --name projects/<project>/locations/asia-south1/reasoningEngines/<id> \
        "Can I approve a 4.2 lakh invoice from Brightline Tools?"

Prints the agent's text and its tool calls (search_policy, get_employee, propose_action), so the
deployment can be checked without the Gemini Enterprise app. Typed text never commits: a
proposed action comes back with a confirm link to the AskFirst page.
"""

from __future__ import annotations

import argparse
import json
import sys


def main() -> int:
    import agentplatform

    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="the reasoningEngines resource name")
    ap.add_argument("question")
    args = ap.parse_args()
    parts = args.name.split("/")
    client = agentplatform.Client(project=parts[1], location=parts[3])
    agent = client.runtimes.get(name=args.name)
    for event in agent.stream_query(message=args.question, user_id="askfirst-smoke"):
        for part in (event.get("content") or {}).get("parts") or []:
            if part.get("text"):
                print("agent:", part["text"])
            if part.get("function_call"):
                call = part["function_call"]
                print("tool call:", call.get("name"), json.dumps(call.get("args"))[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
