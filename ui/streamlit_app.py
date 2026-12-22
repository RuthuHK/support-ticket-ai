"""Step 7: a minimal UI. It only talks to the API, so there is no duplicated logic."""
import os

import httpx
import pandas as pd
import streamlit as st

API = os.getenv("API_URL", "http://127.0.0.1:8000")
SAMPLES = [
    "How many tickets are currently open?",
    "Which agent resolved the most tickets this month?",
    "Show me all Critical tickets not resolved within 12 hours.",
    "What is the average customer rating for Technical category tickets?",
    "Are there any anomalies in resolution times this week?",
]


def call(method: str, path: str, **kwargs):
    """Call the API and turn any failure into a readable message."""
    try:
        response = httpx.request(method, API + path, timeout=150, **kwargs)
    except httpx.HTTPError as exc:
        st.error(f"The API is not reachable at {API}. ({exc})")
        return None
    if response.is_error:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        st.error(detail if isinstance(detail, str) else "Please enter 3 to 500 characters.")
        return None
    return response.json()


st.set_page_config(page_title="Support Ticket AI", layout="wide")
st.title("Support Ticket AI")

health = call("GET", "/health")
if not health:
    st.stop()
data = health["data"]
st.caption(f"{data['tickets']} tickets, {data['first_ticket']} to {data['last_ticket']}. "
           f"Dates such as 'this week' are relative to {data['as_of']}. "
           f"Model: {health['llm']['model']} ({health['llm']['provider']})")
if not health["llm"]["configured"]:
    st.warning("No LLM key is set, so questions won't work yet. Add GROQ_API_KEY to .env.")

ask_tab, anomaly_tab = st.tabs(["Ask a question", "Anomalies"])

with ask_tab:
    sample = st.selectbox("Try a sample", SAMPLES, index=None, placeholder="Choose a sample question")
    with st.form("ask"):
        question = st.text_input("Your question", value=sample or "")
        submitted = st.form_submit_button("Ask", type="primary")
    if submitted:
        with st.spinner("Working on it..."):
            reply = call("POST", "/query", json={"question": question})
        if reply:
            (st.success if reply["answerable"] else st.info)(reply["answer"])
            if reply["assumption"]:
                st.caption(f"Assumption: {reply['assumption']}")
            if reply["rows"]:
                st.dataframe(pd.DataFrame(reply["rows"]), hide_index=True)
            if reply["truncated"]:
                st.caption("Only the first 200 rows are shown.")
            if reply["sql"]:
                with st.expander("SQL used"):
                    st.code(reply["sql"], language="sql")

with anomaly_tab:
    kind = st.selectbox("Type", ["All", "stale_high_priority", "long_resolution",
                                 "resolved_before_response"])
    found = call("GET", "/anomalies", params={} if kind == "All" else {"type": kind})
    if found:
        st.metric("Flags", found["total"])
        st.dataframe(pd.DataFrame(found["anomalies"]), hide_index=True)
