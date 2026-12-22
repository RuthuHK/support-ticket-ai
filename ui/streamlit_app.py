"""Streamlit interface for the support ticket API."""
import os

import altair as alt
import httpx
import pandas as pd
import streamlit as st

API = os.getenv("API_URL", "http://127.0.0.1:8000")
SUGGESTIONS = {  # button label: question placed in the input
    "Open tickets": "How many tickets are currently open?",
    "Top agent this month": "Which agent resolved the most tickets this month?",
    "Slow Critical tickets": "Show me all Critical tickets not resolved within 12 hours.",
}
ANOMALY_NAMES = {
    "stale_high_priority": "Overdue high-priority ticket",
    "long_resolution": "Unusually long resolution",
    "resolved_before_response": "Resolution before response",
}
SEVERITIES = ["critical", "high", "medium", "low"]
SEVERITY_COLORS = {"Critical": "#f6d9d5", "High": "#fae7d3", "Medium": "#f8f2d4", "Low": "#e9eff0"}
ACCENT = "#285d65"
INK = "#243238"


def call(method: str, path: str, **kwargs):
    """Keep service errors visible in the UI instead of crashing the page."""
    try:
        response = httpx.request(method, API + path, timeout=150, **kwargs)
    except httpx.HTTPError:
        st.error(f"Cannot reach the API at {API}. Start the project with python run.py.")
        return None
    if response.is_error:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        st.error(detail if isinstance(detail, str) else "Please enter 3 to 500 characters.")
        return None
    return response.json()


def use_suggestion(text):
    st.session_state.question = text


def bar_chart(counts: dict, total: int):
    """Horizontal bars labelled with the count and share, in the order given."""
    frame = pd.DataFrame({"name": list(counts), "count": list(counts.values())})
    frame["share"] = frame["count"] / total if total else 0.0
    frame["label"] = [f"{c:,} ({s:.0%})" for c, s in zip(frame["count"], frame["share"])]
    base = alt.Chart(frame).encode(
        # Leave room to the right of the longest bar for its label.
        x=alt.X("count:Q", axis=None, scale=alt.Scale(domain=[0, max(frame["count"].max(), 1) * 1.3])),
        y=alt.Y("name:N", sort=list(counts), title=None,
                axis=alt.Axis(labelLimit=220, labelColor=INK, labelFontSize=13,
                              ticks=False, domain=False, labelPadding=8)),
        tooltip=[alt.Tooltip("name:N", title="Group"), alt.Tooltip("count:Q", title="Count", format=","),
                 alt.Tooltip("share:Q", title="Share", format=".1%")],
    )
    bars = base.mark_bar(color=ACCENT, size=18, cornerRadiusEnd=4)
    labels = base.mark_text(align="left", dx=6, color=INK, fontSize=13).encode(text="label:N")
    st.altair_chart((bars + labels).properties(width="container", height=36 * len(frame) + 10))


def show_overview_page(health):
    data = health["data"]
    status, total = data["status_counts"], data["tickets"]
    resolved = status.get("Resolved", 0)
    st.title("Overview")
    st.caption(f"Support tickets created {data['first_ticket'][:10]} to {data['last_ticket'][:10]}.")
    cols = st.columns(4)
    cols[0].metric("Total tickets", f"{total:,}")
    cols[1].metric("Resolved", f"{resolved:,}")
    cols[2].metric("Unresolved", f"{total - resolved:,}", help="Open and Escalated tickets.")
    cols[3].metric("Resolution rate", f"{resolved / total:.1%}", help="Resolved tickets / all tickets.")

    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Tickets by status")
        bar_chart(status, total)
    with right:
        st.subheader("Tickets by category")
        bar_chart(data["category_counts"], total)

    result = call("GET", "/anomalies")
    if result is None:
        return
    st.divider()
    st.subheader("Anomaly summary")
    if not result["total"]:
        st.info("No anomalies were found for this dataset.")
        return
    tickets = len({row["ticket_id"] for row in result["anomalies"]})
    st.caption(f"{result['total']:,} flags across {tickets:,} tickets. "
               "See Review anomalies for the details.")
    severities = [row["severity"] for row in result["anomalies"]]
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("**By type**")
        bar_chart({name: result["by_type"].get(kind, 0) for kind, name in ANOMALY_NAMES.items()},
                  result["total"])
    with right:
        st.markdown("**By severity**")
        bar_chart({s.title(): severities.count(s) for s in SEVERITIES}, result["total"])


def single_number(reply):
    """Return (label, value) if the result is one number, otherwise None."""
    if len(reply["rows"]) != 1 or len(reply["columns"]) != 1:
        return None
    name = reply["columns"][0]
    value = reply["rows"][0][name]
    if not isinstance(value, (int, float)):
        return None
    text = f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
    label = name.replace("_", " ")
    return label[:1].upper() + label[1:], text


