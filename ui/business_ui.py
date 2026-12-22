"""Operational analysis widgets. All figures are fetched from the API."""

import altair as alt
import pandas as pd
import streamlit as st

MAIN_COLOR, MUTED_COLOR = "#285d65", "#a9c5c4"


def stacked_bars(frame, name: str, main: str, other: str):
    """Horizontal bars in the frame's order, split into a highlighted and a muted part."""
    long = frame.melt(id_vars=name, value_vars=[main, other], var_name="group", value_name="tickets")
    long["order"] = (long["group"] == other).astype(int)
    st.altair_chart(alt.Chart(long).mark_bar(size=16, stroke="white", strokeWidth=1).encode(
        x=alt.X("tickets:Q", title="Tickets", axis=alt.Axis(tickMinStep=1, tickCount=6, gridColor="#e6ecec")),
        y=alt.Y(f"{name}:N", sort=list(frame[name]), title=None,
                axis=alt.Axis(labelLimit=280, labelOverlap=False, ticks=False, domain=False)),
        color=alt.Color("group:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=[main, other], range=[MAIN_COLOR, MUTED_COLOR])),
        order="order:Q",
        tooltip=[alt.Tooltip(f"{name}:N", title="Name"), alt.Tooltip("group:N", title="Group"),
                 alt.Tooltip("tickets:Q", title="Tickets")],
    ).properties(width="container", height=26 * len(frame) + 110))


def show_recommendations(call):
    data = call("GET", "/analytics/recommendations")
    if data is None:
        return
    st.subheader("Recommended actions")
    if not data["actions"]:
        st.success("No tickets match the current recommendation rules.")
        return
    for col, action in zip(st.columns(len(data["actions"])), data["actions"]):
        with col.container(border=True):
            st.write(f"**{action['title']}**")
            st.metric("Tickets to review", action["ticket_count"])
            st.caption(action["suggestion"])
    st.caption("Suggestions are rule-based; the manager decides whether to act.")


def show_issue_analysis(call):
    st.title("Issue analysis")
    view = st.radio("Analysis view", ["Recurring issues", "Agent workload", "Resolution targets"],
                    horizontal=True, label_visibility="collapsed")
    if view == "Recurring issues":
        recurring_issues(call)
    elif view == "Agent workload":
        agent_workload(call)
    else:
        resolution_targets(call)


def recurring_issues(call):
    st.caption("Repeated descriptions can point to a shared issue worth investigating. "
               "Matching text does not establish a common root cause.")
    minimum = st.number_input("Minimum reports", min_value=2, max_value=500, value=2, step=1)
    data = call("GET", "/analytics/issues", params={"min_reports": minimum})
    if data is None:
        return
    frame = pd.DataFrame(data["issues"])
    if frame.empty:
        st.info("No recurring issue descriptions meet this threshold.")
        return
    search = st.text_input("Search issue descriptions", placeholder="e.g. subscription")
    if search.strip():
        frame = frame[frame["issue"].str.contains(search.strip(), case=False, regex=False)]
    if frame.empty:
        st.info("No descriptions match your search.")
        return
    a, b = st.columns(2)
    a.metric("Matching issue groups", len(frame))
    b.metric("Unresolved tickets in these groups", int(frame["unresolved"].sum()))
    chart = frame.head(8).assign(Unresolved=lambda d: d["unresolved"],
                                 Resolved=lambda d: d["reports"] - d["unresolved"])
    stacked_bars(chart, "issue", "Unresolved", "Resolved")
    labels = {"issue": "Issue description", "reports": "Reports", "unresolved": "Unresolved",
              "escalated": "Escalated", "critical_unresolved": "Critical unresolved",
              "highest_reported_priority": "Highest reported priority", "agents_involved": "Agents"}
    st.dataframe(frame.rename(columns=labels), hide_index=True)
    st.download_button("Download recurring issues (CSV)", frame.to_csv(index=False),
                       "recurring_issues.csv", "text/csv")
    if data.get("truncated"):
        st.warning("Results are capped. Counts represent the returned groups.")
    st.caption("Groups match identical descriptions after trimming surrounding spaces and ignoring case.")


def agent_workload(call):
    st.caption("Use outstanding workload and review counts to support workload discussions. "
               "Ticket complexity differs, so these figures are not a performance ranking.")
    data = call("GET", "/analytics/agents")
    if data is None:
        return
    frame = pd.DataFrame(data["agents"])
    if frame.empty:
        st.info("No agent records were found.")
        return
    chart = frame.assign(**{"Critical unresolved": frame["critical_unresolved"],
                            "Other unresolved": frame["unresolved"] - frame["critical_unresolved"]})
    stacked_bars(chart, "agent_id", "Critical unresolved", "Other unresolved")
    labels = {"agent_id": "Agent", "assigned": "Assigned", "unresolved": "Unresolved",
              "critical_unresolved": "Critical unresolved", "avg_resolution_hrs": "Avg. resolution (hrs)",
              "resolution_count": "Resolution observations", "avg_rating": "Avg. rating",
              "rating_count": "Rating observations"}
    st.dataframe(frame.rename(columns=labels), hide_index=True)
    st.caption("Resolution averages use resolved tickets with non-negative durations; rating averages "
               "exclude missing ratings. Observation counts show the size of each sample.")
    st.download_button("Download agent workload (CSV)", frame.to_csv(index=False),
                       "agent_workload.csv", "text/csv")
    if data.get("truncated"):
        st.warning("Only the returned agents are shown.")


def resolution_targets(call):
    st.caption("Compare tickets against adjustable resolution-time targets. These are hypothetical "
               "targets, not contractual SLAs or changes to the built-in anomaly rules.")
    with st.form("resolution_targets"):
        critical, high, medium = st.columns(3)
        critical_hours = critical.number_input("Critical (hours)", 1, 8760, 12)
        high_hours = high.number_input("High (hours)", 1, 8760, 24)
        medium_hours = medium.number_input("Medium (hours)", 1, 8760, 48)
        st.form_submit_button("Apply targets", type="primary")
    data = call("GET", "/analytics/sla", params={
        "critical": critical_hours, "high": high_hours, "medium": medium_hours
    })
    if data is None:
        return
    totals = data["totals"]
    cols = st.columns(4)
    cols[0].metric("Currently overdue", totals["Overdue"])
    cols[1].metric("Resolved late", totals["Resolved late"])
    cols[2].metric("Resolved within target", totals["Met"])
    cols[3].metric("Pending within target", totals["Pending within target"])
    st.caption(f"Snapshot: {data['as_of']} · {data['monitored']} monitored tickets · "
               f"{data['excluded']} excluded (Low priority) · {totals['Unknown']} unknown or invalid")
    breakdown = pd.DataFrame.from_dict(data["by_priority"], orient="index").rename_axis("Priority")
    st.dataframe(breakdown)
    frame = pd.DataFrame(data["tickets"])
    if frame.empty:
        st.info("No tickets in the monitored priorities.")
        return
    choice = st.selectbox("Target status", ["All", "Overdue", "Resolved late", "Met",
                                           "Pending within target", "Unknown"])
    if choice != "All":
        frame = frame[frame["target_status"] == choice]
    st.caption(f"Showing {len(frame)} tickets.")
    columns = ["ticket_id", "priority", "status", "target_status", "elapsed_hrs",
               "target_hrs", "agent_id", "category", "issue_summary"]
    labels = {"ticket_id": "Ticket", "priority": "Priority", "status": "Status",
              "target_status": "Target result", "elapsed_hrs": "Elapsed (hrs)",
              "target_hrs": "Target (hrs)", "agent_id": "Agent", "category": "Category",
              "issue_summary": "Issue"}
    st.dataframe(frame[columns].rename(columns=labels), hide_index=True)
    if not frame.empty:
        st.download_button("Download target results (CSV)", frame.to_csv(index=False),
                           "resolution_targets.csv", "text/csv")
    if data.get("truncated"):
        st.warning("Results are capped. Counts represent the returned tickets.")
    with st.expander("How targets are evaluated"):
        st.markdown(
            "- Resolved tickets are compared using their recorded resolution duration.\n"
            "- Open and Escalated tickets are compared using their age at the dataset snapshot.\n"
            "- A ticket exceeds its target only when elapsed time is greater than the target.\n"
            "- Missing, negative or inconsistent resolution data is marked Unknown.\n"
            "- Low-priority tickets are excluded; the original anomaly logic is untouched."
        )


SUGGESTED_QUESTIONS = [
    ("Open tickets", "How many tickets are currently open?"),
    ("Top agent this month", "Which agent resolved the most tickets this month?"),
    ("Slow Critical tickets", "Show me all Critical tickets not resolved within 12 hours."),
]


def question_box(configured: bool):
    """Place suggestions inside the question card; clicking only fills the input."""
    def fill(question):
        st.session_state.question = question

    with st.container(border=True):
        st.caption("Suggested questions")
        for col, (label, question) in zip(st.columns(3), SUGGESTED_QUESTIONS):
            col.button(label, key=f"suggest_{label}", on_click=fill, args=(question,),
                       help=question)
        # A form cannot contain ordinary buttons. The card contains both the
        # suggestions and the borderless form, so it is one visual question box.
        with st.form("ask", border=False):
            question = st.text_area("Your question", key="question", height=100,
                                    placeholder="e.g. How many Critical tickets are unresolved?",
                                    max_chars=500)
            submitted = st.form_submit_button("Run query", type="primary", disabled=not configured)
    return question, submitted
