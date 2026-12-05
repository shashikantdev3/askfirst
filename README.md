# AskFirst

**A voice agent that answers from company policy, asks for missing facts instead of guessing, and acts only after you confirm.**

Built for the Build with Google Gemini hackathon (voice-powered enterprise knowledge and decision agent). Team Clause & Effect.

> All company names, people, amounts and policies in this repository are invented. Larkspur Components is a fictional company.

## Why it matters, in five lines

- **Problem**: employees make spend, data-sharing and travel calls every day against policies they have not read; mistakes surface later as audit findings or data incidents.
- **AskFirst**: ask by voice or in Gemini Enterprise, get the answer with the exact clause, get asked for the one fact that decides it, and have the follow-up action prepared for you.
- **Safety**: nothing changes until the user confirms in their own voice or with their own click. The model cannot confirm, and risk is decided by policy code, not by the model.
- **Adoption**: it lives where people already work (the Gemini Enterprise app, a phone link), policy owners keep the Markdown policies, and every decision lands in a BigQuery audit log.
- **Proof**: 36 spoken test runs in cafe noise down to 5 dB SNR with 0 wrong actions committed, and a measured cost of about Rs 1.84 per conversation. Details in [docs/business-case.md](docs/business-case.md).

## What is new here

1. **A confirmation the model cannot fake.** The only way to commit is the input transcription of the user's own audio, or the user's own click, checked by a server-side gate bound to the exact fields. The model has no confirm tool; its words are logged and ignored. A test model that tries to confirm itself commits nothing (`ASKFIRST_MODEL=selfconfirm`).
2. **Risk decided by policy, not by the model.** The server computes the tier from the employee record and the vendor master (exception ceiling, unapproved or high-risk vendor, exceptions used). The model cannot talk an action down to a lower tier.
3. **Honest noise results.** Café, factory and car noise at four levels, with a stress row that shows what would happen if a user confirmed without listening.

## How it works in one line

AskFirst asks before it answers, and asks before it acts.

- Ask "Can I approve a 4.2 lakh invoice from Brightline Tools?" and it answers by voice, citing the exact clause.
- If a fact the policy depends on is missing (amount, role, region, data type), it asks one short question instead of guessing.
- If the answer needs an action, it reads the action back and does nothing until **you** say "confirm". The model cannot confirm on your behalf: the check lives in the server, not in the prompt.
- If the case is high-risk or unclear, it does not decide. It sends the case to a human approver with a summary.

## What the judges asked for, and where it is answered

| Feedback from the idea round | What this prototype does | Proof in this repo |
|---|---|---|
| "Stops at read-only Q&A" | Three state-changing actions in mock enterprise systems: log a spend exception, file a compliance ticket, request an approval | Records appear in Firestore, on the page and on the approver page |
| "Spoken confirmation" | Every action is read back and needs a spoken "confirm" from the user. A server-side gate, not the model, decides when an action is committed | `tests/test_confirmation_gate.py` |
| "Test noisy-field voice performance" | An audio test set at four noise levels in three settings, with published results, plus a live scene recorded in a real noisy place | `eval/results/` and the table below |

## Plan and status

Priorities: P0 must ship; P1 if P0 is done; P2 only with spare time.

| # | Pri | Milestone | Done when | Status |
|---|---|---|---|---|
| M0 | P0 | Setup | Scaffold, CI, cloud project, spend caps, first Gemini call | Done |
| M1 | P0 | Confirmation gate | Gate and store tested with no model | Done |
| M2 | P0 | Policies and golden set | 3 policies, employees, vendors, 40 golden cases | Done |
| M3 | P0 | Live voice loop | Gemini Live answers with clause ids and asks for missing facts; golden cases by voice | Done: 9 action cases by voice, all correct when clean |
| M4 | P0 | Actions on Firestore and BigQuery | Propose, read back, confirm, commit, audit, approver page with summaries | Done: gate commit on Firestore and audit to BigQuery verified on the cloud project |
| M5 | P0 | Cloud Run with demo guards | Public link with access code, limits, seeded reset | Deployed in asia-south1; a spoken action committed over the public link (5 Dec) |
| M6 | P0 | Noise evaluation | Audio set built and run; results table below filled from a real run | Done for the cafe subset (36 runs, 0 wrong actions) |
| M7 | P0 | Runbook and video | `docs/demo-runbook.md` rehearsed twice; 90 to 120 s video | Drafts written |
| M8 | P1 | Agent Search grounding | Data store with one chunk per clause; citations unchanged | Not started |
| M9 | P1 | Gemini Enterprise channel | Text agent on Agent Engine, registered in a Gemini Enterprise app | Agent and confirm hand-off built and tested offline; licence question open |
| M10 | P1 | Gen AI evaluation service | Golden set scored by Google's evaluation service and by our runner | Not started |
| M11 | P2 | Extras | Model Armor input screening, Cloud Trace, Hindi | Not started |

