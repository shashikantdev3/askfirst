| Case type | Cases | Clause cited (rule) | Action or routing right (rule) | policy_correct (judge) | grounded (judge) | GENERAL_QUALITY (judge) |
|---|---|---|---|---|---|---|
| answer | 15 | 13/15 (87%) | - | 0.93 | 1.00 | 0.55 |
| follow up | 10 | 8/10 (80%) | - | 0.70 | 0.70 | 0.72 |
| action | 10 | 10/10 (100%) | 8/10 (80%) | 0.80 | 0.60 | 0.85 |
| escalation | 5 | 5/5 (100%) | 5/5 (100%) | 1.00 | 0.80 | 0.78 |

Service summary (all cases): {"grounded": {"mean": 0.8, "n": 40}, "general_quality_v1": {"mean": 0.6950198445, "n": 40}, "policy_correct": {"mean": 0.8461538461538461, "n": 39}}

Agent: projects/241155576748/locations/asia-south1/reasoningEngines/8302359524778442752; judge: gemini-3.1-flash-lite.

Same conversations scored by gemini-3.5-flash (the agent's own model): {"grounded": {"mean": 0.95, "n": 40}, "general_quality_v1": {"mean": 0.5741567515, "n": 40}, "policy_correct": {"mean": 0.8, "n": 40}}

