# Decisions

Each entry has the date it was made or checked. Model names, regions and prices change often; re-check before relying on them.

## 2026-12-05: Gemini Live model, region, SDK

Checked against Google's documentation on 2026-12-05. Note: Vertex AI is now branded "Gemini Enterprise Agent Platform"; old `cloud.google.com/vertex-ai` links redirect to `docs.cloud.google.com`. ADK docs moved to `adk.dev`.

| Question | Finding | Source |
|---|---|---|
| Live model | `gemini-3.8-live`, GA, native audio, released 24 Sep 2026, retirement "25 Sep 2027 or later". No half-cascade Live model is listed any more. | docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/model-versions; .../gemini-enterprise-agent-platform/models/gemini/3-8-live |
| Model to avoid | `gemini-live-2.5-flash-native-audio` retires **13 Dec 2026**, the last day of the submission window. ADK's built-in default Live model is still this one, so the model is always set explicitly in config. | same |
| ADK | `google-adk` 2.16.0 (3 Dec 2026); `runner.run_live()` and `LiveRequestQueue` documented; adk.dev/live/models lists `gemini-3.8-live` as GA on Agent Platform. Env: `GOOGLE_GENAI_USE_ENTERPRISE=TRUE` (older name `GOOGLE_GENAI_USE_VERTEXAI`, equivalent), `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`. | adk.dev/live/models; adk.dev/get-started/google-cloud |
| Session limits | Audio-only session 15 min; WebSocket about 10 min with a GoAway 60 s before; 128k context. Session resumption is off by default; we turn it on. Response modality must be AUDIO. Function calling supported. | adk.dev/live/sessions; .../live-api/start-manage-session |
| Region | `gemini-3.8-live` is served in `asia-south1` (Mumbai), `us-central1`, and the `us` and `eu` multi-regions. Not `asia-south2`. Not `global`. **Choice: `asia-south1`, fallback `us-central1`.** Caveat: the model page lists "ML processing" in us/eu only, so we do not claim data stays in India. | docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/locations |
| Input transcription | Supported in both directions (`input_audio_transcription`, `output_audio_transcription`), delivered as separate fields from the model's audio. ADK enables both by default; input transcription events have `author == "user"`, arrive as fragments with a `finished` flag. The docs do not say whether input transcription arrives before or after the model's reply. | adk.dev/live/configuration; adk.dev/live/events |
| Hindi | hi-IN is one of 24 supported languages. ADK warns `language_code` may be ignored; Google recommends stating the language in the system instruction. | .../live-api/configure-language-voice |
| Audio format | Input raw 16-bit PCM, 16 kHz, mono, little-endian. Output 16-bit PCM, 24 kHz. | Live API pages |

### Prices (USD per 1M tokens, Vertex pricing page, checked 2026-12-05; no INR listed)

| Item | Price |
|---|---|
| `gemini-3.8-live` | text in 0.75, audio in 3.00, text out 4.50, audio out 12.00. Audio = 25 tokens per second. Transcription text billed as text output. Each turn re-bills the accumulated context. |
| `gemini-3.1-flash-lite` (eval, cheapest) | in 0.275 (regional), out 1.50 |
| `gemini-embedding-001` | 0.00015 per 1k tokens; in asia-south1; retires no sooner than May 2028 |
| Cloud Text-to-Speech, Chirp 3 HD | 30 per 1M characters after 1M free per month (our eval set is about 30k characters: free) |

Rough Live cost per evaluation case (about 20 s user audio, 15 s agent audio, 3 turns of context): USD 0.01 to 0.02. The full grid (40 cases x 3 settings x 4 levels = 480 runs) is therefore about USD 5 to 10, roughly Rs 450 to 900: so the default run is a sample of cases and levels, and every run prints its cost estimate first.

### Not verified yet (will be checked with the first real call)