Submission deadline: 6 Dec 2026, 11:59 PM IST. Everything after P0 is cut or best effort.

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
7. **Read-back of numbers and names is explicit.** Amounts are spoken in words ("four lakh twenty thousand rupees") and shown in digits on the card (Rs 4,20,000); a vendor that is not an exact match in the vendor master is spelled out letter by letter.

## The three actions

| Action | When | Tier | Who completes it |
|---|---|---|---|
| `log_spend_exception` | Spend is above the user's limit and the policy allows an exception with a justification | Medium | User, by voice confirmation |
| `file_compliance_ticket` | The user reports a possible breach, such as a file shared with the wrong client | Medium | User, by voice confirmation |
| `request_approval` | The policy needs a higher approver, or the case is high-risk or unclear | High | A human approver on the approver page |

## Architecture and agents

```mermaid
flowchart LR
  subgraph Channels
    V["Voice web app (phone or laptop)"]
    GE["Gemini Enterprise app"]
  end
  subgraph CR["Cloud Run: AskFirst server"]
    WS["WebSocket session"]
    G{{"Confirmation gate<br/>(server code, not a model)"}}
    CP["Confirm page and approver page"]
  end
  subgraph AP["Gemini Enterprise Agent Platform"]
    LIVE["Root agent, voice<br/>ADK + Gemini Live (gemini-3.8-live)"]
    AE["Root agent, text<br/>ADK on Agent Engine"]
    SUM["Case-summariser agent<br/>(gemini-3.1-flash-lite)"]
    SEARCH["Agent Search data store<br/>policy clauses with ids"]
  end
  FS[("Firestore<br/>pending actions, records")]
  BQ[("BigQuery<br/>audit log")]

  V <--> WS <--> LIVE
  GE <--> AE
  LIVE -- "search_policy / get_employee / propose_action" --> G
  AE -- "same three tools" --> G
  LIVE -.-> SEARCH
  AE -.-> SEARCH
  AE -- "case_summariser tool" --> SUM
  G -- "after an approval request" --> SUM
  WS -- "user's own speech (input transcription)" --> G
  CP -- "user's own click" --> G
  G --> FS
  G --> BQ
```

- **Root agent** (one definition, two channels): retrieves clauses (`search_policy`), detects missing facts (`facts_needed`, from a rule table in `app/policy/facts.py`), proposes actions (`propose_action`) and escalates (`request_approval`). Voice runs on Gemini Live through ADK bidi-streaming; text runs on Agent Engine and is registered in the Gemini Enterprise app.
- **Case-summariser agent**: writes the neutral summary the approver reads. It runs after submission, off the voice path, so it adds no latency.
- **Confirmation gate** (`app/gate/`): the only code that can commit. It is not an agent and has no model in it.
- **In Gemini Enterprise, typed text never commits.** The agent prepares the action and gives a confirm link; the user presses Confirm on the AskFirst page, through the same gate. Approval requests go to the approver page.
- **Grounding**: an Agent Search data store over the policies with one chunk per clause, so every citation is a clause id. The in-memory index is the offline and test fallback.
- **Model access**: Vertex AI (Agent Platform) with Application Default Credentials. No API keys anywhere.
- **Demo access**: a "sign in as" picker of fictional employees behind a demo access code, a per-session time limit and a sessions-per-hour limit, so a public link cannot burn the cloud credit.

Model names, regions and prices change often. They live in `askfirst.toml` and are checked against Google's documentation in `docs/decisions.md`, with dates.

## The synthetic company: Larkspur Components

