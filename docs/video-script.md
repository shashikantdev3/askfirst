# Demo video script (hard limit 120 seconds)

The first video used screenshots and a narrator. This one is built from real recorded sessions: you hear the user, the noise and AskFirst itself. Picture and sound come from the real page on the live Gemini model; only the microphone is replaced by recorded clips, so that every take is repeatable. Each take has a `manifest.json` with the time of every clip, reply, card, refusal and commit.

The five things the problem statement asks a demo to show, and where they are:

| Asked for | In the take |
|---|---|
| Natural turn-taking and an interruption | The user cuts into the read-back ("ruko ruko, amount do lakh chaalees hazaar hai"); playback stops, the action is replaced |
| Another language or code-switching, with background noise | The first half is in Hinglish with factory noise 10 dB below the voice; then the user switches to English and so does the agent |
| A grounded response | The answer cites PRC-4.2 and the clause card lights up |
| A real backend action | SE-0103 in the register, then AR-0021, approved on the approver page |
| Visible response latency | A "Replied in N.N s" chip on every reply, measured, not edited |

## Takes

| Take | View | Content |
|---|---|---|
| H1 | Phone, shop-floor mode, factory noise | Hinglish question, answer with PRC-4.2 and the missing fact, reason and "log kar do", read-back, **interruption**, new read-back with the number on the card, **a bystander says "Confirm" and it is refused**, the user says confirm and the number, SE-0103. Then English: a third exception refused under PRC-4.4, approval request to Ravi Menon, confirm, AR-0021, approver page, Approve |
| D1 | Desktop, gate log open | The same flow up to SE-0103: `model_output -> ignored`, `number -> number_required` for the bystander, then `commit` |

The final video is cut from two sessions of the same evening, and says so on screen.

## Captions that must stay true

- "Local run on the live Gemini model" if the take is a local run.
- The chip values are the real ones for that take. Do not cut inside a reply's waiting time without showing that time was cut.
- "Larkspur Components is a fictional company. All data is synthetic."
- Any number on screen comes from the README results table.