def show_question_page(health):
    st.title("Ask a question")
    st.caption("Ask about ticket volume, agent performance, resolution times or anomalies.")
    configured = health["llm"]["configured"]
    if not configured:
        st.warning("Question answering needs an LLM. Set GROQ_API_KEY in .env "
                   "or configure Ollama, then restart the app. Anomaly review is still available.")

    st.caption("Suggested questions")
    for i, (col, label) in enumerate(zip(st.columns(len(SUGGESTIONS)), SUGGESTIONS)):
        text = SUGGESTIONS[label]
        col.button(label, key=f"suggestion_{i}", help=text, on_click=use_suggestion, args=(text,))
    with st.form("ask"):
        question = st.text_area("Your question", key="question", height=100,
                                placeholder="e.g. How many Critical tickets are unresolved?",
                                max_chars=500)
        submitted = st.form_submit_button("Run query", type="primary", disabled=not configured)

    if submitted:
        st.session_state.pop("reply", None)
        if len(question.strip()) < 3:
            st.warning("Enter a question of at least 3 characters.")
        else:
            with st.spinner("Running query..."):
                reply = call("POST", "/query", json={"question": question.strip()})
            if reply is not None:
                st.session_state.reply = reply

    reply = st.session_state.get("reply")
    if not reply:
        return
    st.divider()
    st.subheader("Result")
    st.caption(reply["question"])
    if reply["answerable"]:
        # Render model text literally; SQL and returned rows are the source of evidence.
        st.text(reply["answer"])
    else:
        st.info(reply["answer"])
    if reply["assumption"]:
        st.caption(f"Assumption: {reply['assumption']}")
    rows = reply["rows"]
    if rows:
        frame = pd.DataFrame(rows, columns=reply["columns"])
        number = single_number(reply)
        if number:
            st.metric(*number)
        else:
            st.dataframe(frame, hide_index=True)
        st.download_button("Download result (CSV)", frame.to_csv(index=False),
                           file_name="query_result.csv", mime="text/csv")
    if reply["truncated"]:
        st.caption("Showing the first 200 rows; the total may be higher.")
    if reply["sql"]:
        with st.expander("View SQL"):
            st.code(reply["sql"], language="sql")


def show_anomaly_page():
    st.title("Review anomalies")
    st.caption("Rule-based flags for unusual resolution times, overdue urgent tickets "
               "and possible timestamp errors.")
    result = call("GET", "/anomalies")
    if result is None:
        return

    rows = pd.DataFrame(result["anomalies"])
    for col, (kind, name) in zip(st.columns(3), ANOMALY_NAMES.items()):
        col.metric(name, result["by_type"].get(kind, 0))
    if rows.empty:
        st.info("No anomalies were found for this dataset.")
        return

    left, right = st.columns(2)
    with left:
        kind = st.selectbox("Anomaly type", ["All", *ANOMALY_NAMES],
                            format_func=lambda x: ANOMALY_NAMES.get(x, x))
    with right:
        severity = st.selectbox("Severity", ["All", *SEVERITIES],
                                format_func=str.title)
    filtered = rows
    if kind != "All":
        filtered = filtered[filtered["anomaly_type"] == kind]
    if severity != "All":
        filtered = filtered[filtered["severity"] == severity]

    st.caption(f"Showing {len(filtered)} of {result['total']} flags, most severe first.")
    column_names = {
        "ticket_id": "Ticket", "severity": "Severity", "anomaly_type": "Flag", "reason": "Reason",
        "status": "Status", "priority": "Priority", "agent_id": "Agent", "category": "Category",
        "created_at": "Created", "value_hrs": "Observed (hrs)", "threshold_hrs": "Limit (hrs)",
        "issue_summary": "Issue",
    }
    display = filtered.assign(
        anomaly_type=filtered["anomaly_type"].map(ANOMALY_NAMES),
        severity=filtered["severity"].str.title(),
    )[list(column_names)].rename(columns=column_names)
    styled = display.style.format(precision=1).map(
        lambda value: f"background-color: {SEVERITY_COLORS[value]}; color: {INK}", subset=["Severity"])
    st.dataframe(styled, hide_index=True, height=420,
                 column_config={"Reason": st.column_config.TextColumn(width="large"),
                                "Issue": st.column_config.TextColumn(width="large")})
    if not filtered.empty:
        st.download_button("Download filtered anomalies (CSV)", filtered.to_csv(index=False),
                           file_name="anomalies.csv", mime="text/csv")
    else:
        st.info("No flags match these filters.")
    with st.expander("How flags are calculated"):
        st.markdown(
            "- **Overdue high-priority ticket:** High or Critical and not resolved after 24 hours.\n"
            "- **Unusually long resolution:** above the priority group's Q3 + 1.5 × IQR threshold.\n"
            "- **Resolution before response:** recorded resolution precedes the first response. "
            "This may indicate a logging error."
        )


def main():
    st.set_page_config(page_title="Support Ticket AI", layout="wide")
    health = call("GET", "/health")
    if health is None:
        st.stop()
    data = health["data"]
    llm = health["llm"]

    with st.sidebar:
        st.title("Support Ticket AI")
        page = st.radio("Page", ["Overview", "Ask a question", "Review anomalies"],
                        label_visibility="collapsed")
        st.divider()
        st.caption(f"Data snapshot: {data['as_of']}. Relative dates such as \"this week\" "
                   "use the snapshot, not today's date.")
        with st.expander("Connection details"):
            st.write("API: connected")
            st.write("LLM: configured" if llm["configured"] else "LLM: not configured")
            st.caption(f"{llm['provider']} / {llm['model']}")
            st.link_button("API documentation", f"{API}/docs")

    if page == "Overview":
        show_overview_page(health)
    elif page == "Ask a question":
        show_question_page(health)
    else:
        show_anomaly_page()


main()
