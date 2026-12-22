"""Tests use a fake LLM, so they are free, offline and repeatable:  python -m pytest"""
import json

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import llm as llm_module
from app.config import ROOT, load_settings
from app.database import QueryError, run_select
from app.ingest import IngestError, build_database, read_tickets
from app.llm import LLMClient, LLMError
from app.main import app
from app.prompts import build_system_prompt
from app.query_engine import QueryEngine, render_answer
from eval.run_eval import CASES

SOURCE = ROOT / "data" / "support_tickets.csv"


class FakeLLM:
    configured = True

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete_json(self, messages):
        self.calls.append(list(messages))
        return self.replies.pop(0)


def plan(sql, answer="", answerable=True):
    return {"answerable": answerable, "sql": sql, "answer": answer, "assumption": ""}


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "tickets.db"
    build_database(SOURCE, path)
    return path


def scalar(db, sql):
    return next(iter(run_select(db, sql)["rows"][0].values()))


# --- ingestion ---
def test_loads_all_rows_and_uses_dataset_date(tmp_path):
    summary = build_database(SOURCE, tmp_path / "t.db")
    assert summary["tickets"] == 500 and summary["as_of"] == "2024-03-30 18:06"
    build_database(SOURCE, tmp_path / "t.db")  # rebuilding must not duplicate rows
    assert scalar(tmp_path / "t.db", "SELECT COUNT(*) FROM tickets") == 500


def test_xlsx_gives_same_result_as_csv(tmp_path):
    pd.read_csv(SOURCE).to_excel(tmp_path / "t.xlsx", index=False)
    pd.testing.assert_frame_equal(read_tickets(tmp_path / "t.xlsx"), read_tickets(SOURCE), check_dtype=False)


@pytest.mark.parametrize("change", [
    lambda d: d.drop(columns="status"),
    lambda d: d.assign(priority="Urgent"),
    lambda d: d.assign(created_at="not a date"),
    lambda d: pd.concat([d, d]),
    lambda d: d.head(0),
])
def test_bad_files_are_rejected(tmp_path, change):
    change(pd.read_csv(SOURCE)).to_csv(tmp_path / "bad.csv", index=False)
    with pytest.raises(IngestError):
        read_tickets(tmp_path / "bad.csv")


# --- anomalies ---
def test_anomaly_counts(db):
    rows = run_select(db, "SELECT anomaly_type, COUNT(*) n FROM anomalies GROUP BY 1")["rows"]
    assert {r["anomaly_type"]: r["n"] for r in rows} == {
        "long_resolution": 18, "stale_high_priority": 80, "resolved_before_response": 28}


# --- SQL safety ---
@pytest.mark.parametrize("sql", [
    "DELETE FROM tickets", "DROP TABLE tickets", "UPDATE tickets SET status='Open'",
    "SELECT 1; DROP TABLE tickets", "ATTACH DATABASE 'x.db' AS x", "PRAGMA table_info(tickets)",
    "SELECT * FROM sqlite_master", "SELECT load_extension('x')", "", "not sql",
])
def test_unsafe_or_invalid_sql_is_blocked(db, sql):
    with pytest.raises(QueryError):
        run_select(db, sql)
    assert scalar(db, "SELECT COUNT(*) FROM tickets") == 500


def test_runaway_query_is_stopped(db):
    with pytest.raises(QueryError, match="interrupted"):
        run_select(db, "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c")


def test_ctes_and_row_limit(db):
    result = run_select(db, "WITH t AS (SELECT * FROM tickets) SELECT * FROM t")
    assert len(result["rows"]) == 200 and result["truncated"]


# --- query engine ---
def test_answer_uses_database_value(db):
    llm = FakeLLM(plan("SELECT COUNT(*) AS n FROM tickets WHERE status='open'", "There are {n} open tickets."))
    reply = QueryEngine(llm, db, "2024-03-30 18:06").ask("How many open?")
    assert reply["answer"] == "There are 111 open tickets." and len(llm.calls) == 1


def test_failed_sql_is_repaired_once(db):
    llm = FakeLLM(plan("SELECT nope FROM tickets"), plan("SELECT COUNT(*) AS n FROM tickets", "{n} tickets"))
    assert QueryEngine(llm, db, "2024-03-30 18:06").ask("How many?")["answer"] == "500 tickets"
    assert "no such column" in llm.calls[1][-1]["content"]


def test_unanswerable_question_runs_no_sql(db):
    reply = QueryEngine(FakeLLM(plan("", "Not in the data.", False)), db, "2024-03-30 18:06").ask("Weather?")
    assert not reply["answerable"] and reply["rows"] == []


def test_invented_numbers_and_unknown_columns_are_dropped():
    result = {"rows": [{"n": 111}], "truncated": False}
    assert render_answer("There are 42 tickets.", result, "how many") == "n: 111"
    assert render_answer("There are {total}.", result, "how many") == "n: 111"
    assert render_answer("{n} took over 12 hours.", result, "over 12 hours") == "111 took over 12 hours."


def test_empty_result():
    assert "No matching" in render_answer("{n}", {"rows": [{"n": None}], "truncated": False}, "")


def test_prompt_dates():
    prompt = build_system_prompt("2024-03-30 18:06")
    assert "This week starts 2024-03-25" in prompt and "This month starts 2024-03-01" in prompt


def test_eval_reference_sql_is_valid(db):
    for _, sql in CASES:
        if sql:
            assert run_select(db, sql)["rows"]


# --- LLM client ---
def make_client(monkeypatch, handler, key="k"):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setattr(llm_module.time, "sleep", lambda _: None)
    return LLMClient(load_settings(), httpx.MockTransport(handler))


def chat_reply(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_llm_retries_after_rate_limit(monkeypatch):
    replies = [httpx.Response(429, headers={"retry-after": "1"}), chat_reply('{"a": 1}')]
    assert make_client(monkeypatch, lambda _: replies.pop(0)).complete_json([]) == {"a": 1}


@pytest.mark.parametrize("response", [
    httpx.Response(401, text="bad key"), httpx.Response(429), chat_reply("not json"), chat_reply("[1]")])
def test_llm_failures_become_llm_errors(monkeypatch, response):
    with pytest.raises(LLMError):
        make_client(monkeypatch, lambda _: response).complete_json([])


def test_missing_key_is_explained(monkeypatch):
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        make_client(monkeypatch, lambda _: chat_reply("{}"), key="").complete_json([])


# --- API ---
def test_api_endpoints():
    with TestClient(app) as client:
        health = client.get("/health").json()["data"]
        assert health["tickets"] == 500
        assert health["status_counts"] == {"Open": 111, "Resolved": 327, "Escalated": 62}
        assert sum(health["category_counts"].values()) == 500
        assert set(health["category_counts"]) == {"Billing", "Technical", "General"}
        assert client.get("/anomalies").json()["total"] == 126
        assert client.get("/anomalies", params={"type": "long_resolution"}).json()["total"] == 18
        assert client.get("/anomalies", params={"type": "x"}).status_code == 422
        assert client.post("/query", json={"question": "  "}).status_code == 422

        engine = app.state.engine
        engine.llm = FakeLLM(plan("SELECT COUNT(*) AS n FROM tickets", "{n} tickets"))
        assert client.post("/query", json={"question": "How many?"}).json()["answer"] == "500 tickets"
        engine.llm = FakeLLM(plan("DROP TABLE tickets"), plan("DROP TABLE tickets"))
        assert client.post("/query", json={"question": "Drop it"}).status_code == 422
