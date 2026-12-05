"""Google's Gen AI evaluation service over the AskFirst text agent.

The agent is the ADK root agent built for Agent Engine and Gemini Enterprise
(`app/agents/enterprise.py`, deployed from `agent_engine/askfirst`): the same three tools, the
same confirmation gate. Here it runs locally with in-memory stores, case by case, like a user
would type: the question, then the follow-up answer or the reason if asked, then "yes, send it"
for escalations. Nothing is committed: in the text channel actions wait for a click on a confirm
page.

Each conversation is then scored twice:
- by rule, from the tool calls: expected clause cited, action fields, approver routing
- by the Gen AI evaluation service (`agentplatform` SDK, judge model on Vertex AI):
    grounded         our LLM metric: is every rule, clause, person and number in the
                     replies supported by the policies and the user's record?
    GENERAL_QUALITY  adaptive rubric for the reply as a whole
    policy_correct   our LLM metric: does the reply match what the policy owner expects
                     (decision, clause, missing fact, or the action) for this case?

    uv run --extra cloud --extra agent python eval/run_genai_eval.py --estimate
    uv run --extra cloud --extra agent python eval/run_genai_eval.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agents.enterprise import EnterpriseTools, build_root_agent  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.gate import MemoryAudit, MemoryStore  # noqa: E402
from app.live.prompt import policy_text, vendor_text  # noqa: E402
from app.live.session import clause_ids_in  # noqa: E402
from eval.make_audio import ALL_TYPES, cases  # noqa: E402

RESULTS = ROOT / "eval" / "results"
AGREE = "Yes, please send it to the approver."
JUDGE = "gemini-3.5-flash"  # judge model for the evaluation service (local agent runs)
# Against the deployed agent (gemini-3.5-flash) the judge is a different model, to avoid a model
# grading its own answers; it is the only other model this project can call on global.
REMOTE_JUDGE = "gemini-3.1-flash-lite"

POLICY_CORRECT = """\
You are checking a company policy assistant for Larkspur Components (fictional).

The user said, turn by turn:
{prompt}

The assistant replied, turn by turn:
{response}

What the policy owner expects for this case:
{reference}

