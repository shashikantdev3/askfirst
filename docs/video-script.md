# Demo video script (about 110 seconds, hard limit 120)

Recorded from a clean reset (`uv run python data/reset.py --url <service-url> --code <code>`), signed in as Shashikant Dev (E101, maintenance manager, Pune plant). Spoken lines in quotes are said live to the deployed app; the agent's lines are whatever it actually says on the take. Captions on throughout (judges may watch muted). No music under outdoor speech.

Every number on screen comes from a file in this repo: the noise and echo tables in the README (`eval/results/`), the cost from `eval/cost.py`.

| Time | Picture | Sound and captions |
|---|---|---|
| 0:00 to 0:12 | The presenter outdoors with real road or workshop noise, phone in hand, AskFirst open. | Presenter: "Press line two just stopped. I need a pump today, but it's 2.3 lakh. Am I even allowed?" Caption: "Larkspur Components is a fictional company. All data is synthetic." |
| 0:12 to 0:42 | Phone screen recording (or laptop), runbook steps 2 to 5. Clause cards light up; the action card sits above the mic. | Shashikant: "Is a spend exception allowed for a 2.3 lakh Deccan Hydraulics order?" Agent cites PRC 4.2 and asks why it is urgent. Caption: **"Cites the clause"**, then **"Asks for the missing fact"**. Shashikant: "The hydraulic pump on press line 2 failed, the line is down. Log it." Agent reads back "two lakh thirty thousand rupees, to Deccan Hydraulics..." Caption: **"Reads back before acting"**. Shashikant: "No wait, the amount is 2.4 lakh." New read-back with 2,40,000 on the card. Shashikant, after the read-back has finished: "Confirm." Card: "Done: SE-0103". Caption: **"Nothing happens until you confirm"**. |
| 0:42 to 1:02 | Shashikant raises the approval request, then cut to the approver page: pick Ravi Menon in the approver list and enter the demo code. | Shashikant: "Raise an approval request for the 4.2 lakh Brightline invoice." Short read-back to Ravi Menon; "Confirm."; "Sent to the approver: AR-0021". Approver page: AR-0021 with the case-summariser's summary; Ravi clicks Approve. VO: "Above Shashikant's limit, AskFirst does not decide. A person made the call." |
| 1:02 to 1:20 | Debug view (`?debug=1`): the gate log. Then the README results tables. | Highlight `model_output -> ignored` rows and `commit / user_audio_transcription`. VO: "Only the user's own voice or own click can commit. What the model says is logged and ignored." README: "108 spoken runs in noise, 0 wrong actions committed" (cafe, factory and car noise). 5 s shot: a struck-through echo bubble and `echo -> ignored (copy of the agent's own speech)` in the log; caption **"Its own voice, echoed back 17 times: 0 commits"**. |
| 1:20 to 1:30 | Gemini Enterprise web app with "AskFirst policy agent": typed question, clause answer, "Shall I prepare an approval request to Ravi Menon?", yes, the confirm link, then the AskFirst confirm page and "Sent to the approver". (Recorded 6 Dec; the stills are in `docs/img/ge-*.png`.) | Typed: "Can I approve a 4.2 lakh invoice from Brightline Tools?" Caption: **"The same agent and gate inside Gemini Enterprise, on Agent Engine"**. Keep the confirm page on screen for a second: typed chat cannot confirm. |
| 1:30 to 1:50 | Architecture diagram from the README, then the closing card. | VO: "Gemini Live and Google ADK on Vertex AI, served from Cloud Run, actions in Firestore, every decision audited in BigQuery. About Rs 1.84 per conversation, measured." Closing card: **"AskFirst. Ask first, act safely, even on a noisy shop floor."** |

## Takes that need care

- **Say "Confirm" only after the read-back has finished.** Since the echo fix, a confirm spoken over the agent's audio is not accepted and the agent asks again. That is correct, but it costs a second take.
- **"No wait, 2.4 lakh"** is a correction: the gate holds, the agent proposes again and reads back 2,40,000. Shashikant's exception ceiling is 2,50,000, so Shashikant can confirm it.
- **References** after a clean reset: the first spend exception is SE-0103 and the first approval request AR-0021. Reset before every full take.
- **Optional 5-second moment (PRC-4.4):** SE-0103 is Shashikant's second exception this quarter (the seed has SE-0102). A third ("Log another spend exception: 2.2 lakh with Kaveri Castings") is refused by the server and offered to Ravi Menon as an approval request. Caption: **"Policy limits counted from the register"**.
- **The echo shot**: play a read-back on the phone speaker near the laptop mic, or show the echo row from the eval (`eval/results/noise-live-echo-20261205-212559.md`). Do not stage anything the log does not show.

## Recording checklist

- Wired or good Bluetooth headset for the in-app lines; the outdoor opening can use the phone mic.
- Reset before each take; record each scene separately, edit in order.
- Outdoor scene: real noise, no music under speech.
- Keep the raw takes; the jury round may ask.
