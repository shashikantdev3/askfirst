# Plan, status and demo logistics

Moved out of the README to keep it short. Submission deadline: 6 Dec 2026, 11:59 PM IST.

## Milestones

Priorities: P0 must ship; P1 if P0 is done; P2 only with spare time.

| # | Pri | Milestone | Done when | Status |
|---|---|---|---|---|
| M0 | P0 | Setup | Scaffold, CI, cloud project, spend caps, first Gemini call | Done |
| M1 | P0 | Confirmation gate | Gate and store tested with no model | Done |
| M2 | P0 | Policies and golden set | 3 policies, employees, vendors, 40 golden cases | Done |
| M3 | P0 | Live voice loop | Gemini Live answers with clause ids and asks for missing facts; golden cases by voice | Done |
| M4 | P0 | Actions on Firestore and BigQuery | Propose, read back, confirm, commit, audit, approver page with summaries | Done: gate commit on Firestore and audit to BigQuery verified on the cloud project |
| M5 | P0 | Cloud Run with demo guards | Public link with access code, limits, seeded reset | Done: deployed in asia-south1, separate codes and daily caps for judges (25 sessions) and guests (8) |
| M6 | P0 | Noise evaluation | Audio set built and run; results filled from real runs | Done: 144 spoken runs (126 in café, factory or car noise at 5 to 20 dB, 18 clean), 0 wrong actions committed; echo and false-accept tests |
| M7 | P0 | Runbook and video | `docs/demo-runbook.md` rehearsed; 90 to 120 s video | Runbook and script written ([video-script.md](video-script.md)) |
| M8 | P1 | Agent Search grounding | One document per clause; measured against BM25 | Done: data store `askfirst-policy-clauses` (global, 51 clauses); hybrid retrieval live on the text agent on Agent Engine; voice keeps BM25 for latency |
| M9 | P1 | Gemini Enterprise channel | Text agent on Agent Engine, registered in a Gemini Enterprise app | Done: deployed as `projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752`, registered in the Gemini Enterprise app `AskFirst` (global, Plus trial) as "AskFirst policy agent", tested end to end |
| M10 | P0 | Final round (12 Dec) | Hindi and Hinglish, interruption, visible reply time, number on the screen, a register per browser, security | Done: see docs/decisions.md and SECURITY.md |
| M11 | P2 | Extras | Model Armor input screening, Cloud Trace | Not started |

## Demo video (90 to 120 seconds)

Full script with timings: [video-script.md](video-script.md).

| Time | Scene |
|---|---|
| 0 to 12 s | Outdoors in real noise: the question |
| 12 to 42 s | Clause, missing fact, read-back, correction, "confirm", SE-0103 |
| 42 to 62 s | Approval request; the approver decides with the agent's summary |
| 62 to 80 s | Gate log (model output ignored), noise and echo results |
| 80 to 90 s | The same agent inside Gemini Enterprise: typed question, confirm link, confirm page |
| 90 to 110 s | Architecture, measured cost, close |

## Live demo checklist

- Every browser starts from the seed data; `data/reset.py` resets the register Gemini Enterprise uses.
- Warm the Cloud Run instance and the model session 5 minutes before.
- Use a wired or good Bluetooth headset; test the mic level.
- Have the recorded video ready as a fallback if the network fails.
- Rehearse the full script twice from a clean reset ([demo-runbook.md](demo-runbook.md)).

## Cost guardrails

- Runs on a hackathon Google Cloud credit with a fixed end date. Anything beyond it is billed to a personal card.
- Spend caps (Cloud Billing, "Spend cap enforcement") on the project for Agent Platform (Vertex AI), Gemini API and Cloud Run, together below the credit. Caps use gross cost before credits and are not instant, so targets sit below the real limit.
- One alerts-only budget on the billing account, credits included, at a small amount: any alert means real money.
- Firestore, BigQuery, Cloud Storage and Agent Search cannot be capped (alerts only); their use is tiny, and Agent Search stays in its free tier.
- The noise harness prints a cost estimate before it runs (`--estimate` prints it and stops).
- Cloud Run min instances 0 except during judging. After judging: delete the service and resources ([cloud-setup.md](cloud-setup.md)).
