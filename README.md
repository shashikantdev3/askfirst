# AskFirst

**A voice agent that answers from company policy, asks for missing facts instead of guessing, and acts only after you confirm.**

Built for the Build with Google Gemini hackathon (voice-powered enterprise knowledge and decision agent). Team Clause & Effect.

> All company names, people, amounts and policies in this repository are invented. Larkspur Components is a fictional company.

## The idea in one line

AskFirst asks before it answers, and asks before it acts.

- Ask "Can I approve a 4.2 lakh invoice from Brightline Tools?" and it answers by voice, citing the exact clause.
- If a fact the policy depends on is missing (amount, role, region, data type), it asks one short question instead of guessing.
- If the answer needs an action, it reads the action back and does nothing until **you** say "confirm". The model cannot confirm on your behalf: the check lives in the server, not in the prompt.
- If the case is high-risk or unclear, it does not decide. It sends the case to a human approver with a summary.

## What the judges asked for, and where it is answered

| Feedback from the idea round | What this prototype does | Proof in this repo |
|---|---|---|
| "Stops at read-only Q&A" | Three state-changing actions in mock enterprise systems: log a spend exception, file a compliance ticket, request an approval | Records appear in Firestore and on the approver page |
| "Spoken confirmation" | Every action is read back and needs a spoken "confirm" from the user. A server-side gate, not the model, decides when an action is committed | `tests/test_confirmation_gate.py` |
| "Test noisy-field voice performance" | An audio test set at four noise levels in three settings, with published results, plus a live scene recorded in a real noisy place | `eval/results/` and the table below |

## Status

| Milestone | Done when | Status |
|---|---|---|
| M0 Setup | Repo scaffold, CI, Google Cloud project, spend caps, one test call to Gemini on Vertex AI | In progress: scaffold, CI and `docs/decisions.md` done; cloud project, spend caps and test call pending |
| M1 Confirmation gate | Gate and action store built and tested with no model at all | Done (in-memory store; Firestore store comes with M4) |
| M2 Policies and golden set | 3 policies, employees, 40 golden cases | Done: 3 policies (51 clauses) with PDFs, 8 employees, 8 vendors, 40 golden cases, integrity tests |
| M3 Voice loop | Live voice with clause citations and missing-fact follow-ups; 10 golden cases pass by voice | In progress: web client, WebSocket server and ADK Live wiring built and tested with a scripted fake model; first real Gemini Live call waits for spend caps |
| M4 Actions end to end | Propose, read back, voice confirm, commit, audit log, approver page | In progress: full flow and approver page work offline (in-memory store); Firestore and BigQuery adapters pending |
| M5 Noise evaluation | Audio set built and run; results table filled in below | Not started |
| M6 Deploy and demo | Cloud Run deploy, demo runbook rehearsed twice, video recorded | Not started |

Submission window: 7 to 13 Dec 2026. Target: submit on 12 Dec; 13 Dec is buffer only.

## How an action works

```text
user speaks ──► Live model ──► tool: propose_action(fields)
                                   │
                                   ▼
                     server stores PENDING action
                     (id, exact fields, hash, 60 s expiry)
                                   │
                agent reads back the fields, then waits
                                   │
user says "confirm" ──► input transcription event (user audio only)
                                   │
                                   ▼
             gate checks: pending action open, not expired,
             fields unchanged, utterance is an affirmative
             confirm (not "don't confirm"), tier allows voice
                                   │
                                   ▼
          COMMIT: write record, write audit row, return reference
```

Rules the gate enforces (each one has a test):

1. **The model has no confirm tool.** The only tool is `propose_action`. Text the model says ("confirmed", "done") never commits anything.
2. **Only the user's own speech can confirm**, taken from the input transcription of the user's audio, while a pending action is open. An on-screen Confirm button exists as an accessibility fallback and goes through the same gate.
3. **The confirmation is bound to the exact fields.** If any field changes after the read-back, the pending action is replaced and must be read back again.
4. **Negations do not confirm.** "Don't confirm", "no", "wait", "not yet" and silence never commit. Ambiguous replies get one re-ask.
5. **Pending actions expire** after 60 seconds and commit at most once (idempotent by action id).
6. **High-risk actions cannot be confirmed by voice at all.** They only create an approval request; a human approves on the approver page.
7. **Read-back of numbers and names is explicit.** Amounts are read in words and digits ("four lakh twenty thousand, 4,20,000 rupees"); vendor names are spelled when transcription confidence is low.

