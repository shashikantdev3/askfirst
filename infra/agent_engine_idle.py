"""Set the deployed Agent Engine agent to 0 idle instances and 1 vCPU with 2 GiB.

    uv run --extra cloud --extra agent python infra/agent_engine_idle.py            # show only
    uv run --extra cloud --extra agent python infra/agent_engine_idle.py --apply    # change it

Why: without these settings Agent Engine keeps one instance of 4 vCPU and 4 GiB ready all day
(the SDK's documented defaults). Cloud Monitoring showed 4 GiB allocated around the clock with no
requests. The first question after a quiet spell then has to start the agent (a cold start).

Only the deployment settings change: no code is rebuilt, and the resource name stays the same, so
the Gemini Enterprise registration keeps working. agent_engine/askfirst/.agent_engine_config.json
holds the same values, so the next full deploy keeps them.

To keep one instance ready again, for example before a demo: --min-instances 1 --apply
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "agent_engine" / "askfirst" / ".agent_engine_config.json"
NAME = "projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752"


def settings(min_instances: int | None = None) -> dict:
    saved = json.loads(CONFIG.read_text(encoding="utf-8"))
    return {
        "min_instances": saved["min_instances"] if min_instances is None else min_instances,
        "resource_limits": saved["resource_limits"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", default=NAME, help="the Agent Engine resource to change")
    ap.add_argument("--min-instances", type=int, choices=[0, 1], help="default: the config file")
    ap.add_argument("--apply", action="store_true", help="without it, nothing is sent")
    args = ap.parse_args()
    config = settings(args.min_instances)
    print(f"{args.name}\n{json.dumps(config, indent=2)}")
    if not args.apply:
        print("Shown only. Add --apply to change it.")
        return 0

    import agentplatform

    _, project, _, location, *_ = args.name.split("/")
    client = agentplatform.Client(project=project, location=location)
    updated = client.runtimes.update(name=args.name, config=config)
    print(f"Updated: {updated.api_resource.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
