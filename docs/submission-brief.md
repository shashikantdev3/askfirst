# Submission brief (prototype brief field, max 1024 characters)

The text between the lines is what goes in the form. Numbers are from the real eval runs of 5 Dec 2026 (eval/results/: noise-live-20261205-154902, -223321, -223813, noise-live-echo-20261205-212559 and genai-eval-20261205-232131).

---
AskFirst is a voice agent for enterprise policy that asks before it answers and asks before it acts. Employees ask by voice about spend, data sharing or travel; it answers from company policy with the exact clause, and when a deciding fact is missing it asks one short question instead of guessing. It then acts: logs a spend exception, files a compliance ticket, or sends an approval request with an AI case summary. Nothing changes until the user says "confirm": a server-side gate accepts only the transcription of the user's own audio (or a click), bound to the exact fields, and drops the agent's own voice echoed back. Policy code, not the model, sets risk and picks the approver. Built with Google ADK, Gemini Live and Vertex AI, Cloud Run, Firestore and a BigQuery audit log. Tests: 72 spoken runs in cafe, factory and car noise, 0 wrong actions; 17 echoed read-backs, 0 commits; text agent rated policy-correct in 35 of 40 cases by Google's Gen AI evaluation service; about Rs 1.84 per conversation.
---
