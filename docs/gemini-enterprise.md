# AskFirst in Gemini Enterprise: deploy, register, fallback

The text channel is one ADK agent (`app/agents/enterprise.py`, packaged in `agent_engine/askfirst`): a root agent `askfirst` with three tools (`search_policy`, `get_employee`, `propose_action`) and a `case_summariser` sub-agent, on `gemini-3.5-flash`. It runs on Agent Engine (Agent Runtime) and is registered in a Gemini Enterprise app. It uses the same confirmation gate and the same Firestore store as the voice app, so typed text never commits: `propose_action` stores the pending action and returns a link to the AskFirst confirm page.

## 1. Deploy to Agent Engine (operator, about 10 minutes, no console clicks)

Costs: Agent Compute USD 0.085 per vCPU-hour and Agent Memory USD 0.009 per GiB-hour while a request runs; idle time between prompts is not billed ([pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing), checked 5 Dec 2026). Plus the model tokens of each question.

```powershell
uv sync --extra dev --extra cloud --extra eval --extra agent
```

```powershell
uv run python infra/deploy_agent_engine.py --project askfirst-hack2skill
```

It runs as the Cloud Run service account `askfirst-run`, which already has Vertex AI User, Firestore User and BigQuery roles. The last lines print the resource name, `projects/<number>/locations/asia-south1/reasoningEngines/<id>`. Check it answers:

```powershell
uv run python infra/query_agent_engine.py --name <resource-name> "Can I approve a 4.2 lakh invoice from Brightline Tools?"
```

Expected: tool calls to `get_employee` and `search_policy`, then an answer citing PRC-2.2 or PRC-5.1 and naming Ravi Menon.

If the deploy fails with a permission error on the service account: grant the Vertex AI Reasoning Engine service agent (`service-<project-number>@gcp-sa-aiplatform-re.iam.gserviceaccount.com`) the Service Account Token Creator role on `askfirst-run` (IAM, project owner), then run the deploy again.

## 2. Gemini Enterprise trial and registration (project owner, Sunday 09:30, about 15 minutes)

Order matters: trial, app, licence, agent.

1. **Start the trial.** In the Google Cloud console, project `askfirst-hack2skill`, open **Gemini Enterprise** (search bar: "Gemini Enterprise"). Choose the 30-day **Plus** trial (Standard also works; Business cannot add custom agents). Accept the trial terms yourself. If the Discovery Engine API is offered, enable it.
2. **Create the app.** Gemini Enterprise > **Create app**. Name `AskFirst`, location **global** (a global app can use an agent in asia-south1), identity provider **Google Identity**. Create.
3. **Give yourself a licence.** In the app (or Gemini Enterprise > **Manage subscriptions / licences**), assign one Plus licence to your own account. You need the Gemini Enterprise Admin role to register agents (project owners can grant it in IAM).
4. **Register the agent.** Click the app name > **Agents** > **Add agent** > **Custom agent via Agent Runtime** > **Add**.
   - Authorizations page: skip, click **Next** (the agent does not act on Google Cloud resources for the user).
   - **Agent name**: `AskFirst policy agent`
   - **Describe your agent**: `Answers Larkspur Components policy questions (spend, data sharing, travel) with clause ids, asks for the missing fact before deciding, prepares spend exceptions, compliance tickets and approval requests that the user confirms on the AskFirst page, and routes high-risk cases to a named approver. Fictional company, synthetic data.`
   - **Agent Runtime resource path**: the resource name from step 1, `projects/<project>/locations/asia-south1/reasoningEngines/<id>`.
   - **Create**.
5. **Use it.** Open the app's web app link (app overview page), pick **AskFirst policy agent** under Agents, and type: `Can I approve a 4.2 lakh invoice from Brightline Tools?`, then `Raise an approval request for it, the tooling for the press line 2 rebuild is already delivered.` The second reply ends with a confirm link; open it, press Confirm, and the request appears on the approver page.
6. **If the agent errors when called**: in IAM, grant the Discovery Engine service account (`service-<project-number>@gcp-sa-discoveryengine.iam.gserviceaccount.com`) **Vertex AI User** and **Vertex AI Viewer**, then try again.

Screenshots for the README and video (save to `docs/img/`): the Agents list with "AskFirst policy agent", the chat with the clause answer, and the confirm page after the link. Trial terms and the licence are the project owner's to accept; the agent never accepts terms.

Registration uses one unit of a daily quota; a Plus licence allows 10 agent creations per user per day.

## 3. If the trial refuses a personal Google account (fallback, stated honestly)

What we show instead, and how we describe it:

- **Agent Engine**: the same agent deployed on Agent Runtime, answering through `infra/query_agent_engine.py` and the Agent Runtime page in the console (screenshot of the resource and of a query). Wording: "deployed on Gemini Enterprise Agent Platform (Agent Runtime), ready to register in a Gemini Enterprise app"; not "running in Gemini Enterprise".
- **Evaluation**: the Gen AI evaluation service results for this agent (`eval/results/genai-eval-*.md`).
- **Registration**: this page as the exact path, with the refusal message as a screenshot, so the gap is visible and specific.
- The README, brief and video say "registered in Gemini Enterprise" only if step 2 actually worked.
