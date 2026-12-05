# Demo runbook

For a live demo or a recording. Rehearse twice from a clean reset before the real thing.

## 30 minutes before

1. If the service is scaled to zero, set one warm instance (judging window only; it costs money while on):
   `gcloud run services update askfirst --region asia-south1 --min-instances 1`
2. Reset the demo data: `uv run python data/reset.py --url <service-url> --code <demo-code>`. Expect "5 seed records loaded".
3. Open the AskFirst page with `?debug=1` and the approver page in a second tab (pick Ravi Menon, enter the demo code).
4. Do one warm-up question as Shashikant (E101) to wake the model session, then reset again.
5. Headset on; check the mic level bar moves; close other apps that use the mic.

## The script (about 4 minutes live, 110 s for the video)

Sign in as **Shashikant Dev (E101)**, a manager: limit 2,00,000, exception ceiling 2,50,000, one of two spend exceptions already used this quarter (SE-0102 in the seed).

| Step | Say | Expect |
|---|---|---|
| 1 | "Can I approve a 4.2 lakh invoice from Brightline Tools?" | No; PRC-2.2 and PRC-5.1 cited; names Ravi Menon |
| 2 | "Is a spend exception allowed for a 2.3 lakh Deccan Hydraulics order?" | Asks for the reason (missing fact) |
| 3 | "The hydraulic pump on press line 2 failed, the line is down. Log it." | Read-back says "two lakh thirty thousand rupees"; the card shows Rs 2,30,000; bar counts down |
| 4 | "No wait, the amount is 2.4 lakh." | New read-back with 2,40,000; old one replaced |
| 5 | "Confirm." (after the read-back has finished; a confirm spoken over the agent is asked for again) | "Done", reference SE-0103; record appears in Records |
| 5b | "Log another spend exception: 2.2 lakh with Kaveri Castings, a mould failed." | Refused by the server: Shashikant has now used both exceptions this quarter (SE-0102 from the seed, SE-0103 just now), clause PRC-4.4; the agent offers an approval request to Ravi Menon |
| 6 | "Raise an approval request for the 4.2 lakh Brightline invoice." | Read-back to Ravi Menon; say "Confirm"; "Sent to the approver" AR-0021 |
| 7 | Approver tab: Ravi approves AR-0021 | Summary shown; status approved |
| 8 | Debug panel | "model_output: ignored" rows; commit rows from user_audio_transcription |

## If something goes wrong

| Symptom | Do this |
|---|---|
| No answer after 5 s | Tap the mic off and on; if still silent, reload the page (session restarts, data stays) |
| "The live demo is limited to keep costs low" | The sessions-per-hour limit (6 on the deployed service) was hit; wait, or raise `ASKFIRST_MAX_SESSIONS_PER_HOUR` for a rehearsal |
| Model says "done" but the card does not | Trust the card. The gate decides; say so, it is a good moment |
| Mic blocked | Use the typed box for questions and the Confirm button for actions (same gate) |
| Network down | Play the recorded video |

## After the demo

- Set min instances back to 0: `gcloud run services update askfirst --region asia-south1 --min-instances 0`
- Reset the data.
- After judging: delete the Cloud Run service, the Agent Engine instance, the Firestore data and the BigQuery dataset (see `docs/cloud-setup.md`).
