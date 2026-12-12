"""Deploy the AskFirst text agent to Agent Engine (Agent Runtime) with ADK.

    uv sync --extra cloud --extra agent
    uv run python infra/deploy_agent_engine.py --project <project-id>

It stages agent_engine/askfirst (root_agent) with the app, data and policies folders, so the
deployed agent runs the same tools, gate and Firestore store as the voice app. It runs as the
Cloud Run service account (askfirst-run), which already has the Vertex AI, Firestore and
BigQuery roles; the person deploying needs Service Account User on it (project owners have it).
Re-running updates the same instance (matched by display name) and applies the settings in
agent_engine/askfirst/.agent_engine_config.json: 0 idle instances, 1 vCPU, 2 GiB. To change only
those settings, without a build, use infra/agent_engine_idle.py.

Deployed instance (6 Dec 2026):
projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--region", default="asia-south1")
    args = ap.parse_args()
    adk = shutil.which("adk") or str(Path(sys.executable).parent / "adk")
    cmd = [
        adk, "deploy", "agent_engine",
        "--project", args.project,
        "--region", args.region,
        "--display_name", "AskFirst policy agent",
        "--update_if_exists",
        "--python_version", "3.12",
        "--extra_packages", str(ROOT / "app"),
        "--extra_packages", str(ROOT / "data"),
        "--extra_packages", str(ROOT / "policies"),
        "--extra_packages", str(ROOT / "askfirst.toml"),
        str(ROOT / "agent_engine" / "askfirst"),
    ]  # fmt: skip
    print(" ".join(cmd))
    print(
        "\nBuilding and deploying on Agent Engine: this takes 5 to 15 minutes, mostly with no "
        "output. Do not press Ctrl+C. The resource name is printed at the end.\n",
        flush=True,
    )
    # ADK asks once whether to share usage telemetry; answer no, so the deploy never waits on
    # a prompt. (Change it any time with `adk telemetry enable`.)
    return subprocess.run(cmd, cwd=ROOT, input="n\n", text=True).returncode


if __name__ == "__main__":
    sys.exit(main())
