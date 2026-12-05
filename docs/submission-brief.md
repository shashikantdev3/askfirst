# Submission brief (prototype brief field, max 1024 characters)

The text between the lines is what goes in the form. Numbers are from the real eval run of 5 Dec 2026 (eval/results/).

---
AskFirst is a voice agent for enterprise policy that asks before it answers and asks before it acts. Employees ask by voice (or in Gemini Enterprise) about spend, data sharing or travel; it answers from company policy with the exact clause, and when a deciding fact is missing it asks one short question instead of guessing. It then takes real actions: logs a spend exception, files a compliance ticket, or sends an approval request with a case summary. Nothing changes until the user says "confirm": a server-side gate accepts only the input transcription of the user's own audio (or their click), bound to the exact fields, with 60 s expiry. The model has no confirm tool, and risk is decided by policy code, not the model; high-risk cases go to a named approver. Built with ADK and Gemini Live (gemini-3.8-live) on Vertex AI, Cloud Run, Firestore and a BigQuery audit log. Noise test: 36 spoken runs in cafe noise down to 5 dB SNR, 0 wrong actions committed; about Rs 1.84 per conversation.
---
