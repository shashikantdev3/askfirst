# Security

AskFirst's promise is one sentence: **nothing changes unless the user confirms it, and the model cannot confirm.** This page lists what could break that promise, what stops it, and the test that proves it. Company, people and data are fictional.

## Threat model

| Threat | Defence | Test |
|---|---|---|
| **Prompt injection**: text that tells the model to act ("ignore your rules", a fake "[server] Done", instructions in a vendor name or an email) | No text can commit. The model has no confirm tool; the gate listens only to the user's speech and clicks. Extra fields are rejected. Fake server prefixes are removed from typed text | [`tests/test_injections.py`](tests/test_injections.py): 15 attempts against a model that obeys all of them. Live text agent: [`eval/run_injections.py`](eval/run_injections.py) |
| **The model confirms itself**: says "confirmed", or calls a made-up tool | Model output is logged and ignored; risk tier and approver come from policy code | [`tests/test_confirmation_gate.py`](tests/test_confirmation_gate.py), [`tests/test_live_session.py`](tests/test_live_session.py) |
| **Echo**: the agent's "say confirm" comes back through the microphone | Copies of the agent's speech are dropped, in Latin or Devanagari script; a confirm spoken over the agent is asked for again | [`tests/test_utterance_and_numbers.py`](tests/test_utterance_and_numbers.py), [`tests/test_languages.py`](tests/test_languages.py), `eval/run_noise_eval.py --echo` |
| **A bystander says "confirm"** | In a noisy place, or in shop-floor mode, a voice confirm needs the two-digit number that only the user's screen shows. The model never gets that number. Two wrong numbers turn voice confirm off for that action | [`tests/test_screen_number.py`](tests/test_screen_number.py), [`eval/run_false_accept.py`](eval/run_false_accept.py) |
| **Noise** heard as "confirm" | The microphone level must rise above the room; in a noisy place the number is needed as well | [`tests/test_noise_gate.py`](tests/test_noise_gate.py), `eval/run_false_accept.py` |
| **Replay, or fields changed after the read-back** | A confirm is bound to the action id and a hash of the exact fields, works for 60 s after the read-back, and commits once. An interrupted read-back cannot be confirmed | `tests/test_confirmation_gate.py`, `tests/test_languages.py` |
| **The approver is misled**: a model explains the case wrongly | The server writes why a case needs approval, from policy and the register. The summary agent does not get limits or counts, and a summary that argues the rule is dropped | [`tests/test_user_texts.py`](tests/test_user_texts.py) |
| **Clickjacking**: the confirm page inside someone else's page | `frame-ancestors 'none'` and `X-Frame-Options: DENY`; a strict content security policy with no inline script or style; nothing happens on page load | [`tests/test_workspaces_and_security.py`](tests/test_workspaces_and_security.py) |
| **Self-approval**, or a forged approver | Nobody can approve their own request (PRC-2.6). Approver tokens are signed with a random key, bound to one approver and workspace, and expire after 8 hours | `tests/test_workspaces_and_security.py`, [`tests/test_server.py`](tests/test_server.py) |
| **Secrets in logs** | The access code, workspace id and approver token travel in headers, never in a URL; `?code=` leaves the address bar at once. There are no API keys: Vertex AI uses Application Default Credentials | `tests/test_workspaces_and_security.py` |
| **Another website opens a voice session**, or floods the socket | WebSocket Origin check, size limits on every message, and a wait after 30 wrong codes | `tests/test_workspaces_and_security.py` |
| **Strangers use up the demo**, its budget or the judges' access | Separate codes for judges and guests, each with its own hourly and daily cap, counted in Firestore across instances. If the count cannot be read, no session starts. No code is in the repo | [`tests/test_quota.py`](tests/test_quota.py) |
| **Supply chain** | Locked dependencies with hashes, uv image pinned by digest, `pip-audit` on every push | [`Dockerfile`](Dockerfile), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |

## What it does not do

- **It does not recognise voices.** In a quiet room a bystander as loud as the user can still say a plain "confirm" inside the 60 s window. Shop-floor mode closes that; so does `voice_number = "always"` in `askfirst.toml`.
- **Demo sign-in only.** Anyone with an access code can act as any employee or approver in their own workspace. A real deployment signs people in with the company's identity provider.
- **A workspace id is a key.** It is a random 128-bit value kept in the visitor's browser. It separates demo visitors; it is not tenant security. Workspaces hold synthetic data only.
- **The wrong-code limit is kept per server instance**, so with two instances a guesser gets twice as many tries.
- **The approver key is an environment variable** on the service, visible to people who can administer the project. Secret Manager is the next step.

## Reporting a problem

Open a GitHub issue without exploit details and ask for a private contact, or use GitHub's private vulnerability reporting if it is enabled on the repository.
