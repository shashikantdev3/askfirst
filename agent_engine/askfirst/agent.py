"""Entry point for Agent Engine (Agent Runtime): the AskFirst text agent.

`adk deploy agent_engine` stages this folder with the `app`, `data` and `policies` packages next
to it (see infra/deploy_agent_engine.py), so the deployed agent uses the same tools, the same
confirmation gate and the same Firestore store as the voice app on Cloud Run.
"""

from app.agents.enterprise import build_root_agent

root_agent = build_root_agent()
