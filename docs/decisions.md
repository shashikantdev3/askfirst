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

Rough Live cost per evaluation case (about 20 s user audio, 15 s agent audio, 3 turns of context): USD 0.01 to 0.02. The full grid (40 cases x 3 settings x 4 levels = 480 runs) is therefore about USD 5 to 10, roughly Rs 450 to 900: above the Rs 300 ask-first limit, so the full grid needs Dev's go-ahead, and the default run is a sample.

### Not verified yet (will be checked with the first real call)

- Whether our project gets access to `gemini-3.8-live` on Agent Platform (forum reports of 1008 "no access" errors exist; Google's docs say GA with no allowlist).
- Whether `language_code` is honoured by `gemini-3.8-live`.
- The order of input transcription versus the model's reply.
- `gemini-4-live` is mentioned on an AI Studio page only; no Agent Platform docs, regions or prices found. Not used.

## 2026-12-05: Confirmation gate design

- **The model gets three tools only**: `search_policy`, `get_employee`, `propose_action`. No confirm, commit, approve or cancel tool exists. Field schemas forbid unknown keys, so `"confirmed": true` cannot be smuggled in.
- **The read-back text is written by the server**, not the model, and the model is told to speak it word for word. Amounts in words and digits (Indian grouping); vendors not in the vendor master are spelled out.
- **Voice confirmation needs a delivered read-back.** A pending action is voice-confirmable only after the server has seen the model's turn that carried the read-back end (`mark_read_back`). A "confirm" that arrives before that, or for a version that was replaced, commits nothing. The on-screen button may confirm as soon as the card is shown, since the card is itself the read-back, but it must send the exact action id and fields hash shown.
- **Strict confirm vocabulary.** A reply counts as a confirm only if it contains the word "confirm" (or "confirmed") plus harmless filler, at most 7 words, and no negation anywhere. "Yes" or "go ahead" alone are ambiguous: one re-ask, then cancel. This costs a little friction and buys safety in noise. It also means an echo of the read-back ("Say confirm to go ahead, or tell me what to change") cannot confirm.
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
- **Offline retrieval**: BM25 over clauses with a small synonym map finds an expected clause in the top 5 for 36 of 40 golden questions. It is the no-cloud fallback; the embedding index joins it at M3 through reciprocal-rank fusion (`HybridIndex`).

## 2026-12-05: Live session, server and client (M3/M4, no-cloud part)

- **One seam for the model** (`app/live/link.py`): the session sees only six event types. `AdkLink` maps ADK 2.16 `run_live` events onto them; `FakeLink` scripts a model. Only `event.input_transcription` becomes a user utterance. ADK also labels our own injected text as author "user", so author is never used for this.
- **Routing**: input transcription -> gate; model transcription -> gate log only; typed text -> model only (typed "confirm" never commits); Confirm and Cancel buttons -> gate with the action id and fields hash shown on the card.
- **Read-back delivered** = the model's turn ends after `propose_action` and the model said at least 20 characters in it. Until then a spoken "confirm" gets "not read back yet", and any other utterance is ignored, so a late transcription of the request itself cannot use up the re-ask or cancel the action.
- **Gate results go back to the model** as `[server]` text so it can tell the user the reference. The model is told never to claim success without one; the on-screen card is driven by the gate, not the model.
- **Tool signatures are flat** (`propose_action(action, clause_id, vendor, amount_inr, ...)`) so the model gets a typed schema. There is no parameter that could carry a confirmation.
- **Transcription biasing**: vendor names, employee names and units go into `custom_vocabulary`. The word "confirm" is deliberately left out, so noise is not nudged towards a confirmation.
- **Demo guards**: optional access code, sessions-per-hour limit, per-session time limit, `Cache-Control: no-cache` so a redeploy never leaves a stale page.
- **Offline mode** (`ASKFIRST_MODEL=fake`, the default) runs the full UI with a rule-based fake model; `/say <text>` simulates speech in that mode only. `ASKFIRST_MODEL=selfconfirm` runs a model that tries to confirm its own actions, for the demo's "the model cannot fake it" scene.
