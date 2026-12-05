# Submission brief (prototype brief field, max 1024 characters)

The text between the lines is what goes in the form. Numbers are from the real eval runs of 5 and 6 Dec 2026 in eval/results/: noise-live-20261205-154902, -223321, -223813 and 20261206-000712 (108 runs), noise-live-echo-20261205-212559, false-accept-live-20261206-000446, genai-eval-20261205-232131.

---
AskFirst is a voice agent for enterprise policy that asks before it answers and asks before it acts. Employees ask by voice about spend, data sharing or travel; it answers from company policy with the exact clause, and when a deciding fact is missing it asks one short question instead of guessing. It then acts: logs a spend exception, files a compliance ticket, or sends an approval request with an AI case summary. Nothing changes until the user says "confirm": a server-side gate accepts only the user's own speech (or a click), bound to the exact fields, and rejects the agent's echoed voice and noise. Policy code, not the model, sets risk and picks the approver. Built with Google ADK, Gemini Live and Vertex AI; the text agent runs on Agent Engine; Cloud Run, Firestore, BigQuery audit log. Tests: 108 spoken runs in cafe, factory and car noise, 0 wrong actions; echoes and noise-only: 0 commits; Gen AI evaluation service: policy-correct in 35 of 40 cases; about Rs 1.84 per conversation.
---