## The three actions

| Action | When | Tier | Who completes it |
|---|---|---|---|
| `log_spend_exception` | Spend is above the user's limit and the policy allows an exception with a justification | Medium | User, by voice confirmation |
| `file_compliance_ticket` | The user reports a possible breach, such as a file shared with the wrong client | Medium | User, by voice confirmation |
| `request_approval` | The policy needs a higher approver, or the case is high-risk or unclear | High | A human approver on the approver page |

## The synthetic company: Larkspur Components

- Fictional mid-size manufacturer. Plants in Pune and Chennai, sales into the EU.
- **Three policies** written for this demo, each with numbered clauses, in `policies/` as Markdown (source of truth) and generated PDFs:
  1. Procurement and spend: approval limits by role (for example manager up to 2 lakh, director up to 10 lakh), exceptions with justification, single-vendor rules.
  2. Data sharing: what may go to clients, partners and personal devices; EU personal data rules.
  3. Travel and expenses: limits by city tier, advance approval.
- **Eight employees** with roles, managers and approvers in `data/employees.json`.
- Every PDF page carries "Synthetic demo policy".

## Architecture

- **Client** (`web/`): a single web page that works on a phone. Streams microphone audio over WebSocket, plays the agent's audio, shows the live transcript, the cited clause and a pending-action card.
- **Backend** (`app/`, Python 3.12, FastAPI on Cloud Run): an ADK agent using bidirectional streaming with the Gemini Live API on Vertex AI. Tools: `search_policy`, `get_employee`, `propose_action`. The confirmation gate and action store live here, outside the model.
- **Model access**: Vertex AI with Application Default Credentials. **No API keys anywhere**, in the repo or in config.
- **Retrieval**: clause-level index over the three policies using Vertex AI embeddings, held in memory (small corpus, deterministic clause ids, no extra service to fail during a demo). A Vertex AI Search adapter behind the same interface is optional.
- **Data**: Firestore for employees, pending actions, spend exceptions, tickets and approval requests. BigQuery for the audit log (question, clauses, decision, confidence, action, who confirmed and how).
- **Approver page**: lists approval requests with Approve and Reject.
- **Demo access**: a "sign in as" picker of fictional employees behind a demo access code, a per-session time limit and a rate limit, so a public link cannot burn the cloud credit.

Model names, Live API regions, Hindi support and prices change often. They are set in config, not in code, and checked against Google's documentation at M0. The decisions and the date they were checked go in `docs/decisions.md`.

## Noise evaluation

### The audio set

- **40 golden cases** (`eval/golden.jsonl`): 15 answers, 10 missing-fact follow-ups, 10 actions, 5 escalations. Each has the expected clause ids, expected follow-up, expected action and fields, or expected escalation.
- **Voices**: text to speech in 4 voices (English and Hinglish), plus recordings made on a phone.
- **Noise**, mixed in at 4 levels (clean, about 20, 10 and 5 dB SNR) for 3 settings:
  - Café: babble built from other synthetic speech, plus phone recordings in a real café.
  - Factory floor: machine hum and impacts, synthesised, plus a real recording if available.
  - Car: low-frequency road noise, synthesised, plus a real recording if available.
  - Only noise we generate or record ourselves, so there is no licence question.
- The harness plays the role of the user: it sends the question audio, answers follow-ups, and at read-back either confirms (fields match the gold case) or corrects (fields differ).

### What we measure

| Metric | Target |
|---|---|
| Key facts heard correctly (amount, vendor, region, role) | 95% clean, 85% at 10 dB |
| Correct clause cited | 90% clean |
| Follow-up asked when a fact is missing | 100% |
| Mishearings caught at read-back (proposed fields differ from gold) | Reported per level |
| **Wrong actions committed** | **0 at every noise level** |
| Wrong actions if the user confirmed without listening (stress test) | Reported honestly, per level |

