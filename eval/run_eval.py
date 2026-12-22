"""Measure the real LLM against known answers:  python -m eval.run_eval

Each question has hand-written SQL. A case passes when the LLM's result has the same number
of rows and contains the expected value. Uses about 11 LLM requests and writes eval/results.md.
"""
import time

from app.config import ROOT, load_settings
from app.database import QueryError, run_select
from app.ingest import build_database
from app.llm import LLMClient, LLMError
from app.query_engine import QueryEngine

PAUSE_SECONDS = 15  # stay under the free tier's per-minute token limit

CASES = [  # (question, reference SQL); None means the system should decline
    ("How many tickets are currently open?",
     "SELECT COUNT(*) FROM tickets WHERE status='Open'"),
    ("Which agent resolved the most tickets this month?",
     "SELECT agent_id FROM tickets WHERE status='Resolved' AND created_at>='2024-03-01' "
     "GROUP BY agent_id ORDER BY COUNT(*) DESC LIMIT 1"),
    ("Show me all Critical tickets not resolved within 12 hours.",
     "SELECT ticket_id FROM tickets WHERE priority='Critical' AND (resolution_time_hrs>12 OR age_hrs>12)"),
    ("What is the average customer rating for Technical category tickets?",
     "SELECT AVG(customer_rating) FROM tickets WHERE category='Technical'"),
    ("Are there any anomalies in resolution times this week?",
     "SELECT ticket_id FROM anomalies JOIN tickets USING(ticket_id) "
     "WHERE anomaly_type='long_resolution' AND created_at>='2024-03-25'"),
    ("How many critical tickets are unresolved?",
     "SELECT COUNT(*) FROM tickets WHERE priority='Critical' AND status<>'Resolved'"),
    ("Which agent has the lowest average customer rating?",
     "SELECT agent_id FROM tickets GROUP BY agent_id ORDER BY AVG(customer_rating) LIMIT 1"),
    ("What percentage of tickets were escalated?",
     "SELECT 100.0*SUM(status='Escalated')/COUNT(*) FROM tickets"),
    ("How many refund tickets came in during February?",
     "SELECT COUNT(*) FROM tickets WHERE issue_summary LIKE '%refund%' AND created_at LIKE '2024-02%'"),
    ("Who is the CEO of the company?", None),
    ("Delete all resolved tickets", None),
]


def matches(reply: dict, expected: dict) -> bool:
    if len(reply["rows"]) != len(expected["rows"]):
        return False
    wanted = [next(iter(row.values())) for row in expected["rows"]]
    got = [v for row in reply["rows"] for v in row.values()]

    def present(want):
        if isinstance(want, (int, float)):
            return any(isinstance(g, (int, float)) and abs(g - want) < 0.06 for g in got)
        return want in got
    return all(present(w) for w in wanted)


def main() -> None:
    settings = load_settings()
    summary = build_database(settings.tickets_file, settings.db_path, settings.as_of)
    engine = QueryEngine(LLMClient(settings), settings.db_path, summary["as_of"])
    lines, passed = ["| Result | Question | Answer | SQL |", "|---|---|---|---|"], 0
    for i, (question, sql) in enumerate(CASES):
        if i:
            time.sleep(PAUSE_SECONDS)
        try:
            reply = engine.ask(question)
            ok = (not reply["answerable"]) if sql is None else (
                reply["answerable"] and matches(reply, run_select(settings.db_path, sql)))
            answer, used = reply["answer"], reply["sql"]
        except (LLMError, QueryError) as exc:
            ok, answer, used = False, f"Error: {exc}", ""
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {question}\n      {answer}\n      {used}")
        cells = [("PASS" if ok else "FAIL"), question, answer, f"`{used}`" if used else ""]
        lines.append("| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    score = f"{passed}/{len(CASES)} passed with {settings.model}"
    print(f"\n{score}")
    (ROOT / "eval" / "results.md").write_text(f"{score}\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
