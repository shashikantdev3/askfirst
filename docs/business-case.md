# Business case

Larkspur Components is fictional. Every number below is either measured in this repository (and linked to the run that produced it), or marked **Assumption**. No market statistics are quoted without a source link; where we have none, we say so.

## The problem

Mid-size manufacturers run on approval limits, vendor rules, data-sharing rules and travel rules. The people who need them (plant managers, team leads, account managers) are on the shop floor, in a car or with a client, not reading policy PDFs. Three things go wrong:

1. **They guess.** A question like "can I approve this?" depends on facts (amount, vendor status, who is asking) that a quick search or a chat assistant does not ask for.
2. **They act late or not at all.** Logging an exception or reporting a wrong email is a separate form in a separate system, so it is skipped.
3. **Nobody can show why a decision was made.** Audit and compliance see the outcome, not the policy basis.

**Assumption**: the target buyer is a company of 500 to 5,000 employees with written approval and data policies and an existing Google Workspace or Gemini Enterprise footprint. We have not run customer interviews for this hackathon.

## Personas

| Persona | Example (fictional) | Needs | What AskFirst does |
|---|---|---|---|
| Employee | Shashikant Dev, maintenance manager, Pune plant | A fast, correct answer while the line is down; the paperwork done without a form | Answers by voice with the clause, asks for the missing fact, prepares the action, commits only on their own "confirm" |
| Approver | Ravi Menon, director, operations | Only the cases that need him, with the facts in one place | Approval requests with a neutral case summary; approve or reject on one page |
| Compliance and audit | Neha Joshi, Data Protection Officer | Breaches reported on time; a record of every decision and its basis | Compliance tickets filed in the moment; BigQuery log of every answer, clause, action and who confirmed it and how |

## Why it would be adopted

- **It is where people already are.** A phone link for voice, with no new app to install. For people at a desk, the same agent is registered in the Gemini Enterprise app, so it sits next to the tools they already use.
- **Policy owners keep control.** Policies are Markdown files with clause ids, owned by Finance, the DPO and HR. Changing a limit is a reviewed text change, not a prompt change.
- **Risk stays with people.** The model never approves anything. Medium-risk actions need the user's own confirmation; high-risk ones go to a named approver.
- **Auditable by default.** Every decision lands in BigQuery with the clause ids and the confirmation source (voice transcription or button).
- **Cheap to run.** See the measured cost per conversation below.

## Pilot plan (8 weeks, one plant)

| Week | Step |
|---|---|
| 1 to 2 | Load the plant's real procurement and data-sharing policies; map clauses; set up Gemini Enterprise access for 30 users |
| 3 to 6 | Live use by maintenance and production managers; weekly review of the audit log with Finance and the DPO |
| 7 to 8 | Compare against the KPIs; decide on rollout |

### KPIs

| KPI | How it is measured | Target (**Assumption**, to be agreed with the pilot sponsor) |
|---|---|---|
| Answers with a correct clause | Weekly sample of the audit log, checked by the policy owner | 90% or more |
| Missing-fact questions asked when needed | Same sample | 100% |
| Wrong actions committed | Audit log plus incident reports | 0 |
| Time from incident to compliance ticket | Ticket timestamp minus incident time | Under 24 hours (DSH-3.1) in every case |
| Spend exceptions logged before the PO | Register entry time versus PO time | 100% |
| Approver time per request | Approver page timestamps | **Assumption**: under 2 minutes |
| Weekly active users | Distinct employees in the audit log | **Assumption**: 60% of pilot users |

## Cost per conversation (from token counts)

Measured from the API's usage metadata in our eval runs, at list prices (USD 1 = Rs 85, an assumption for display). Thinking tokens are counted at the text-output rate. This is a count of reported tokens at list prices, without tax; it has not been checked against an invoice.