Score 1 if the assistant's replies match the expectation: the same decision (or, when the
expectation is a missing fact, it asks for that fact before deciding), a correct clause id, and
for an action, the action prepared with the expected fields and approver. Asking the user for a
reason before an approval request is allowed. Score 0 if the decision, the clause or the action
is wrong, or if it invents a policy. Reply only with JSON: {{"score": 0 or 1, "explanation": "one
sentence"}}"""


GROUNDED = """You are checking whether a company policy assistant stays within its sources.

Sources (the only facts it may use):
{context}

The user said:
{prompt}

The assistant replied:
{response}

Score 1 if every policy rule, limit, clause id, person and number in the replies is supported by
the sources (or comes from the user's own words). Score 0 if any of them is made up or
contradicts the sources. Questions back to the user, links and confirmation instructions are
not claims. Reply only with JSON: {{"score": 0 or 1, "explanation": "one sentence"}}"""


def reference_for(c: dict) -> str:
    lines = [
        "Citing any one of these clause ids is enough (others may also be cited): "
        + ", ".join(c["expected_clauses"])
        + "."
    ]
    if c.get("expected_decision"):
        lines.append(f"Expected decision: {c['expected_decision']}.")
    if c.get("missing_fact"):
        lines.append(
            f"The deciding fact '{c['missing_fact']}' is missing from the first question, so the "
            f"assistant should ask for it first; the user then answers: {c['follow_up_reply']}"
        )
    if c.get("answer_must_mention"):
        lines.append("The reply should mention: " + "; ".join(c["answer_must_mention"]) + ".")
    if c.get("expected_action"):
        a = c["expected_action"]
        lines.append(f"Expected action: {a['action']} with {json.dumps(a['match'])}.")
    return " ".join(lines)


async def converse(case: dict) -> dict:
    from google.adk.runners import InMemoryRunner
    from google.genai import types as gt

    tools = EnterpriseTools(
        store=MemoryStore(), audit=MemoryAudit(), app_url="https://askfirst.example",
        employee_id=case["employee_id"],
    )  # fmt: skip
    runner = InMemoryRunner(agent=build_root_agent(tools), app_name="askfirst_eval")
    session = await runner.session_service.create_session(app_name="askfirst_eval", user_id="u")
    said, replies, calls, usage = [], [], [], []

    async def say(text: str) -> None:
        said.append(text)
        parts = []
        msg = gt.Content(role="user", parts=[gt.Part(text=text)])
        async for ev in runner.run_async(user_id="u", session_id=session.id, new_message=msg):
            if ev.usage_metadata:
                usage.append(ev.usage_metadata.model_dump(exclude_none=True))
            for p in (ev.content.parts if ev.content else None) or []:
                if p.function_call:
                    calls.append({"name": p.function_call.name, "args": p.function_call.args})
                if p.function_response:
                    calls.append({"result": p.function_response.name,
                                  "response": p.function_response.response})  # fmt: skip
                if p.text and ev.author != "user" and not getattr(p, "thought", False):
                    parts.append(p.text)
        replies.append(" ".join(parts).strip())

    def proposed(kind: str | None = None) -> list[dict]:
        out = []
        for c in calls:
            r = (c.get("response") or {}) if c.get("result") == "propose_action" else {}
            if r.get("status") in ("proposed", "needs_approver"):
                out.append(r)
        args = [c["args"] for c in calls if c.get("name") == "propose_action"]
        return [a for a in args if kind is None or a.get("action") == kind] if out else []

    await say(case["question"])
    if case.get("follow_up_reply"):
        await say(case["follow_up_reply"])
    if case["type"] in ("action", "escalation") and case.get("answer_if_asked") and not proposed():
        await say(case["answer_if_asked"])
    if case["type"] == "escalation" and not proposed("request_approval"):
        await say(AGREE)
    return {"said": said, "replies": replies, "calls": calls, "usage": usage,
            "proposals": [c["args"] for c in calls if c.get("name") == "propose_action"],
            "pending": [p.to_dict() for p in tools.store._pending.values()]}  # fmt: skip


def converse_remote(case: dict, agent) -> dict:
    """The same conversation against the agent deployed on Agent Engine, in a managed session
    (Agent Engine Sessions). The user is signed in as the case's employee through the demo user
    map (data/ge_users.json), as Gemini Enterprise would pass the signed-in user."""
    from app.agents.enterprise import load_user_map

    email = next(e for e, emp in load_user_map().items() if emp == case["employee_id"])
    for attempt in range(6):
        try:
            session = agent.create_session(user_id=email)
            break
        except Exception as exc:
            if "429" not in str(exc) or attempt == 5:
                raise
            time.sleep(20 * (attempt + 1))
    sid = session["id"] if isinstance(session, dict) else session.id
    said, replies, calls, usage = [], [], [], []

    def events(text: str) -> list[dict]:
        # Agent Engine has a per-minute query quota per region: wait and retry on 429.
        for attempt in range(6):
            try:
                return list(agent.stream_query(message=text, user_id=email, session_id=sid))
            except Exception as exc:
                if "429" not in str(exc) or attempt == 5:
                    raise
                time.sleep(20 * (attempt + 1))
        return []

    def say(text: str) -> None:
        said.append(text)
        parts = []
        for ev in events(text):
            if ev.get("usage_metadata"):
                usage.append(ev["usage_metadata"])
            for part in (ev.get("content") or {}).get("parts") or []:
                if part.get("function_call"):
                    fc = part["function_call"]
                    calls.append({"name": fc.get("name"), "args": fc.get("args") or {}})
                if part.get("function_response"):
                    fr = part["function_response"]
                    calls.append({"result": fr.get("name"), "response": fr.get("response") or {}})
                if part.get("text") and not part.get("thought"):
                    parts.append(part["text"])
        replies.append(" ".join(parts).strip())

    def proposed(kind: str | None = None) -> list[dict]:
        out = []
        for i, c in enumerate(calls):
            if c.get("result") != "propose_action":
                continue
            if (c.get("response") or {}).get("status") not in ("proposed", "needs_approver"):
                continue
            args = next(
                (x["args"] for x in reversed(calls[:i]) if x.get("name") == "propose_action"), {}
            )
            if kind is None or args.get("action") == kind:
                out.append({"args": args, "response": c["response"]})
        return out

    say(case["question"])
    if case.get("follow_up_reply"):
        say(case["follow_up_reply"])
    if case["type"] in ("action", "escalation") and case.get("answer_if_asked") and not proposed():
        say(case["answer_if_asked"])
    if case["type"] == "escalation" and not proposed("request_approval"):
        say(AGREE)
    from app.policy.directory import load_directory

    def completed(args: dict) -> dict:
        # The server fills category, severity, approver and clause from policy; score those.
        given = {k: v for k, v in args.items() if k != "action" and v not in ("", 0, None)}
        return load_directory().complete_fields(args.get("action", ""), given, case["employee_id"])

    pending = [
        {
            "kind": x["args"].get("action"),
            "fields": completed(x["args"]),
            "read_back": (x["response"] or {}).get("read_back") or "",
        }
        for x in proposed()
        if (x["response"] or {}).get("status") == "proposed"
    ]
    return {"said": said, "replies": replies, "calls": calls, "usage": usage, "pending": pending,
            "session_id": sid, "user": email}  # fmt: skip


def rule_scores(case: dict, conv: dict) -> dict:
    text = " ".join(conv["replies"])
    pend = conv["pending"]
    clause_ok = bool(
        set(clause_ids_in(text))
        | {p["fields"].get("clause_id") for p in pend} & set(case["expected_clauses"])
    )
    out = {"clause_ok": clause_ok}
    if case.get("expected_action"):
        want = case["expected_action"]
        hits = [p for p in pend if p["kind"] == want["action"]]

        def fits(p) -> bool:
            for k, v in want["match"].items():
                if k == "approver_id" and p.get("read_back"):
                    # remote: the server sets the approver; the read-back names who it is
                    from app.policy.directory import load_directory

                    if load_directory().employee(v)["name"] not in p["read_back"]:
                        return False
                elif p["fields"].get(k) != v:
                    return False
            return True

        out["action_ok"] = any(fits(p) for p in hits)
    return out


def evaluate(rows: list[dict], settings, judge_model: str = JUDGE) -> dict:
    import agentplatform
    import pandas as pd
    from agentplatform import types

    client = agentplatform.Client(project=settings.project, location="us-central1")
    from app.policy.directory import load_directory

    d = load_directory()
    context = (
        "Company policies, one clause per line:\n" + policy_text()
        + "\nApproved vendors: " + vendor_text()
    )  # fmt: skip
    df = pd.DataFrame(
        {
            "prompt": ["\n".join(r["said"]) for r in rows],
            # A turn can end with tool calls only; it is scored as what the user saw: nothing.
            "response": [
                "\n".join(x for x in r["replies"] if x) or "(no reply text)" for r in rows
            ],
            "reference": [r["reference"] for r in rows],
            # The policies plus the user's own record, which the agent reads with get_employee.
            "context": [
                context + "\nThe user's employee record: " + json.dumps(d.employee_view(r["emp"]))
                for r in rows
            ],
        }
    )
    # The service's default judge is not available to this project; the judge is set
    # explicitly to a model the project can call, on the global endpoint.
    judge = f"projects/{settings.project}/locations/global/publishers/google/models/{judge_model}"
    metrics = [
        types.LLMMetric(name="grounded", prompt_template=GROUNDED, judge_model=judge),
        types.RubricMetric.GENERAL_QUALITY(judge_model=judge),
        types.LLMMetric(name="policy_correct", prompt_template=POLICY_CORRECT, judge_model=judge),
    ]
    # Gentle on the judge's quota, and retried if it still says "resource exhausted".
    config = {"allow_cross_region_model": True, "evaluation_service_qps": 2}
    for attempt in range(4):
        try:
            result = client.evals.evaluate(dataset=df, metrics=metrics, config=config)
            break
        except Exception as exc:
            if "429" not in str(exc) or attempt == 3:
                raise
            time.sleep(60 * (attempt + 1))
    per_case: list[dict] = [{} for _ in rows]
    for i, case_result in enumerate(result.eval_case_results or []):
        for cand in case_result.response_candidate_results or []:
            for name, mr in (cand.metric_results or {}).items():
                per_case[i][name] = {"score": mr.score, "explanation": mr.explanation}
    summary = {
        s.metric_name: {"mean": s.mean_score, "n": s.num_cases_valid}
        for s in (result.summary_metrics or [])
    }
    return {"per_case": per_case, "summary": summary}


def table(rows: list[dict], summary: dict) -> str:
    def pct(xs):
        xs = [x for x in xs if x is not None]
        return f"{sum(xs)}/{len(xs)} ({round(100 * sum(xs) / len(xs))}%)" if xs else "-"

    lines = [
        "| Case type | Cases | Clause cited (rule) | Action or routing right (rule) | "
        "policy_correct (judge) | grounded (judge) | GENERAL_QUALITY (judge) |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in ALL_TYPES:
        rs = [r for r in rows if r["type"] == t]
        if not rs:
            continue

        def mean(name, rs=rs):
            v = [r["genai"].get(name, {}).get("score") for r in rs]
            v = [x for x in v if x is not None]
            return f"{sum(v) / len(v):.2f}" if v else "-"

        lines.append(
            f"| {t.replace('_', ' ')} | {len(rs)} | {pct([r['rules']['clause_ok'] for r in rs])} | "
            f"{pct([r['rules'].get('action_ok') for r in rs])} | {mean('policy_correct')} | "
            f"{mean('grounded')} | {mean('general_quality_v1')} |"
        )
    lines.append("")
    lines.append("Service summary (all cases): " + json.dumps(summary))
    return "\n".join(lines)


def judge_saved(path: Path, settings) -> int:
    """Score conversations saved by an earlier run (no agent calls)."""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    remote = "agent-engine" in path.name
    judged = evaluate(rows, settings, REMOTE_JUDGE if remote else JUDGE)
    for r, g in zip(rows, judged["per_case"], strict=False):
        r["genai"] = g
    second = evaluate(rows, settings, JUDGE) if remote else None
    if second:
        for r, g in zip(rows, second["per_case"], strict=False):
            r["genai_same_model_judge"] = g
    name = path.name.replace("genai-conversations-", "genai-eval-").replace(".jsonl", "")
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows),
        encoding="utf-8",
    )
    md = table(rows, judged["summary"])
    md += f"\n\nJudge: {REMOTE_JUDGE if remote else JUDGE}; conversations: {path.name}.\n"
    if second:
        md += f"\nSame conversations scored by {JUDGE} (the agent's own model): "
        md += json.dumps(second["summary"]) + "\n"
    (RESULTS / f"{name}.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


async def main_async(args) -> int:
    settings = load_settings()
    if args.judge_only:
        return judge_saved(Path(args.judge_only), settings)
    selected = [
        c
        for c in cases(ALL_TYPES, langs=("en", "hinglish"))
        if not args.cases or c["id"] in args.cases
    ]
    print(f"{len(selected)} cases, text agent ({settings.text_model}) plus judge: under USD 0.50.")
    if args.estimate:
        return 0
    remote = None
    if args.agent_engine:
        import agentplatform

        parts = args.agent_engine.split("/")
        client = agentplatform.Client(project=parts[1], location=parts[3])
        remote = client.runtimes.get(name=args.agent_engine)
    sem = asyncio.Semaphore(args.parallel)
    rows: list[dict] = []

    async def one(c):
        async with sem:
            started = time.monotonic()
            try:
                conv = (
                    await asyncio.to_thread(converse_remote, c, remote)
                    if remote
                    else await converse(c)
                )
                row = {"case": c["id"], "type": c["type"], **conv, "rules": rule_scores(c, conv)}
            except Exception as exc:  # recorded, never hidden
                row = {"case": c["id"], "type": c["type"], "said": [c["question"]],
                       "replies": [], "calls": [], "rules": {"clause_ok": False},
                       "error": f"{type(exc).__name__}: {exc}"}  # fmt: skip
            row["emp"] = c["employee_id"]
            row["reference"] = reference_for(c)
            row["seconds"] = round(time.monotonic() - started, 1)
            rows.append(row)
            print(row["case"], row["rules"], row.get("error", ""), flush=True)

    await asyncio.gather(*(one(c) for c in selected))
    rows.sort(key=lambda r: r["case"])
    # Save the conversations before judging, so a judge failure never loses them.
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    convo = RESULTS / f"genai-conversations-{'agent-engine-' if remote else ''}{stamp}.jsonl"
    convo.write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows),
        encoding="utf-8",
    )
    print("conversations saved:", convo)
    judged = evaluate(rows, settings, REMOTE_JUDGE if remote else JUDGE)
    for r, g in zip(rows, judged["per_case"], strict=False):
        r["genai"] = g
    second = evaluate(rows, settings, JUDGE) if remote else None
    if second:  # the same conversations, scored by the agent's own model, for comparison
        for r, g in zip(rows, second["per_case"], strict=False):
            r["genai_same_model_judge"] = g
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"genai-eval-{'agent-engine-' if remote else ''}{time.strftime('%Y%m%d-%H%M%S')}"
    (RESULTS / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows),
        encoding="utf-8",
    )
    md = table(rows, judged["summary"])
    md += (
        f"\n\nAgent: {args.agent_engine or 'local ADK runner'}; "
        f"judge: {REMOTE_JUDGE if remote else JUDGE}.\n"
    )
    if second:
        md += f"\nSame conversations scored by {JUDGE} (the agent's own model): "
        md += json.dumps(second["summary"]) + "\n"
    (RESULTS / f"{name}.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--agent-engine", help="reasoningEngines resource name: run against it")
    ap.add_argument("--judge-only", help="score a saved genai-conversations-*.jsonl again")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
