"""Business analytics read the original data without modifying it or anomaly rules."""
import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.analytics import agent_workload, recommendations, recurring_issues, sla_monitor
from app.database import run_select
from app.ingest import build_database
from app.main import app
from app.query_engine import QueryEngine

SOURCE = Path(__file__).resolve().parents[1] / "data" / "support_tickets.csv"


@pytest.fixture
def snapshot(tmp_path):
    db = tmp_path / "analytics.db"
    initial_hash = hashlib.sha256(SOURCE.read_bytes()).digest()
    summary = build_database(SOURCE, db)
    yield db, summary
    assert hashlib.sha256(SOURCE.read_bytes()).digest() == initial_hash


def test_recurring_groups(snapshot):
    db, _ = snapshot
    issues = recurring_issues(db)["issues"]
    assert issues[0]["issue"] == "Change notification preferences"
    assert issues[0]["reports"] == 35
    assert issues[0]["unresolved"] == 15
    assert all(row["reports"] >= 2 for row in issues)
    assert recurring_issues(db, 36)["issues"] == []


def test_agent_workload_matches_data(snapshot):
    db, _ = snapshot
    agents = agent_workload(db)["agents"]
    assert sum(a["assigned"] for a in agents) == 500
    assert sum(a["unresolved"] for a in agents) == 173
    assert sum(a["critical_unresolved"] for a in agents) == 31
    actual = run_select(db, "SELECT COUNT(customer_rating) AS n FROM tickets")["rows"][0]["n"]
    assert sum(a["rating_count"] for a in agents) == actual
    assert agents[0]["agent_id"] == "AGT-07"


def test_recommendations_match_original_rules(snapshot):
    db, _ = snapshot
    assert {a["id"]: a["ticket_count"] for a in recommendations(db)["actions"]} == {
        "critical_unresolved": 31, "long_resolution": 18, "resolved_before_response": 28
    }
    assert len(run_select(db, "SELECT * FROM anomalies")["rows"]) == 126


def test_resolution_targets_recompute_without_rewriting(snapshot):
    db, info = snapshot
    original = run_select(db, "SELECT COUNT(*) AS n FROM anomalies")["rows"][0]["n"]
    target = sla_monitor(db, info["as_of"], 12, 24, 48)
    assert target["totals"] == {
        "Overdue": 130, "Resolved late": 16, "Met": 182,
        "Pending within target": 2, "Unknown": 28,
    }
    assert target["monitored"] + target["excluded"] == 500
    relaxed = sla_monitor(db, info["as_of"], 8760, 8760, 8760)
    assert relaxed["totals"]["Overdue"] == 0
    assert relaxed["totals"]["Resolved late"] == 0
    assert relaxed["totals"]["Unknown"] == 28
    assert run_select(db, "SELECT COUNT(*) AS n FROM anomalies")["rows"][0]["n"] == original


def test_rating_query_repair_includes_observation_count(snapshot):
    db, info = snapshot

    class LLM:
        def __init__(self):
            self.calls = 0

        def complete_json(self, messages):
            self.calls += 1
            sql = "SELECT ROUND(AVG(customer_rating),2) AS avg_rating"
            if self.calls == 2:
                sql += ", COUNT(customer_rating) AS rating_count"
            return {"answerable": True, "sql": sql + " FROM tickets WHERE category='Technical'",
                    "answer": "Average rating is {avg_rating}.", "assumption": ""}

    llm = LLM()
    result = QueryEngine(llm, db, info["as_of"]).ask("Average rating for technical tickets?")
    assert llm.calls == 2
    assert result["rows"][0]["avg_rating"] == 3.74
    assert result["rows"][0]["rating_count"] > 0
    assert f"Based on {result['rows'][0]['rating_count']} non-missing ratings" in result["answer"]


def test_question_comparing_with_average_rating_is_still_answered(snapshot):
    db, info = snapshot

    class LLM:
        def complete_json(self, messages):
            return {"answerable": True, "answer": "{n} tickets are rated below average.", "assumption": "",
                    "sql": "SELECT COUNT(*) AS n FROM tickets WHERE customer_rating < "
                           "(SELECT AVG(customer_rating) FROM tickets)"}

    result = QueryEngine(LLM(), db, info["as_of"]).ask("How many tickets are rated below average?")
    assert result["answer"] == f"{result['rows'][0]['n']} tickets are rated below average."


def test_analytics_endpoints_validate_inputs():
    with TestClient(app) as client:
        assert client.get("/analytics/issues", params={"min_reports": 1}).status_code == 422
        assert client.get("/analytics/sla", params={"critical": 0}).status_code == 422
        assert client.get("/analytics/issues").json()["issues"]
        assert client.get("/analytics/agents").json()["agents"]
        assert client.get("/analytics/recommendations").json()["actions"]
        assert client.get("/analytics/sla").json()["monitored"] == 358