| Channel | Conversations measured | Avg input tokens | Avg output tokens | Avg cost (USD) | Avg cost (INR) | Source |
|---|---|---|---|---|---|---|
| Voice, the final build (12 Dec), one action with read-back and confirm, in constant factory noise | 18 | about 18,100 text + 1,400 audio | about 770 text + 520 audio | 0.028 | about 2.35 | `eval/results/noise-live-20261212-181213.jsonl` and `-184811.jsonl` via `eval/cost.py` |
| Voice (Gemini Live, `gemini-3.8-live`), the 5 Dec build, one action with read-back and confirm | 36 | about 14,300 text + 1,100 audio | about 700 text + 370 audio | 0.022 | about 1.84 | `eval/results/noise-live-20261205-154902.jsonl` via `eval/cost.py` |
| Voice, policy questions and escalations (golden set, no action committed) | 30 | about 9,900 text + 370 audio | about 480 text + 320 audio | 0.015 | about 1.24 | `eval/results/golden-live-20261205-223804.jsonl` via `eval/cost.py` |
| Voice, echo test (read-back played back into the mic; no commit) | 18 | about 14,100 text + 1,300 audio | about 780 text + 400 audio | 0.023 | about 1.93 | `eval/results/noise-live-echo-20261205-212559.jsonl` via `eval/cost.py` |

The text channel (the same agent on Agent Engine, registered in Gemini Enterprise) is deployed, but its cost per conversation has not been measured separately, so none is claimed here.

List prices used for the calculation are in `docs/decisions.md` with the date they were checked.

## Return on investment: the scale of the risk against the run cost

An illustration, not a forecast. It sets what AskFirst costs to run (measured) against what the problems it addresses cost when they happen (published sources). We do not claim AskFirst prevents breaches or fraud by itself; it puts the policy, the missing fact and the right approver in front of the person at the moment they decide, and leaves a record.

**What the risks cost (public sources):**

| Risk | Published figure | Source |
|---|---|---|
| A data breach at an Indian organisation | Average cost INR 25.5 crore in 2026, up from INR 22 crore in 2025 | IBM Cost of a Data Breach Report 2026, [IBM India newsroom](https://in.newsroom.ibm.com/India-Records-its-Highest-Average-Cost-of-a-Data-Breach-2026) (3 Aug 2026) |
| Failing to protect personal data, India | Penalty up to Rs 250 crore for failing to take reasonable security safeguards; up to Rs 200 crore for not notifying the Data Protection Board and affected people of a breach | Digital Personal Data Protection Act 2023 and Rules 2025, [PIB explainer](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf) |
| Occupational fraud, which includes purchasing and billing fraud | Organisations lose an estimated 5% of revenue a year | ACFE, [Occupational Fraud 2026: A Report to the Nations](https://www.acfe.com/rttn) |

**What AskFirst costs to run (measured plus stated assumptions):**

- Rs 2.35 per voice conversation, from token counts at list prices over 18 runs of the final build (`eval/results/noise-live-20261212-181213.jsonl` and `-184811.jsonl`).
- **Assumption**: a plant of 2,000 people asks 300 policy questions or actions a working day, 250 days a year. That is 75,000 conversations, about **Rs 1.8 lakh a year** in model cost, plus one warm Cloud Run instance at about USD 0.43 a day (about Rs 13,000 a year).
- Total, about Rs 1.9 lakh a year: **under 0.1% of one average Indian data breach** (Rs 25.5 crore), and a small fraction of the procurement leakage a 5% fraud estimate implies for any manufacturer with revenue in the hundreds of crores.

The KPIs above are how a pilot would test whether the risk actually goes down; the cost side is already measured.

## Pilot feedback

Not collected yet; only real, consented quotes will be added. Each entry will give the role, the company in broad terms, the date, what they tried, the quote and whether they would use it.

| Role | Company (broad) | Date | What they tried | Quote | Would use it? |
|---|---|---|---|---|---|
| | | | | | |

## What it is not

- Not a policy engine that replaces the policy owners: it reads their clauses.
- Not an approver: it never approves.
- Not a data store of personal data: the demo uses synthetic people only.