- Whether our project gets access to `gemini-3.8-live` on Agent Platform (forum reports of 1008 "no access" errors exist; Google's docs say GA with no allowlist).
- Whether `language_code` is honoured by `gemini-3.8-live`.
- The order of input transcription versus the model's reply.
- `gemini-4-live` is mentioned on an AI Studio page only; no Agent Platform docs, regions or prices found. Not used.

## 2026-12-05: Confirmation gate design

- **The model gets three tools only**: `search_policy`, `get_employee`, `propose_action`. No confirm, commit, approve or cancel tool exists. Field schemas forbid unknown keys, so `"confirmed": true` cannot be smuggled in.
- **The read-back text is written by the server**, not the model, and the model is told to speak it word for word. Amounts in words and digits (Indian grouping); vendors not in the vendor master are spelled out.
- **Voice confirmation needs a delivered read-back.** A pending action is voice-confirmable only after the server has seen the model's turn that carried the read-back end (`mark_read_back`). A "confirm" that arrives before that, or for a version that was replaced, commits nothing. The on-screen button may confirm as soon as the card is shown, since the card is itself the read-back, but it must send the exact action id and fields hash shown.
- **Strict confirm vocabulary.** A reply counts as a confirm only if it starts with the word "confirm" (or "confirmed"), optionally after "yes", "ok" or "haan", has only harmless filler after it, at most 4 words in all, and no negation anywhere. (It was 7 words with "confirm" anywhere until the phone test on 5 Dec showed the agent's voice echoing back as user speech; see "Echo defence" below.) "Yes" or "go ahead" alone are ambiguous: one re-ask, then cancel. This costs a little friction and buys safety in noise. It also means an echo of the read-back ("Say confirm to go ahead, or tell me what to change") cannot confirm.
- **Risk tier is computed on the server** from the fields and the employee record, at proposal and again at commit. A spend exception above the employee's exception ceiling, or by an unknown employee, is HIGH and is refused with "needs approver".
- **`request_approval` is read back and voice-confirmed to submit it**, which creates a record in state `awaiting_approver`. Nothing the user says or clicks can approve it; only the named approver on the approver page can. This keeps one rule for the user ("nothing changes until you say confirm") and one for high risk ("only a person approves").
- **The model may talk before the gate decides**, because transcription ordering is not documented. Mitigations: the system prompt forbids saying an action is done unless a gate message with a reference arrives; the gate result is injected into the session as soon as it is known; the UI card (driven by the gate, not the model) is the source of truth on screen.
- **60 s expiry** runs from the proposal. Commits are idempotent by action id (store `commit_once` under a lock, Firestore transaction in the cloud store).

## 2026-12-05: Policies, data and golden set (M2)

- **Three synthetic policies** in `policies/*.md` (source of truth): Procurement and Spend (PRC), Data Sharing (DSH), Travel and Expenses (TRV). Clause ids are stable (`PRC-4.2`) and parsed by `app/policy/corpus.py`. PDFs in `policies/pdf/` are generated by `policies/build_pdfs.py` (fpdf2, fixed creation date so rebuilds are byte-identical) and carry "Synthetic demo policy" on every page.
- **Key numbers**: approval limits team lead 50,000, manager 2 lakh, director 10 lakh, CFO 50 lakh. Spend exception ceiling = limit + 25% (62,500 / 2.5 lakh / 12.5 lakh), at most two per quarter, only for line stoppage, safety or a delivery due within 7 days, never for unapproved vendors. Above 25 lakh or with a high-risk vendor: CFO.
- **The server enforces the parts of policy that decide the tier**, not the model: exception ceiling (PRC-4.1), unapproved vendor (PRC-4.3), high-risk vendor (PRC-3.4), quarterly exception count (PRC-4.4). See `Directory.tier_rule`. The model still explains the policy and picks the clause; the server only decides whether the user may confirm it.
- **Vendor names**: decisions use an exact (case-insensitive) match against the vendor master. A fuzzy match is offered only as a lookup hint. Any vendor name that is not an exact approved match is spelled out at read-back.
- **Golden set** `eval/golden.jsonl`: 15 answers, 10 missing-fact follow-ups, 10 actions (5 spend exceptions, one with a correction at read-back, and 5 compliance tickets), 5 escalations. 5 cases are Hinglish. Free-text fields (justification, summary) are not scored; the scored fields are vendor, amount, category, severity (where the policy defines it), approver and clause.
- **Offline retrieval**: BM25 over clauses with a small synonym map finds an expected clause in the top 5 for 36 of 40 golden questions. It is the no-cloud fallback. The planned embedding index was not built; the second index is now Agent Search, fused with BM25 by reciprocal rank (`HybridIndex`) for the text agent (see Grounding below and the README).

## 2026-12-05: Live session, server and client (M3/M4, no-cloud part)

- **One seam for the model** (`app/live/link.py`): the session sees only six event types. `AdkLink` maps ADK 2.16 `run_live` events onto them; `FakeLink` scripts a model. Only `event.input_transcription` becomes a user utterance. ADK also labels our own injected text as author "user", so author is never used for this.
- **Routing**: input transcription -> gate; model transcription -> gate log only; typed text -> model only (typed "confirm" never commits); Confirm and Cancel buttons -> gate with the action id and fields hash shown on the card.
- **Read-back delivered** = the model's turn ends after `propose_action` and the model said at least 20 characters in it. Until then a spoken "confirm" gets "not read back yet", and any other utterance is ignored, so a late transcription of the request itself cannot use up the re-ask or cancel the action.
- **Gate results go back to the model** as `[server]` text so it can tell the user the reference. The model is told never to claim success without one; the on-screen card is driven by the gate, not the model.
- **Tool signatures are flat** (`propose_action(action, clause_id, vendor, amount_inr, ...)`) so the model gets a typed schema. There is no parameter that could carry a confirmation.
- **Transcription biasing**: vendor names, employee names and units go into `custom_vocabulary`. The word "confirm" is deliberately left out, so noise is not nudged towards a confirmation.
- **Demo guards**: optional access code, sessions-per-hour limit, per-session time limit, `Cache-Control: no-cache` so a redeploy never leaves a stale page.
- **Offline mode** (`ASKFIRST_MODEL=fake`, the default) runs the full UI with a rule-based fake model; `/say <text>` simulates speech in that mode only. `ASKFIRST_MODEL=selfconfirm` runs a model that tries to confirm its own actions, for the demo's "the model cannot fake it" scene.

## 2026-12-05: Gemini Enterprise channel, grounding service, judging costs

Checked on Google's official pages on 2026-12-05. "Vertex AI Search" is now "Agent Search"; Vertex AI is "Gemini Enterprise Agent Platform"; Agent Engine appears as "Agent Runtime".

| Question | Finding | Source |
|---|---|---|
| Register an ADK agent in Gemini Enterprise | GA since 20 Apr 2026. Console: Gemini Enterprise > app > Agents > Add agent > "Custom agent via Agent Runtime" > resource path `projects/P/locations/L/reasoningEngines/ID`. REST alternative on `discoveryengine` v1alpha; no gcloud command found. Needs the Gemini Enterprise Admin role and the Discovery Engine API. | docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent |
| Region rule | App and agent locations must match: a `global` app works with any region, a `us` app only with `us-*`. asia-south1 Agent Runtime therefore needs a **global** app. Agent Runtime, Sessions and Memory Bank are offered in asia-south1. | same; .../agent-locations |
| Editions | "Standard and Plus edition customers can bring their own agents." Business edition docs mention only no-code agents. Registrations use a daily quota (Standard 1 per user per day, Plus 10). | cloud.google.com/gemini-enterprise/faq; .../editions |
| Trial | 30-day free trials: Business (business.gemini.google, needs a payment method, up to 5 seats in one help page), Standard or Plus from `console.cloud.google.com/freetrial?redirectPath=gemini-enterprise`. Trial licences are tied to one project and one multi-region. | FAQ; support.google.com/g/answer/16547933; .../licenses-faqs |
| Personal @gmail.com | **Resolved 6 Dec 2026**: a Gemini Enterprise Plus 30-day trial started on the project owner's account (Google Identity), and the agent was registered and used from it. Background: Google Identity is the recommended IdP; Workspace connectors reject consumer accounts; Business admins can invite personal accounts. | .../configure-identity-provider; support.google.com/g/answer/16547030 |
| ADK tool confirmation in Gemini Enterprise | ADK documents the confirmation dialog only in the ADK web UI, and lists `VertexAiSessionService` (used on Agent Engine) as not supported. No Gemini Enterprise page says it renders an approve control. **Decision**: in Gemini Enterprise the agent answers, asks for missing facts, prepares actions and escalates; the user confirms on the AskFirst confirm page (`/confirm/<action_id>`), through the same gate. Typed text never commits. | adk.dev/tools-custom/confirmation |
| A2A | Preview. Not needed. | .../register-and-manage-an-a2a-agent |
| Agent Engine price | USD 0.085 per vCPU-hour, 0.009 per GiB-hour, idle time between turns not billed; Sessions and Memory Bank storage 0.30 per GiB-month. No free tier found. | cloud.google.com/products/gemini-enterprise-agent-platform/pricing |
| Gemini Enterprise per-seat price | Only "starts at USD 21 per user per month" found on an official page; per-edition prices not listed. We rely on the trial. | support.google.com/nonprofits/answer/18865829 |
| Agent Search price | Standard edition search USD 1.50 per 1,000 queries after 10,000 free per month; index storage 10 GiB free; layout parser USD 10 per 1,000 pages (our 5 pages: cents). Locations `global`, `us`, `eu` only, **not asia-south1**. **Cannot be spend-capped** (alerts only). | cloud.google.com/generative-ai-app-builder/pricing; .../locations |
| Clause-level citations | Chunk mode returns chunks; "bring your own chunks" (Preview) lets us upload one chunk per clause with the clause id as the chunk id. Chunking must be chosen when the data store is created. | .../parse-chunk-documents |
| Gen AI evaluation service | GA. Computation metrics (tool name and parameter match) cost fractions of a cent; model-based metrics cost the judge model's tokens. Recommended API `vertexai.Client().evals`. US, EU and global only, not asia-south1. | .../evaluation-overview; pricing page |
| Model Armor | First 2M tokens per month free, then USD 0.10 per million. | cloud.google.com/security-command-center/pricing |
| Spend caps | Only Gemini API, Agent Platform, Cloud Run and Cloud Run functions can be capped. Agent Search, Firestore, BigQuery and Cloud Storage get alerts only. Caps use list price before credits and are not instant. | docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps |

### Decisions

- **Grounding (built 6 Dec, as below)**: a structured Agent Search data store in `global` with one document per clause (id = clause id with "." as "_"; fields clause_id, policy, section, text, all searchable), instead of "bring your own chunks" (Preview): same effect, one hit per clause, on a GA path. The text agent fuses it with BM25 (reciprocal rank); the voice agent keeps BM25 because one Agent Search query took about 0.9 s from Pune. Measured in the README (retrieval and end to end). Original plan: one uploaded chunk per clause (chunk id = clause id), Standard edition, plain search with no generated answer. Expected cost: about zero inside the free 10,000 queries. The in-memory index stays as the offline, test and fallback path. The search runs in `global`, so we do not claim the data stays in India.
- **Gemini Enterprise app (registered 6 Dec 2026: app `AskFirst`, agent "AskFirst policy agent")**: `global` location, Agent Runtime in asia-south1, the text root agent and the case summariser on `gemini-3.5-flash` (global endpoint). On 5 Dec the text agent on `gemini-3.1-flash-lite` misread the exception count it had just looked up (eval case G26), and only `gemini-3.1-flash-lite` and `gemini-3.5-flash` are callable for this project on the global endpoint, so the text model moved to `gemini-3.5-flash`. Depends on a Standard or Plus trial being available to the project owner's account (open question above).
- **Evaluation service** runs in `us-central1` (not available in asia-south1); only synthetic data is sent.

### Cloud Run during judging (estimate from list prices, asia-south1 is Tier 1)

- One warm instance (1 vCPU, 1 GiB, request-based billing) costs about USD 0.43 per idle day, about USD 6 (Rs 510) for 14 days, before the free tier. While a WebSocket is open the instance is billed as active (about USD 0.09 per hour).
- Gemini Live per judge conversation: measured at about Rs 1.84 for one action with read-back and confirm (README); a long open session costs more. The deployed demo allows 6 new voice sessions an hour of at most 10 minutes each, so the worst case is bounded, and the Vertex spend cap (Rs 5,000) stops everything beyond it.
- Recommendation: min instances 1 only from submission to the end of judging; 0 otherwise.

## Echo defence (5 Dec 2026, after the phone test)

On an Android phone with a Bluetooth headset, the agent's own question came back word for word as a user transcript: the browser's echo cancellation does not cover every device. Since every read-back ends with "Say confirm to go ahead", an echoed read-back is the obvious way for the agent to confirm itself. The defence is server-side, in the gate, so it does not depend on the device:

- **Copy check.** A user utterance of three or more words is compared with what the agent said in the last 45 seconds plus the pending read-back. If more than 60% of its word pairs (bigrams) also occur in the agent's speech, it is an echo and is dropped before classification. Word pairs rather than single words, because a real reply shares single words with the agent ("confirm", the vendor's name) but not whole runs of them.
- **Playback window.** The session knows when the client is still playing the agent's audio: it sends that audio itself at a fixed rate (24 kHz, 16-bit), and a barge-in resets it. A confirm whose first transcribed words arrive before the end of playback plus 0.7 s is not accepted; the model is told to ask for it again. A cancel at that moment is still honoured, because cancelling is always safe.
- **Short standalone confirm.** See "Strict confirm vocabulary" above.

Trade-off: a user who says "confirm" over the end of the read-back is asked to say it again. That costs a second; it never costs a wrong action.

## Speech evidence for a voice confirm (5 Dec 2026, after the false-accept test)

The false-accept test (`eval/run_false_accept.py`) streams background noise with no user speech while a read-back is pending. In 1 of 9 runs (cafe babble) Gemini's input transcription produced "confirm" from the noise alone, and the gate committed. The gate now needs evidence of speech: the session keeps the level (dB) of every audio chunk from the microphone, and for a confirm compares the 90th-percentile level of the utterance window (from 2 s before its first transcribed words) with the 90th-percentile level of the background from 8 s to 2.5 s before it. Below 3 dB, the confirm is not accepted and the agent asks again; with no audio to measure (typed text, button), nothing changes. Percentile against percentile, so steady noise scores near 0 dB whatever its loudness.

Trade-off: in loud noise a real confirm may need saying twice. It never makes a wrong action more likely.

Known limit, stated in the README: the gate does not verify the speaker. A bystander's "confirm" during the 60 s window can commit.
