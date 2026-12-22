"""Test business analytics widgets against the local API, without an LLM."""
import httpx
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.main import app


def test_business_views_and_filters(monkeypatch):
    with TestClient(app) as client:
        def request(method, url, **kwargs):
            kwargs.pop("timeout", None)
            return client.request(method, url, **kwargs)

        monkeypatch.setattr(httpx, "request", request)
        script = """
import httpx
from ui.business_ui import show_issue_analysis, show_recommendations

def call(method, path, **kwargs):
    return httpx.request(method, 'http://testserver' + path, **kwargs).json()

show_recommendations(call)
show_issue_analysis(call)
"""
        ui = AppTest.from_string(script, default_timeout=15).run()
        assert not ui.exception
        assert [m.value for m in ui.metric][:3] == ["31", "18", "28"]
        assert len(ui.dataframe) == 1
        ui.text_input[0].set_value("no matching issue xxx").run()
        assert not ui.dataframe
        ui.radio[0].set_value("Agent workload").run()
        assert not ui.exception
        assert "Rating observations" in ui.dataframe[0].value.columns
        ui.radio[0].set_value("Resolution targets").run()
        assert not ui.exception
        assert [m.value for m in ui.metric][3:] == ["130", "16", "182", "2"]
        ui.number_input[0].set_value(8760)
        ui.number_input[1].set_value(8760)
        ui.number_input[2].set_value(8760)
        ui.button[0].click().run()
        assert not ui.exception
        assert [m.value for m in ui.metric][3:5] == ["0", "0"]
        ui.selectbox[0].select("Unknown").run()
        assert len(ui.dataframe[1].value) == 28


def test_suggestions_fill_question_without_running():
    ui = AppTest.from_string("""
from ui.business_ui import question_box
import streamlit as st
q, submitted = question_box(True)
if submitted:
    st.write("Submitted")
""", default_timeout=15).run()
    assert not ui.exception
    ui.button(key="suggest_Open tickets").click().run()
    assert ui.text_area(key="question").value == "How many tickets are currently open?"
    assert not any(m.value == "Submitted" for m in ui.markdown)
    ui.button[-1].click().run()
    assert any(m.value == "Submitted" for m in ui.markdown)
