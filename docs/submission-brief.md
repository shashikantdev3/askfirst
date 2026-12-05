# Submission brief (prototype brief field, max 1024 characters)

The text between the lines is what goes in the form. Numbers are from the real eval runs of 5 Dec 2026 (eval/results/noise-live-20261205-154902 and noise-live-echo-20261205-212559).

---
AskFirst is a voice agent for enterprise policy that asks before it answers and asks before it acts. Employees ask by voice about spend, data sharing or travel; it answers from company policy with the exact clause, and when a deciding fact is missing it asks one short question instead of guessing. It then takes real actions: logs a spend exception, files a compliance ticket, or sends an approval request with an AI case summary. Nothing changes until the user says "confirm": a server-side gate accepts only the transcription of the user's own audio (or their click), bound to the exact fields, and drops the agent's own voice echoed back. The model has no confirm tool; policy code, not the model, sets the risk; high-risk cases go to a named approver. Built with Google ADK and Gemini Live on Vertex AI, Cloud Run, Firestore and a BigQuery audit log. Tests: 36 spoken runs in cafe noise to 5 dB, 0 wrong actions; 17 echoed read-backs, 0 commits; about Rs 1.84 per conversation.
---
