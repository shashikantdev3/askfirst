# Google Cloud setup (done by Dev in the console)

Everything involving billing, payment, IAM or project creation is done by a person, not by the agent. No API keys are created at any step.

## 1. Project

1. Console > Manage resources > Create project. Name: `askfirst-hack` (Google adds a suffix to the id if needed). Note the **project id**.
2. Billing account: **AskFirst - Build with Google Gemini Hackathon**.

## 2. Spend caps (before any paid call)

Billing > Budgets & alerts > Create budget. For each row below: scope this project and the one service, period **monthly**, choose **Spend cap enforcement**, and measure **gross cost** (untick "include credits" and discounts). Caps are not instant, so the numbers sit well below the Rs 9,244 credit.

| Budget | Service | Suggested cap |
|---|---|---|
| Cap 1 | Agent Platform (Vertex AI) | Rs 5,000 |
| Cap 2 | Gemini API | Rs 500 (we do not plan to use it; this blocks surprises) |
| Cap 3 | Cloud Run | Rs 1,000 |
| Alert | All services, **credits included**, alerts only | Rs 100: any alert means real money is being charged |

Together the caps are Rs 6,500, below the credit. If the cap screen also offers Cloud Text-to-Speech, add Rs 300 (our use should stay in the free tier).

Firestore, BigQuery and Cloud Storage cannot be capped; our use is tiny.

## 3. Credit scope

Billing > Credits > expand the hackathon credit row. Send the list of services it covers. Until then we do not assume any service is covered.

## 4. APIs to enable

APIs & Services > Enable: Vertex AI API (`aiplatform.googleapis.com`), Cloud Run Admin API, Cloud Build API, Artifact Registry API, Cloud Firestore API, BigQuery API, Cloud Text-to-Speech API.

## 5. Firestore

Firestore > Create database > Native mode, location `asia-south1` (Mumbai), database id `(default)`.

## 6. Local credentials on this PC

The Google Cloud CLI is not installed yet.

```powershell
winget install Google.CloudSDK
```

Then, in a new terminal:

```powershell
gcloud auth application-default login
```

```powershell
gcloud auth application-default set-quota-project <project-id>
```

```powershell
gcloud config set project <project-id>
```

## 7. First test call (agent does this after steps 1 to 6)

One short text call to `gemini-3.8-live` in `asia-south1`, then one 5-second audio round trip. Estimated cost: well under Rs 5.
