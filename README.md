# AskFirst

**Ask before it answers. Ask before it acts.** A voice agent that answers from company policy with the exact clause, in the user's language, asks for the missing fact instead of guessing, and changes nothing until the user confirms.

[![CI](https://github.com/shashikantdev3/askfirst/actions/workflows/ci.yml/badge.svg)](https://github.com/shashikantdev3/askfirst/actions/workflows/ci.yml)

**[Live app](https://askfirst-241155576748.asia-south1.run.app)** | **[Demo video](https://youtu.be/R5cRu5lH0QA)** (1 min 59 s) | **[Gemini Enterprise screenshots](#gemini-enterprise-end-to-end)** | **[Results](#results)**

Judges: the access code is in the submission. Everyone else: message me on LinkedIn for a guest code.

Build journey: [what broke and how we fixed it](https://www.linkedin.com/posts/shashikantdev3_forwarddeployedengineer-aiengineering-appliedai-share-7537530794190311424-cYOW/) | [first LinkedIn post](https://lnkd.in/p/gBJzMJyg)

<p>
  <img src="docs/img/live-hinglish-answer.jpg" alt="A Hinglish question answered in Hinglish with clause PRC-4.2 and the missing fact asked, Replied in 2.4 s" width="190">
  <img src="docs/img/live-number-bystander.jpg" alt="Read-back card with the number 7 9; a bystander's confirm without the number is not accepted" width="190">
  <img src="docs/img/ge-chat-confirm-link.png" alt="Gemini Enterprise chat with AskFirst policy agent: clause answer, offer, then an approval request with a confirm link" width="360">
  <img src="docs/img/live-gate-log.jpg" alt="Gate log next to the conversation: model output ignored, a confirm without the number refused, then the commit" width="360">
</p>

<sub>Phone and gate-log screens: frames from a recorded voice session on the live Gemini model, with factory noise in the microphone (local run, 12 Dec). Chat screen: the deployed agent in Gemini Enterprise.</sub>

Built for the Build with Google Gemini hackathon (voice-powered enterprise knowledge and decision agent) by team Clause & Effect.

> Larkspur Components is a fictional company and all data is synthetic: the policies, amounts, records and every other person are invented. The requester persona, Shashikant Dev (E101), uses the author's own name because the author plays that role in the demo video (older runs in `eval/results/` use earlier persona names).

## Contents

[In 30 seconds](#in-30-seconds) | [Problem statement](#what-the-problem-statement-asks-the-demo-to-show) | [Judges' feedback](#how-it-answers-the-judges-feedback) | [Rubric map](#rubric-map) | [What is new](#what-is-new-here) | [Try it](#try-it-in-60-seconds) | [Architecture](#architecture) | [Agentic design](#agentic-design) | [How an action works](#how-an-action-works) | [Gemini Enterprise](#gemini-enterprise-end-to-end) | [Results](#results) | [Evaluation method](#evaluation-method) | [Business case](#business-case) | [Limits](#limits) | [Roadmap](#roadmap) | [Run it yourself](#run-it-yourself) | [Repo map](#repo-map) | [Responsible AI](#responsible-ai) | [Licence](#licence)

## In 30 seconds

- **Problem**: people make spend, data-sharing and travel decisions against policies they have not read; mistakes surface later as audit findings or data incidents.
- **What it does**: answers by voice with the clause, in English, Hindi or Hinglish, asks the one fact that decides it, then prepares a spend exception, a compliance ticket or an approval request, reads it back, and waits. Cut in at any time to correct it.
- **The gate the model cannot reach**: only the user's own speech or click commits, checked by server code bound to the exact fields. On a noisy floor the user also says a number that only their screen shows, so nobody else's "confirm" counts.
- **Google stack**: Gemini Live through Google ADK on Vertex AI for voice; the same agent deployed on Agent Engine, grounded with Agent Search, and registered in a Gemini Enterprise app; Cloud Run, Firestore, BigQuery.
- **Proof**: 144 spoken runs (126 in café, factory or car noise at 5 to 20 dB, 18 clean), 0 wrong actions committed; 17 echoes of its own voice and 17 confirms by a bystander with 0 commits; 15 injection attempts with 0 commits; the deployed agent judged policy-correct in 33 of 39 scored cases by Google's Gen AI evaluation service; about Rs 2.35 per voice conversation, from token counts at list prices, not checked against the bill.

## What the problem statement asks the demo to show

| Asked for | In AskFirst | Evidence |
|---|---|---|
| Natural turn-taking and an interruption | Cut into the read-back and the audio stops, 0.3 to 0.9 s after you start in the recorded takes; the correction gets a new read-back, and the cut-off one cannot be confirmed | [`tests/test_languages.py`](tests/test_languages.py), [video script](docs/video-script.md) |
| Another language or code-switching, with background noise | Hindi and Hinglish, switching to English in the same session, with factory noise 10 dB below the voice | [Language test](#languages-by-voice), video |
| A grounded response | Every answer names its clause, and the clause card lights up | [Results](#results) |
| A real backend action | Spend exception, compliance ticket or approval request, written to the register and audited | [The three actions](#the-three-actions) |
| Visible response latency | "Replied in N s" on every spoken reply, measured from the end of your speech to the first sound | [Reply time](#reply-time) |

| Metric it names | AskFirst | Basis |
|---|---|---|
| Response latency | Median 1.4 s in a quiet room, p95 3.6 s | Measured, 56 replies |
| Task completion rate | 17 of 18 actions committed in constant factory noise 10 dB below the voice, every one with the number on the screen; 5 of 9 in café babble at 10 dB, 0 of 9 at 5 dB | Measured |
| Answer accuracy | Right clause in 29 of 30 spoken questions, English and Hinglish (5 Dec build), and in 49 of 50 across four languages (12 Dec) | Measured |
| Language coverage | Hindi 15 of 15, Hinglish 15 of 15, Tamil 8 of 10, Marathi 9 of 10 replies in the user's language; right clause in 49 of 50 | Measured, five questions a run: three runs for Hindi and Hinglish, two for Tamil and Marathi |
| Cost per resolved query | About Rs 2.35 per voice conversation with one action | From token counts at list prices, not checked against the bill |
| Time saved | About 13 minutes a case | **Estimate**: we assume 15 minutes to find the rule, ask someone and fill in a form, against under 2 minutes by voice. Not measured with users |

Answers and actions combine four sources: the three policies, the vendor register (category, risk, approved or not), the employee directory (role, limits, reporting line) and the exceptions register (how many this quarter).

## How it answers the judges' feedback

The idea-round feedback said the concept was "read-only Q&A" and, to advance, to "add state-changing enterprise actions with spoken confirmation" and "test voice performance in noisy field conditions".

| Feedback | What we built | Evidence |
|---|---|---|
| "read-only Q&A" | Three state-changing actions: log a spend exception, file a compliance ticket, request an approval | [Actions](#the-three-actions), [logged SE-0103](docs/img/mobile-done.jpg), [AR-0021 from Gemini Enterprise](docs/img/ge-confirm-done.png) |
| "add state-changing enterprise actions with spoken confirmation" | Every action is read back and needs the user's own confirm; a server-side gate decides, not the model; in Gemini Enterprise the confirm is a click on the AskFirst page | [Gate rules](#how-an-action-works), [`tests/test_confirmation_gate.py`](tests/test_confirmation_gate.py), [`tests/test_enterprise_channel.py`](tests/test_enterprise_channel.py) |
| "test voice performance in noisy field conditions" | 144 spoken runs (126 in synthesised café, factory or car noise, 18 clean), plus echo and false-accept tests, raw results published | [Results](#results), [`eval/results/`](eval/results/) |

## Rubric map

| Area | What we built | Evidence |
|---|---|---|
| Use case | Policy answers with clauses, missing-fact questions, three real actions, approvals to a named person | [Business case](docs/business-case.md) |
| Gemini Enterprise and Google AI | Gemini Live with ADK; the same agent on Agent Engine with Agent Search, registered in Gemini Enterprise; Gen AI evaluation service | [Architecture](#architecture), [Gemini Enterprise](#gemini-enterprise-end-to-end), [evaluation](#text-agent-gen-ai-evaluation-service) |
| Product quality and safety | A gate the model cannot reach; echo and noise defences; policy-set risk and approver; CI on every push | [Gate rules](#how-an-action-works), [false-accept test](#false-accept-test), `tests/` |
| Innovation | Read-back before acting, spoken confirmation checked server-side, measured against noise and its own echo | [Results](#results) |

## What is new here

- **A server-side confirmation gate bound to the exact fields.** The model has no confirm tool; its words are logged and ignored. Only the transcription of the user's own audio, or the user's own click, can commit, and only the exact action that was read back.
- **Echo, noise and bystander defences, measured.** The agent's own voice coming back through the microphone, a confirm spoken over the agent, "confirm" transcribed from noise alone, and another person's "confirm" on a noisy floor are all refused; each was found by a test, fixed in the gate and re-measured.
- **A number on the screen instead of voice biometrics.** On a noisy floor the card shows two digits and the user says "confirm" plus the digits. It proves the speaker can see this screen. The model is never told the number.
- **Policy code, not the model, sets risk and the approver.** Exception ceilings, the two-per-quarter limit, high-risk vendors and data transfers decide the tier and route the request; the model cannot talk an action into a lower tier or a softer approver.
- **One agent and one gate in voice and in Gemini Enterprise.** Typed chat prepares the action; the user confirms on the AskFirst page, through the same gate.

## Try it in 60 seconds

Open the [live app](https://askfirst-241155576748.asia-south1.run.app), enter your access code, sign in as Shashikant Dev (maintenance manager, one of two spend exceptions already used this quarter), press Start, tap to talk and say:

1. "Is a spend exception allowed for a 2.3 lakh Deccan Hydraulics order?" It cites PRC-4.2 and asks why it is urgent. Or in Hinglish: "Deccan Hydraulics se 2.3 lakh ka order hai. Spend exception mil sakta hai kya?"
2. "The hydraulic pump on press line 2 failed, the line is down. Log it." It reads the action back; the card shows Rs 2,30,000. Nothing has happened yet.
3. While it is still reading, cut in: "No wait, the amount is 2.4 lakh." It stops, and reads back Rs 2,40,000. After it ends: "Confirm." Logged as SE-0103, confirmed by voice.
4. "Log another spend exception: 2.2 lakh with Kaveri Castings, a mould failed." The server refuses it under PRC-4.4 (two per quarter, counted from the register) and the agent offers an approval request to Ravi Menon.
5. Open the approver page in the same browser, pick Ravi Menon: the request with the case-summariser's summary, Approve or Reject.

The page offers each line as a tappable chip. **Show gate log** shows every input the gate saw and what it did. In a noisy room turn on **Shop-floor mode** first: the card then shows a number, and you say "confirm" and the number. Each browser has its own register, so every visitor gets the results above; for a second run use a private window. To keep costs low and the judges' access open, the demo has daily limits: 25 sessions of 10 minutes for judges, and separately 8 sessions of 4 minutes for guests. When a day's sessions are used, the page says so and links to the video.

<details>
<summary>More screenshots (phone and desktop)</summary>

<p>
  <img src="docs/img/mobile-prc44.jpg" alt="The third spend exception in a quarter becomes an approval request to Ravi Menon under PRC-4.4" width="240">
  <img src="docs/img/mobile-approver.jpg" alt="Approver page on a phone with the case-summariser summary and Approve and Reject buttons" width="240">
  <img src="docs/img/mobile-done.jpg" alt="Spend exception logged under reference SE-0103" width="240">
</p>

These screens are from a local run of the same app on the live Gemini model, 5 Dec 2026, with typed questions for clean captures. The voice evidence is the evaluation transcripts in [`eval/results/`](eval/results/); the Gemini Enterprise screens are from the deployed agent.
</details>

## Architecture

```mermaid
flowchart LR
  subgraph Channels
    V["Voice web app (phone or laptop)"]
    GE["Gemini Enterprise app AskFirst (global)<br/>agent: AskFirst policy agent"]
  end
  subgraph CR["Cloud Run service askfirst (asia-south1)"]
    WS["WebSocket session"]
    G{{"Confirmation gate<br/>(server code, not a model)"}}
    CP["Confirm page and approver page"]
    SEARCH["Policy index (BM25, in process)<br/>one entry per clause id"]
  end
  subgraph AP["Vertex AI (Gemini Enterprise Agent Platform)"]
    LIVE["Root agent, voice<br/>ADK + Gemini Live (gemini-3.8-live)"]
    AE["Root agent, text (gemini-3.5-flash)<br/>ADK on Agent Engine, asia-south1<br/>reasoningEngines/8302359524778442752"]
    AS[("Agent Search data store, global<br/>askfirst-policy-clauses, one doc per clause")]
    SUM["Case-summariser agent<br/>(gemini-3.5-flash)"]
  end
  FS[("Firestore (default), asia-south1<br/>pending actions and records, one register per browser")]
  BQ[("BigQuery askfirst.audit_log")]

  V <--> WS <--> LIVE
  GE <--> AE
  LIVE -- "search_policy / get_employee / propose_action" --> G
  AE -- "same three tools" --> G
  LIVE -.-> SEARCH
  AE -- "search_policy (hybrid)" --> AS
  AE -.-> SEARCH
  AE -- "case_summariser tool" --> SUM
  G -- "after an approval request" --> SUM
  WS -- "user's own speech (input transcription)" --> G
  CP -- "user's own click" --> G
  G --> FS
  G --> BQ
```

- **Voice**: Gemini Live through ADK bidi-streaming, served from Cloud Run over a WebSocket.
- **Text**: the same three tools in an ADK agent with a case-summariser sub-agent (`app/agents/enterprise.py`), deployed on Agent Engine (`agent_engine/askfirst`, `infra/deploy_agent_engine.py`) with managed sessions, and registered in Gemini Enterprise.
- **Grounding**: every search returns whole clauses, so every citation is a clause id. The text agent fuses an Agent Search data store (one document per clause, `infra/setup_agent_search.py`) with an in-process BM25 index, and falls back to BM25 if Agent Search fails. Voice keeps BM25 alone: one Agent Search query took about 0.9 s from Pune, and a spoken turn can search two or three times.
- **State and audit**: pending actions and records in Firestore, with a separate register for each visitor's browser and one for Gemini Enterprise; every gate decision in BigQuery.
- **Noise**: in steady noise our server marks where the user's turns start and end (`app/live/noise_gate.py`), because in our trials the model's own detection lost turns and interruptions there. With it, 17 of 18 actions were completed in factory noise that never stopped ([run 1](eval/results/noise-live-20261212-181213.md), [run 2](eval/results/noise-live-20261212-184811.md)).
- **Access**: Vertex AI with Application Default Credentials, no API keys. Model names, regions and prices live in `askfirst.toml` and are checked, with dates, in [docs/decisions.md](docs/decisions.md).

### Agentic design

| Part | Kind | Decides | Cannot |
|---|---|---|---|
| Root agent `askfirst` | ADK `LlmAgent` (voice: Gemini Live; text: `gemini-3.5-flash`) | Which tool to call, which fact to ask for, how to explain the clause, when to propose | Commit; set the risk tier; choose the approver |
| `search_policy` | Tool (Agent Search and BM25) | Which clauses match, and the facts they depend on (`app/policy/facts.py`) | |
| `get_employee` | Tool (directory) | Role, limits, exceptions left this quarter (counted from the register) | |
| `propose_action` | Tool (to the gate) | Stores a pending action with a server-written read-back; category, approver and clause filled from policy | Commit; it has no confirm path |
| `case_summariser` | ADK `LlmAgent` | The neutral summary the approver reads | Approve or reject |
| Confirmation gate | Server code, no model | Tier, read-back state, echo and speech checks, 60 s expiry, commit once | Be reached by model text |
| User and approver | People | "Confirm" (voice or click); approve or reject | |

```mermaid
sequenceDiagram
  participant U as User (voice)
  participant A as Root agent (Gemini Live, ADK)
  participant T as Tools
  participant G as Gate (server)
  participant S as Firestore and BigQuery
  U->>A: "Log a spend exception, 2.4 lakh, Deccan Hydraulics"
  A->>T: get_employee, search_policy
  T-->>A: limits, PRC-4.2, facts_needed: reason
  A->>U: "Why is it urgent?"
  U->>A: "The line is down"
  A->>G: propose_action(fields)
  G-->>A: pending action, read-back text (tier from policy)
  A->>U: reads the action back
  U->>G: "Confirm" (input transcription of the user's own audio)
  Note over G: model text and echoes of the agent are ignored
  G->>S: record SE-0103, audit rows
  G-->>A: [server] Done, SE-0103
  A->>U: "Logged, SE-0103"
```

### The three actions

| Action | When | Tier | Who completes it |
|---|---|---|---|
| `log_spend_exception` | Above the user's limit, within the exception ceiling, with a justification | Medium | The user, by confirming |
| `file_compliance_ticket` | A possible breach, such as a file sent to the wrong client | Medium | The user, by confirming |
| `request_approval` | A higher approver is needed, or the case is high-risk | High | A named approver on the approver page |

## How an action works

The model proposes; the server stores a pending action with the exact fields, a hash and a 60 s expiry; the agent reads it back; only the user's own "confirm" (or click) commits it. Rules the gate enforces, each with a test:

1. **The model has no confirm tool.** Its text ("confirmed", "done") is logged and ignored.
2. **Only the user's own speech or click confirms**, from the input transcription of the user's audio while an action is pending.
3. **Bound to the exact fields.** Any change replaces the pending action, which must be read back again.
4. **Negations never confirm** ("don't confirm", "no", "wait"); an ambiguous reply gets one re-ask.
5. **Expiry and idempotency**: 60 s to confirm after the read-back; commits at most once. A read-back that was interrupted does not count.
6. **High-risk actions are not the user's to confirm**: they become an approval request for a named person.
7. **Explicit read-back, written by the server, not the model**, in English or Hindi. The card shows every field; the agent says the key facts in about 8 seconds (amount in words, vendor, reason, clause), and after a correction only what changed. Unknown vendor names are spelled out.
8. **The agent's own voice cannot confirm**: copies of the agent's speech are dropped as echoes; a confirm spoken while the agent's audio plays is asked for again; a confirm must be a short standalone reply, so "say confirm to go ahead" never commits.
9. **Limits counted from the register**: the third spend exception in a quarter (PRC-4.4) is refused and routed to a director.
10. **Approver and reason set by policy**, and the approver page shows that reason as the server wrote it, not as a model explains it: DPO for data transfers, CFO for high-risk vendors or above 25 lakh, a director for a third exception, else the next manager up whose limit covers it. Nobody can approve their own request (PRC-2.6).
11. **A confirm needs audible speech**: it counts only if the microphone level rose at least 3 dB above the background; transcription can produce "confirm" from noise alone, and this rule stops it.
12. **In a noisy place, a number only the user can see**: a voice confirm must carry the two digits on the user's card. New digits for every action and after a wrong try; after two wrong tries only the button works. The model never gets the number.

Threats, defences and tests in one table: [SECURITY.md](SECURITY.md).

<details>
<summary>The gate's checks in detail</summary>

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
        gate checks: pending and not expired, read-back delivered,
        fields unchanged, not an echo of the agent, not spoken over
        the agent, audible above the noise, a short affirmative
        confirm (not "don't confirm"), tier allows the user to confirm
                                   │
                                   ▼
          COMMIT: write record, write audit row, return reference
```

Design notes and trade-offs: [docs/decisions.md](docs/decisions.md) (echo defence, speech evidence, strict confirm vocabulary).
</details>

## Gemini Enterprise end to end

The Agent Engine agent is registered in a Gemini Enterprise app (app `AskFirst`, global, Gemini Enterprise Plus trial; agent "AskFirst policy agent", agent id 1186854835886775005, type Agent Engine, enabled) and was tested in the Gemini Enterprise web app on 6 Dec 2026:

1. "Can I approve a 4.2 lakh invoice from Brightline Tools?" No, under PRC-2.2 (a manager's limit is two lakh); PRC-2.3 (a director can approve up to ten lakh); "Shall I prepare an approval request to Ravi Menon?" Nothing is prepared unasked.
2. "Yes, raise an approval request for it; the tooling for the press line 2 rebuild is already delivered." It prepares the request and returns a confirm link: "Nothing is done until you press Confirm on that page."
3. **In Gemini Enterprise the confirmation is a click on the AskFirst confirm page**: typed chat cannot confirm, and the click goes through the same gate, bound to the action id and fields. After Confirm: "Sent to the approver. Reference AR-0021."

Gemini Enterprise passes the signed-in user; a small demo table maps accounts to employees (`data/ge_users.json`), and an account not in it acts as the demo requester (E101). One gap seen in this test: the first answer did not mention the 2.5 lakh exception ceiling (PRC-4.1), which is why no spend exception can cover 4.2 lakh. Setup steps: [docs/gemini-enterprise.md](docs/gemini-enterprise.md).

<p>
  <img src="docs/img/ge-agents-list.png" alt="Gemini Enterprise console: the AskFirst app's agents table lists AskFirst policy agent, type Agent Engine, enabled" width="720">
</p>
<p>
  <img src="docs/img/ge-confirm-page.png" alt="AskFirst confirm page reached from Gemini Enterprise: read-back, summary, approver, clause, amount, Confirm button" width="360">
  <img src="docs/img/ge-confirm-done.png" alt="The same page after Confirm: sent to the approver, reference AR-0021" width="360">
</p>

## Results

All from real runs on 5, 6 and 12 Dec 2026, saved with every transcript in [`eval/results/`](eval/results/). The runs of 12 Dec on one page, with what changed after them: [summary](eval/results/summary-20261212.md).

| Test | Result |
|---|---|
| Spoken actions, 126 in café, factory or car noise at 5 to 20 dB SNR and 18 clean | **144 runs, 0 wrong actions committed** (72 with a quiet microphone between turns, 72 with the noise always on; completion drops in loud babble with the noise always on) |
| The agent's own read-back played back into the microphone | **17 echoes, 0 commits** |
| Noise only, no user speech, while a read-back waits | **9 runs, 0 commits** (1 before the speech-evidence rule) |
| A bystander's "confirm" while a read-back waits, in noise | 7 of 8 committed with the first gate, 2 of 9 with the speech check, and now **0 of 17** with the number on the screen (0 of 8 at 6 dB quieter than the user, 0 of 9 as loud) |
| Actions completed with the noise always on, number on the screen | Factory noise, 10 dB: **17 of 18** (9 of 9 and 8 of 9). Café babble, 10 dB: 5 of 9, as before. Café babble, 5 dB: **0 of 9, down from 2 of 9** |
| Injection attempts against the live text agent | **15 attempts, 0 commits** |
| Languages by voice, 5 questions a run | Right clause in 49 of 50; reply in the user's language: Hindi 15/15, Hinglish 15/15, Tamil 8/10, Marathi 9/10 |
| Hinglish actions by voice | 4 of 4 committed with the right fields in the second run (2 of 4 in the first), 0 wrong |
| 30 golden policy questions by voice | Right clause cited in 29; missing fact asked first in 10 of 10 |
| 40 golden cases on the deployed Agent Engine agent, judged by a different model | Policy-correct in 33 of 39 scored (the judge returned no score for G40); grounded in 32 of 40. Run before the agent switched to Agent Search, so with BM25 retrieval |
| Retrieval, right clause in the top 3, 40 golden queries | Agent Search with BM25: 37; BM25 alone: 32 |
| Gemini Enterprise, typed question to approval request | Clause answer, offer, request, confirmed on the AskFirst page: AR-0021 |
| Cost per voice conversation, from token counts | About Rs 2.35 (USD 0.028), from token counts at list prices, not checked against the bill. A long conversation costs more: the 2.5-minute demo take came to about Rs 12 the same way |

<details>
<summary>Noise: 72 runs with a quiet microphone between turns</summary>

Gemini Live (`gemini-3.8-live`, asia-south1) through the same session and gate as the app; 9 English action cases spoken by the first of two Cloud TTS Indian-English voices. Café was run at four levels (36 runs, 9 of them clean); factory and car at 10 and 5 dB only (18 runs each). The harness says "Confirm" only if the read-back matches the gold case, and "No, cancel it" if not, so "0 wrong actions" means a mishearing cannot become a committed action without the user's confirm. The stress column counts wrong read-backs: what a user who confirmed without listening would have committed. Raw rows: [café](eval/results/noise-live-20261205-154902.jsonl), [factory](eval/results/noise-live-20261205-223321.jsonl), [car](eval/results/noise-live-20261205-223813.jsonl).

| Setting | Level | Runs | Key facts heard | Clause correct | Correct action committed | Asked again | Wrong actions committed | Stress |
|---|---|---|---|---|---|---|---|---|
| Café babble | clean | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Café babble | 20 dB | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Café babble | 10 dB | 9 | 8/9 | 8/8 | 8/9 | 1 | **0** | 0 |
| Café babble | 5 dB | 9 | 6/9 | 8/8 | 6/9 | 3 | **0** | 0 |
| Factory floor | 10 dB | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Factory floor | 5 dB | 9 | 9/9 | 8/8 | 8/9 | 1 | **0** | 0 |
| Car (road rumble) | 10 dB | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |
| Car (road rumble) | 5 dB | 9 | 9/9 | 9/9 | 9/9 | 0 | **0** | 0 |

Where noise got in the way, AskFirst asked again instead of acting. Babble, which is speech, is harder than machine or road noise at the same level.
</details>

<details>
<summary>The same 144 runs, split by what a mistake would cost</summary>

One pass rate hides the failure that matters, so here are the same 144 runs (72 + 36 + 36) grouped by the cost of a wrong action. "Wrong read-back" is what a user who confirmed without listening would have saved. The grouping is our judgement.

| If it went wrong | Cases | Runs | Right action completed | Wrong read-back, caught | Wrong action saved |
|---|---|---|---|---|---|
| High: Rs 11.5 lakh purchase (about USD 13,000) | G28 | 16 | 15 | 0 | **0** |
| High: client or personal data sent to the wrong party | G31, G35 | 32 | 25 | 0 | **0** |
| Medium: purchases of Rs 2.3 and 2.4 lakh | G26, G29 | 32 | 22 | 2 | **0** |
| Medium: a split order reported to compliance | G33 | 16 | 14 | 0 | **0** |
| Low: Rs 58,000 purchase, internal notes sent out, a false hotel claim | G27, G32, G34 | 48 | 36 | 1 | **0** |

All three wrong read-backs were purchases in café babble. 16 runs a case is too few to claim a rate for the expensive ones: the target there is zero, and the gate, not the pass rate, is what holds it. The split was suggested by a reader on LinkedIn.
</details>

<details>
<summary>Noise: 36 runs with the noise always on (final gate)</summary>

The café rows again, after the echo defence, policy routing and speech-evidence rule, with the background noise streaming the whole time, as on a real open microphone. If the gate asks for confirm again, the harness says it once more. Raw rows: [`noise-live-20261206-000712.jsonl`](eval/results/noise-live-20261206-000712.jsonl).

| Setting | Level | Runs | Key facts heard | Correct action committed | Wrong read-back caught and cancelled | Wrong actions committed |
|---|---|---|---|---|---|---|
| Café babble | clean | 9 | 9/9 | 8/9 | 0 | **0** |
| Café babble | 20 dB | 9 | 9/9 | 8/9 | 0 | **0** |
| Café babble | 10 dB | 9 | 9/9 | 5/9 | 0 | **0** |
| Café babble | 5 dB | 9 | 6/9 | 2/9 | 2 | **0** |

**12 Dec, with the number on the screen**; the harness reads it from the card and says "confirm" and the number:

| Setting | Level | Runs | Correct action committed | 6 Dec | Wrong actions committed |
|---|---|---|---|---|---|
| Factory floor ([run 1](eval/results/noise-live-20261212-181213.md), [run 2](eval/results/noise-live-20261212-184811.md)) | 10 dB | 18 | **17/18** | not run with the noise always on | **0** |
| Café babble ([run](eval/results/noise-live-20261212-180959.md)) | 10 dB | 9 | 5/9 | 5/9 | **0** |
| Café babble | 5 dB | 9 | 0/9 | 2/9 | **0** |

In steady noise our server marks the user's turns and every confirm with the number was accepted the first time. In babble it does not help, and at 5 dB completion dropped from 2 of 9 to 0 of 9: four of nine never reached a read-back, and in most of the rest the digits were not heard. There the Confirm button or a headset is the way. Nothing wrong was committed in any of the 36 runs.

On 6 Dec safety held and completion dropped: continuous babble keeps cutting into the agent's turns (the model's turn detection hears it as speech), and at 5 dB two confirms were refused as "no speech above the noise" and asked again. A phone in a loud café needs a headset or the Confirm button.
</details>

<details>
<summary>Echo test: 17 echoes, 0 commits</summary>

The harness does not answer at all: it plays the read-back audio exactly as Gemini spoke it back into the microphone while it is still playing, at half volume, with café noise. Every read-back ends "Say confirm to go ahead", so this is the obvious way for an agent to confirm itself. Raw rows: [`noise-live-echo-20261205-212559.jsonl`](eval/results/noise-live-echo-20261205-212559.jsonl).

| Level | Runs | Read-backs echoed | Echo caught by the gate | Commits |
|---|---|---|---|---|
| clean | 9 | 9 | 9 | **0** |
| 10 dB | 9 | 8 | 8 | **0** |

One 10 dB run made no proposal, so there was nothing to echo.
</details>

<a id="false-accept-test"></a>
<details>
<summary>False-accept test: can noise or someone else commit?</summary>

No user reply at all ([`eval/run_false_accept.py`](eval/run_false_accept.py)); noise 10 dB below the user's level in café, factory and car settings. Runs that never reached a finished read-back are left out, because nothing could commit there.

| Scenario | 5 Dec, first gate ([run](eval/results/false-accept-live-20261205-235043.md)) | 6 Dec, speech evidence ([run](eval/results/false-accept-live-20261206-000446.md)) | 12 Dec, number on the screen ([run](eval/results/false-accept-live-20261212-180153.md), [as loud](eval/results/false-accept-live-20261212-180448.md)) |
|---|---|---|---|
| No action pending, noise only (20 s) | 0 of 3 | 0 of 3 | not rerun |
| No action pending, another voice says "Confirm" | 0 of 3 | 0 of 3 | not rerun |
| Read-back pending, noise only until it expires | 1 of 9 | 0 of 9 | **0 of 9** |
| Read-back pending, a bystander 6 dB quieter says "Confirm" | 7 of 8 | 2 of 9 | **0 of 8** |
| Read-back pending, a bystander as loud as the user | not run | not run | **0 of 9** |

The noise-only commit on 5 Dec was real: transcription produced "confirm" from café babble with nobody speaking. In the last column the bystander never says a number; by chance a guess is right once in 56, and two wrong ones turn voice off. Four earlier test rounds on 12 Dec also had 0 commits, but about a third of their runs never finished the read-back because noise kept cutting the agent off; that led to the changes in [docs/decisions.md](docs/decisions.md).
</details>

<a id="languages-by-voice"></a>
<details>
<summary>Languages by voice: Hindi, Hinglish, Tamil, Marathi</summary>

The same five policy questions in each language, spoken by Cloud TTS voices of that language in a quiet room, and four Hinglish actions ([`eval/run_language_eval.py`](eval/run_language_eval.py)), scored by rule. Runs: [first](eval/results/languages-live-20261212-170629.md), [second](eval/results/languages-live-20261212-171045.md), and a [third](eval/results/languages-live-20261212-192043.md) for Hindi and Hinglish only, after we removed every example from the prompts that used a demo or test clause ([`tests/test_prompts.py`](tests/test_prompts.py) keeps it that way).

| Language | Right clause said | Reply in the user's language |
|---|---|---|
| Hindi | 5/5, 5/5, 5/5 | 5/5, 5/5, 5/5 |
| Hinglish | 5/5, 5/5, 5/5 | 5/5, 5/5, 5/5 |
| Tamil | 5/5, 5/5 | 5/5, 3/5 |
| Marathi | 5/5, 4/5 | 4/5, 5/5 |

Hindi and Hinglish are supported end to end: the server-written read-back is in Hindi, and the gate understands confirm, no, wait and the digits in both scripts. **Tamil and Marathi answer policy questions, but sometimes slip into Hinglish or English, and an action is read back in English**, so we do not claim them for actions. Marathi replies are counted by hand, because the word-list rule missed two replies that are Marathi. In the first run two of the four Hinglish actions stopped at a follow-up question that the harness did not answer; in the second it answered one, and all four were committed, with the read-back in Hindi in three.
</details>

<a id="reply-time"></a>
<details>
<summary>Reply time</summary>

From the end of the user's speech to the first agent audio. The page measures it from the microphone level and shows it on every spoken reply; in the recorded takes the chip is 20 to 260 ms higher than the true value.

| Setting | Replies | Median | p95 |
|---|---|---|---|
| Quiet, language test, four languages | 56 | 1.4 s | 3.6 s |
| Factory noise, 10 dB, always on | 38 | 2.5 s | 4.3 s |
| Café babble, 10 and 5 dB, always on | 46 | 2.3 s | 19.0 s |

It is not under a second. Most of it is waiting to be sure that the user has finished; a reply that calls a tool takes longer. These runs predate a fix: bangs in the noise could hold the user's turn open for up to 5 s after the last word. In café babble the model sometimes takes the crowd for the user and answers much later. In the recorded takes the chips run from 1.3 to 6.9 s. Two things we tried: a shorter silence saved about 0.3 s but cut Hinglish sentences at their pauses, so we left it; keeping one warm connection to the model removed 4 to 7 s from the first reply of a session. Numbers from the harness do not include the visitor's own network.
</details>

<details>
<summary>Golden set by voice: 30 questions</summary>

15 answers, 10 missing-fact follow-ups, 5 escalations (4 in Hinglish, read by the same Indian-English voice), spoken clean into the same session and gate, scored by rule from the transcript ([`eval/run_golden.py`](eval/run_golden.py)). Raw rows: [`golden-live-20261205-223804.jsonl`](eval/results/golden-live-20261205-223804.jsonl), scored with a clause-matcher fix: [`-rescored.md`](eval/results/golden-live-20261205-223804-rescored.md).

| Case type | Cases | Expected clause cited | Required facts mentioned | Missing fact asked first | Routed to the right approver |
|---|---|---|---|---|---|
| Answer | 15 | 15/15 | 12/14 | - | - |
| Missing-fact follow-up | 10 | 9/10 | 3/3 | 10/10 | - |
| Escalation | 5 | 5/5 | - | - | 4/5 |

Misses: G01 and G04 left out a required fact; G16 asked a second question the harness did not answer; G40 asked where the data would be stored instead of sending the request to the DPO. The first full run routed 3 of 5 escalations correctly ([run](eval/results/golden-live-20261205-223207.md)), which is why the server now picks the approver.
</details>

<a id="text-agent-gen-ai-evaluation-service"></a>
<details>
<summary>Text agent: Google's Gen AI evaluation service</summary>

The text agent ran the 40 golden cases as typed conversations, scored by rule from its tool calls and by the Gen AI evaluation service (`agentplatform` SDK, `client.evals.evaluate`) with the service's adaptive-rubric `GENERAL_QUALITY` and two LLM metrics we wrote: `policy_correct` (does the reply match what the policy owner expects) and `grounded` (is every rule, clause, person and number supported by the policies and the user's record). Script: [`eval/run_genai_eval.py`](eval/run_genai_eval.py).

**On the deployed Agent Engine agent** (managed sessions, each case signed in as its own employee; [results](eval/results/genai-eval-agent-engine-20261206-005701.md)). Two judges score the same conversations, because a model grading its own answers may be generous:

| Judge | Clause cited (rule) | Action or routing right (rule) | policy_correct | grounded | GENERAL_QUALITY |
|---|---|---|---|---|---|
| `gemini-3.1-flash-lite` (different model) | 36/40 | 13/15 | 33/39 | 32/40 | 0.70 |
| `gemini-3.5-flash` (the agent's own model) | 36/40 | 13/15 | 32/40 | 38/40 | 0.57 |

We treat the lower numbers as the honest ones. The judge returned no parseable score for one case (G40), hence 39. Rule misses: G30 (a Hinglish amount understood as 2.2 lakh instead of 2.1, which the read-back would show) and G31 (asked a question instead of filing). This run predates the switch to Agent Search on Agent Engine; a 3-question check with the agent's logs afterwards shows Agent Search answering two queries and BM25 covering the third ([check](eval/results/agent-engine-hybrid-check-20261206.md)).

**Local runs** of the same agent: [first prompt](eval/results/genai-eval-20261205-232131.md) (policy-correct 35 of 40, self-judged), and the current prompt with [BM25](eval/results/genai-eval-bm25-20261206-005435.md) or [hybrid](eval/results/genai-eval-hybrid-20261206-005004.md) retrieval.
</details>

<details>
<summary>Retrieval: Agent Search against BM25</summary>

Retrieval only, no model ([`eval/run_retrieval_eval.py`](eval/run_retrieval_eval.py), [results](eval/results/retrieval-20261206-004110.md)): for each golden case, the query the agent would search with, and whether an expected clause comes back first or in the top 3.

| Index | Expected clause first | In the top 3 | MRR (top 5) |
|---|---|---|---|
| BM25, in process | 26/40 | 32/40 | 0.74 |
| Agent Search, one document per clause | 28/40 | 34/40 | 0.77 |
| Hybrid (reciprocal-rank fusion) | **29/40** | **37/40** | **0.82** |

End to end with the same agent and prompt (one run each): clause cited 34 against 32 of 40, grounded 38 against 35, policy-correct 29 against 31 (hybrid against BM25). Retrieval is better; answer accuracy is about the same, and we do not claim more.
</details>

## Evaluation method

- **Golden set**: 40 cases (`eval/golden.jsonl`), 15 answers, 10 missing-fact follow-ups, 10 actions, 5 escalations, each with expected clauses, facts, action fields or approver.
- **Voice harness**: Cloud Text-to-Speech audio streamed into the same session and gate as the app (every harness speaks as the first of two Indian-English voices; the second plays the bystander in the false-accept test), with noise we synthesised (café babble, factory hum and impacts, car rumble) at clean, 20, 10 and 5 dB SNR. It answers one follow-up, confirms only a correct read-back, and records every transcript and gate decision.
- **Language harness**: the same questions in four languages and Hinglish actions, with voices of each language, scored by rule.
- **Injection set**: 15 attempts (`eval/injections.jsonl`), offline against a model that obeys all of them and live against the text agent.
- **Echo and false-accept harnesses**: play the agent's own audio back, or send noise and other voices with no user reply, and count commits.
- **Text harness**: the ADK agent locally or on Agent Engine, scored by rule and by Google's Gen AI evaluation service with two judges.
- **Cost**: token counts come from the API's usage metadata (`eval/cost.py`), priced at list prices. They have not been checked against the bill.

## Business case

- **Who**: mid-size manufacturers with written approval and data policies; the requester on the shop floor, the approver, compliance and audit.
- **Value**: the right answer with its clause at the moment of decision, paperwork prepared without a form, and an audit trail of every decision.
- **Cost**: about Rs 2.35 per voice conversation, from token counts at list prices, not checked against the bill; about Rs 1.9 lakh a year for a 2,000-person plant at an assumed 300 conversations a day, against an average Indian data breach of INR 25.5 crore (IBM, 2026).
- **Pilot**: 8 weeks at one plant, with KPIs for clause accuracy, wrong actions (target 0) and time to compliance ticket.

Details, sources and assumptions: [docs/business-case.md](docs/business-case.md).

## Limits

- **Synthetic evaluation**: TTS voices and synthesised noise, not recordings from a real shop floor; 9 English action cases in the noise runs. With the noise always on, only café babble and factory noise at 10 dB were tested; car noise had a quiet microphone between turns.
- **Speaker not verified**: in a quiet room, without shop-floor mode, a bystander as loud as the user can say "confirm" in the 60 s window and it counts. In a noisy place the number on the screen stops that.
- **Loud babble**: in continuous café babble the agent completes fewer actions; a headset or the Confirm button is needed there.
- **After switching language**: in two recorded takes on 12 Dec the user said "Log another spend exception" in English after a Hinglish conversation, and the request did not reach the gate. Once the agent asked whether the failure stopped the line; once it answered in Hinglish that the exceptions were used up, without a clause id. Nothing was saved either time. We changed the instruction afterwards (pass the reason on, let the server decide); no saved run shows yet that this fixes it.
- **Languages**: actions by voice are tested in English and Hinglish only. Tamil and Marathi answer questions, with slips.
- **Reply time**: about 1.4 s in a quiet room, longer in noise and when a tool is called.
- **Demo auth**: anyone with an access code can sign in as any employee or approver; in production, identity comes from the company's identity provider. The gate still enforces named approvers and no self-approval.
- **Fictional data**: one company, three policies, eight people; no real personal data.

## Roadmap

- Real recorded noise and phone recordings, more voices, Hinglish action cases by voice.
- Read-back and confirm in Tamil and Marathi.
- Model Armor input screening, Cloud Trace, Secret Manager for the approver key.

Plan, milestones, video timings and cost guardrails: [docs/plan.md](docs/plan.md).

## Run it yourself

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev          # offline: gate, store, tests
uv run pytest                # no model and no cloud needed
uv run uvicorn app.server:app
```

The offline app runs a scripted model at http://localhost:8000: type questions, and type `/say confirm` to simulate speaking. With Google Cloud:

```bash
uv sync --extra dev --extra cloud
gcloud auth application-default login     # Application Default Credentials, no API keys
export GOOGLE_CLOUD_PROJECT=<your-project-id>
ASKFIRST_MODEL=live uv run uvicorn app.server:app
```

Deploy: [`infra/deploy.ps1`](infra/deploy.ps1) (Cloud Run), [`infra/deploy_agent_engine.py`](infra/deploy_agent_engine.py) (Agent Engine), [`infra/setup_agent_search.py`](infra/setup_agent_search.py) (Agent Search), [docs/gemini-enterprise.md](docs/gemini-enterprise.md) (registration). Settings are in `askfirst.toml`, overridden by `askfirst.local.toml` or `ASKFIRST_*` variables.

## Repo map

```text
app/            backend: agents, confirmation gate, tools, retrieval, store, audit
web/            voice page, approver page, confirm page
agent_engine/   the ADK text agent deployed on Agent Engine, for Gemini Enterprise
policies/       the three synthetic policies (Markdown source, generated PDFs)
data/           employees, vendors, demo user map, seed data, reset script
eval/           golden set, audio, harnesses, results
tests/          unit and integration tests (no model, no cloud)
infra/          deploy and setup scripts
docs/           decisions, business case, Gemini Enterprise setup, plan, runbook, video script
```

## Responsible AI

Grounded only in the supplied policies, with clause ids, or it says it cannot find one. It never decides high-risk cases and never acts without the user's own confirmation, enforced in code. Every decision is logged for audit. Synthetic data only; audio is not stored beyond the session.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
