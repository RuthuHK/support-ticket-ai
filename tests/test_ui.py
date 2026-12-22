"""Exercise the Streamlit pages against the real API, with a fake LLM."""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.main import app

UI = Path(__file__).resolve().parents[1] / "ui" / "streamlit_app.py"
CHART = "vega_lite_chart"


class FakeLLM:
    """Returns a fixed plan, so no network request is made."""

    def __init__(self, sql, answer):
        self.plan = {"answerable": True, "sql": sql, "answer": answer, "assumption": ""}

    def complete_json(self, messages):
        return self.plan


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    with TestClient(app) as client:
        monkeypatch.setattr(httpx, "request",
                            lambda method, url, **kw: client.request(method, url, **kw))
        yield client


def open_page(name):
    ui = AppTest.from_file(str(UI), default_timeout=15).run()
    ui.radio[0].set_value(name).run()
    assert not ui.exception
    return ui


def metrics(ui):
    return {m.label: m.value for m in ui.metric}


def test_overview(client):
    ui = AppTest.from_file(str(UI), default_timeout=15).run()
    assert not ui.exception
    assert ui.main.title[0].value == "Overview"
    assert [m.value for m in ui.metric] == ["500", "327", "173", "65.4%", "31", "18", "28"]
    assert "Recommended actions" in [s.value for s in ui.subheader]
    assert not ui.error, [e.value for e in ui.error]
    assert len(ui.get(CHART)) == 4
    assert ui.sidebar.expander[0].label == "Connection details"
    assert not ui.sidebar.expander[0].proto.expanded


def test_overview_uses_api_values(monkeypatch):
    replies = {
        "/health": {"data": {"tickets": 4, "status_counts": {"Resolved": 1, "Open": 3},
                             "category_counts": {"Billing": 4}, "first_ticket": "2025-01-01 00:00",
                             "last_ticket": "2025-01-02 00:00", "as_of": "2025-01-02 00:00"},
                    "llm": {"provider": "groq", "model": "m", "configured": True}},
        "/anomalies": {"total": 0, "by_type": {}, "anomalies": []},
        "/analytics/recommendations": {"actions": []},
    }
    monkeypatch.setattr(httpx, "request", lambda method, url, **kw: httpx.Response(
        200, json=replies[httpx.URL(url).path]))
    ui = AppTest.from_file(str(UI), default_timeout=15).run()
    assert not ui.exception
    assert metrics(ui) == {"Total tickets": "4", "Resolved": "1", "Unresolved": "3",
                           "Resolution rate": "25.0%"}
    assert "No anomalies were found for this dataset." in [i.value for i in ui.info]


def test_single_number_is_shown_as_metric(client):
    app.state.engine.llm = FakeLLM("SELECT COUNT(*) AS open_tickets FROM tickets WHERE status='Open'",
                                   "There are {open_tickets} open tickets.")
    ui = open_page("Ask a question")
    ui.button(key="suggest_Open tickets").click().run()
    assert ui.text_area(key="question").value == "How many tickets are currently open?"
    assert not ui.text  # a suggestion only fills the input; it does not run the query
    next(b for b in ui.button if b.label == "Run query").click().run()
    assert not ui.exception
    assert [t.value for t in ui.text] == ["There are 111 open tickets."]
    assert metrics(ui) == {"Open tickets": "111"}
    assert not ui.dataframe
    assert len(ui.get("download_button")) == 1
    assert "COUNT(*)" in ui.code[0].value
    ui.radio[0].set_value("Review anomalies").run()
    ui.radio[0].set_value("Ask a question").run()
    assert metrics(ui) == {"Open tickets": "111"}  # the last result survives page changes


def test_average_rating_is_shown_with_its_sample_size(client):
    app.state.engine.llm = FakeLLM(
        "SELECT ROUND(AVG(customer_rating), 2) AS avg_rating, COUNT(customer_rating) AS rating_count "
        "FROM tickets", "The average is {avg_rating} from {rating_count} ratings.")
    ui = open_page("Ask a question")
    ui.text_area(key="question").input("What is the average rating?")
    next(b for b in ui.button if b.label == "Run query").click().run()
    assert not ui.exception
    assert metrics(ui) == {"Avg rating": "3.75", "Rating count": "327"}
    assert not ui.dataframe


def test_issue_analysis_page(client):
    ui = open_page("Issue analysis")
    assert ui.main.title[0].value == "Issue analysis"
    assert len(ui.dataframe[0].value) == 26


def test_detailed_result_is_shown_as_table(client):
    app.state.engine.llm = FakeLLM("SELECT ticket_id, status FROM tickets LIMIT 3", "Found {row_count}.")
    ui = open_page("Ask a question")
    ui.text_area(key="question").input("Show me three tickets")
    next(b for b in ui.button if b.label == "Run query").click().run()
    assert not ui.exception
    assert len(ui.dataframe[0].value) == 3 and not ui.metric


def test_anomaly_filters(client):
    ui = open_page("Review anomalies")
    assert len(ui.dataframe[0].value) == 126
    ui.selectbox[0].select("stale_high_priority").run()
    assert len(ui.dataframe[0].value) == 80
    ui.selectbox[1].select("critical").run()
    assert len(ui.dataframe[0].value) == 31
    assert len(ui.get("download_button")) == 1
    ui.selectbox[1].select("low").run()
    assert not ui.exception
    assert "No flags match these filters." in [i.value for i in ui.info]


def test_ui_works_without_llm(client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    with client:  # restart the API so it reads the empty key
        ui = open_page("Ask a question")
        assert next(b for b in ui.button if b.label == "Run query").disabled
        ui.radio[0].set_value("Review anomalies").run()
        assert len(ui.dataframe[0].value) == 126