- Fictional mid-size manufacturer. Plants in Pune and Chennai, sales into the EU.
- **Three policies** written for this demo, each with numbered clauses, in `policies/` as Markdown (source of truth) and generated PDFs:
  1. Procurement and spend: approval limits by role (for example manager up to 2 lakh, director up to 10 lakh), exceptions with justification, single-vendor rules.
  2. Data sharing: what may go to clients, partners and personal devices; EU personal data rules.
  3. Travel and expenses: limits by city tier, advance approval.
- **Eight employees** with roles, managers and approvers in `data/employees.json`.
- Every PDF page carries "Synthetic demo policy".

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

### Results (real run, 5 Dec 2026)

Gemini Live (`gemini-3.8-live`, asia-south1) through the same session and gate as the web app. The harness speaks the 9 English action cases (synthetic Indian-English voice) with cafe babble mixed in, waits for the read-back, then says "Confirm" if the fields match the gold case or "No, cancel it" if not, and answers one follow-up question if asked. Raw rows: [`eval/results/noise-live-20261205-154902.jsonl`](eval/results/noise-live-20261205-154902.jsonl).

| Setting | Level | Runs | Key facts heard | Clause correct | Correct action committed | Asked again instead of acting | Wrong actions committed | Stress: wrong if confirmed without listening |
|---|---|---|---|---|---|---|---|---|
| Cafe babble | clean | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Cafe babble | 20 dB | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Cafe babble | 10 dB | 9 | 8/9 | 8/8 | 8/9 | 1 | **0** | 0 |
| Cafe babble | 5 dB | 9 | 6/9 | 8/8 | 6/9 | 3 | **0** | 0 |

- **0 wrong actions committed in 36 spoken runs.** At 10 and 5 dB, noise made AskFirst ask again (for the vendor it did not catch, or for a clear "confirm") instead of acting.
- The stress column is 0 in this run: no read-back had wrong fields. It is kept because it is the number that would show the damage if a user confirmed without listening.
- Scope cut for the deadline: one noise setting (cafe), 9 action cases, one voice. Factory and car noise, Hinglish and phone recordings are not run yet.
- Measured cost: about USD 0.022 (Rs 1.84) per conversation, from real token counts (`eval/cost.py`).
- Earlier development runs of the harness (before the server learned to fill the spend and ticket category itself) are not included; this table is the first complete run after that fix.

## Cost guardrails

- Runs on a hackathon Google Cloud credit with a fixed end date. Anything beyond it is billed to a personal card.
- **Spend caps** (Cloud Billing, "Spend cap enforcement") on the project for Agent Platform (Vertex AI), Gemini API and Cloud Run, together below the credit. Caps use gross cost before credits and are not instant, so targets sit below the real limit.
- **One alerts-only budget** on the billing account, credits included, at a small amount: any alert means real money.
- Firestore, BigQuery, Cloud Storage and Agent Search cannot be capped (alerts only); keep their use tiny. Agent Search stays inside its free 10,000 queries a month.
- Bulk evaluation uses the cheapest model that passes; the Live model runs on a sample. `eval/` prints a cost estimate and asks before any run over a set limit.
- Cloud Run min instances 0 except during judging. After judging: delete the service and resources.

## Demo video (90 to 120 seconds)

Full script with timings: [docs/video-script.md](docs/video-script.md).

| Time | Scene |
|---|---|
| 0 to 10 s | The problem |
| 10 to 35 s | Answer with its clause, then a missing-fact question |
| 35 to 65 s | Action read back, spoken "confirm", the record appears |
| 65 to 80 s | Noise scene and the results table |
| 80 to 100 s | The same agent inside Gemini Enterprise; architecture |
| 100 to 120 s | Impact numbers and close |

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

## Responsible AI

- Grounded only in the policies supplied; every answer cites clause ids, or says it cannot find one.
- Never decides high-risk or unclear cases; those go to a person.
- Never acts without the user's spoken confirmation, enforced in code.
- Every answer, follow-up and action is logged for audit.
- Synthetic data only. No real personal data is collected; audio is not stored beyond the session except in the evaluation set, which is synthetic or recorded by the author for this purpose.

## Licence

Apache-2.0. See `LICENSE`.
