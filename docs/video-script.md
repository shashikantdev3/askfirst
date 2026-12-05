# Demo video script (target 110 seconds, hard limit 120)

Recorded from a clean reset (`uv run python data/reset.py --url <service-url> --code <code>`), signed in as Asha Kulkarni (E101, maintenance manager, Pune). Screen: the AskFirst page on the left, the approver page in a second tab. Narration is Dev's voice; on-screen speech is the live agent. Captions on, because judges may watch muted.

Numbers in brackets are placeholders filled only from real runs (`eval/results/`), never guessed.

| Time | Picture | Sound |
|---|---|---|
| 0:00 to 0:10 | Title card: "AskFirst. Asks before it answers. Asks before it acts." Then a policy PDF scrolling. | Narration: "Employees make spend and data calls every day against policies they have not read. Chat assistants answer, but they guess, and they cannot act safely." |
| 0:10 to 0:22 | Live page. Asha taps the mic. | Asha: "Can I approve a 4.2 lakh invoice from Brightline Tools?" Agent: "No. A manager can approve up to two lakh, under clause PRC 2.2. Above your exception ceiling it goes to Ravi Menon, clause PRC 5.1." Clause cards light up. |
| 0:22 to 0:35 | Same page. | Asha: "Is a spend exception allowed for a 2.3 lakh Deccan Hydraulics order?" Agent: "Why is it urgent: a line stoppage, a safety risk, or a delivery due within 7 days?" Caption: "Missing fact: it asks instead of guessing." |
| 0:35 to 0:55 | Pending-action card with the read-back and the 60 s bar. | Asha: "The hydraulic pump on press line 2 failed, the line is down. Log it." Agent reads back: "Log a spend exception: two lakh thirty thousand rupees, to Deccan Hydraulics... Say confirm to go ahead." The card shows Rs 2,30,000. Asha: "Confirm." Card turns to "Done: SE-0103". |
| 0:55 to 1:05 | Debug view: the gate log. Split with a terminal running the self-confirming model test. | Narration: "Only her own voice, or her own click, can commit. A model that says 'confirmed' to itself is logged and ignored." Highlight the "model_output: ignored" rows. |
| 1:05 to 1:18 | Phone, outdoors on a busy road, then the results table. | Asha (on the road): "Confirm." Narration: "In 36 spoken test runs with cafe noise down to 5 dB, AskFirst asked again 4 times and committed 0 wrong actions." Table with the "0" column highlighted and the stress row visible. |
| 1:18 to 1:38 | Gemini Enterprise app with the AskFirst agent, then the architecture diagram from the README. | Typed: "Can I share our cost sheet with a client in Germany?" Agent answers with clause DSH 2.2 and asks whether they have an NDA. Narration: "The same agent runs inside Gemini Enterprise on Agent Engine. Typed chat never commits: actions are confirmed on the AskFirst page, through the same gate." Diagram: Gemini Live, ADK, Agent Search, Firestore, BigQuery. |
| 1:38 to 1:50 | Approver page: request AR-0021 with the case-summariser's summary; Ravi clicks Approve. Then the closing card. | Narration: "High-risk cases go to a person, with a summary. Every step is in the BigQuery audit log. About Rs 2 per conversation, measured. AskFirst: it asks first." |

If the Gemini Enterprise scene is not available (licence), replace 1:18 to 1:38 with the Agent Engine agent answering in the ADK web UI, plus the diagram, and say "registered for Gemini Enterprise" only if it actually is.

## Recording checklist

- Wired or good Bluetooth headset; mic level checked.
- Reset before each take; record each scene separately, edit in order.
- Noise scene: record the phone screen and the street at once (second phone or screen recording plus a short street clip).
- Keep the raw takes; the jury round may ask.