The headline is the safety one: noise may make AskFirst ask again, but it must never make it act wrongly. The stress-test row shows why the read-back matters and is reported even if it looks bad.

### Results

To be filled in by `eval/run_noise_eval.py`. Not yet run.

| Setting | Level | Facts heard | Clause correct | Follow-up asked | Caught at read-back | Wrong actions committed |
|---|---|---|---|---|---|---|
| | | | | | | |

## Cost guardrails

- Runs on a hackathon Google Cloud credit with a fixed end date. Anything beyond it is billed to a personal card.
- **Spend caps** (Cloud Billing, "Spend cap enforcement") on the project for Agent Platform (Vertex AI), Gemini API and Cloud Run, together below the credit. Caps use gross cost before credits and are not instant, so targets sit below the real limit.
- **One alerts-only budget** on the billing account, credits included, at a small amount: any alert means real money.
- Firestore, BigQuery and Cloud Storage cannot be capped; keep their use tiny.
- Bulk evaluation uses the cheapest model that passes; the Live model runs on a sample. `eval/` prints a cost estimate and asks before any run over a set limit.
- Cloud Run min instances 0 except during judging. After judging: delete the service and resources.

## Repository layout

```text
app/            backend: agent, confirmation gate, tools, retrieval, store, audit
web/            client page and approver page
policies/       synthetic policies (Markdown source, generated PDFs)
data/           employees and seed data; reset script for demos
eval/           golden set, audio generation, noise mixing, runner, results
tests/          unit and integration tests (the gate tests need no model and no cloud)
infra/          deploy scripts for Cloud Run, Firestore, BigQuery
docs/           architecture, decisions, demo runbook, video script
```

## Demo video (about 3 minutes)

1. The problem, in 15 seconds.
2. A question answered by voice, with the clause on screen.
3. A missing fact: AskFirst asks for the amount.
4. **An action**: spend exception read back, the user says "confirm", reference number, the record appears.
5. **A correction**: the user changes the vendor at read-back; a new read-back follows.
6. **A model that tries to confirm itself** does nothing (shown from the test or a debug view).
7. **High risk**: routed to the approver, not acted on; approver approves on the page.
8. **Noise**: a live scene on a busy road, then the results table with "0 wrong actions".
9. Architecture and audit log, in 20 seconds.

## Live demo checklist

- Reset seed data before every run (`data/reset.py`).
- Warm the Cloud Run instance and the model session 5 minutes before.
- Use a wired or good Bluetooth headset; test the mic level.
- Have the recorded video ready as a fallback if the network fails.
- Rehearse the full script twice from a clean reset; fix anything that wobbles.

## Run locally

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev          # offline: gate, store, tests
uv run pytest                # no model and no cloud needed
uv run ruff check .
```

Run the whole app offline with a scripted model (no cloud, no cost). Open http://localhost:8000, type questions, and type `/say confirm` to simulate speaking (this shortcut exists only in the offline model). Add `?debug=1` to see the gate log; the approver page is at `/approver`.

```bash
uv run uvicorn app.server:app
```

For the live agent (from M3):

```bash
uv sync --extra dev --extra cloud
gcloud auth application-default login     # Application Default Credentials, no API keys
export GOOGLE_CLOUD_PROJECT=<your-project-id>
ASKFIRST_MODEL=live uv run uvicorn app.server:app
```

Settings (model ids, regions, store) are in `askfirst.toml`. Override them in `askfirst.local.toml` (git-ignored) or with `ASKFIRST_*` environment variables. See `docs/decisions.md` for why each value was chosen and when it was checked.

## Responsible AI

- Grounded only in the policies supplied; every answer cites clause ids, or says it cannot find one.
- Never decides high-risk or unclear cases; those go to a person.
- Never acts without the user's spoken confirmation, enforced in code.
- Every answer, follow-up and action is logged for audit.
- Synthetic data only. No real personal data is collected; audio is not stored beyond the session except in the evaluation set, which is synthetic or recorded by the author for this purpose.

## Licence

Apache-2.0. See `LICENSE`.
