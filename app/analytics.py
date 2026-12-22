"""Read-only business analytics, independent of the LLM and anomaly rules."""
from pathlib import Path

from app.database import run_select

MAX_ANALYTICS_ROWS = 5000


def recurring_issues(db: Path, min_reports: int = 2) -> dict:
    """Group identical descriptions ignoring case and surrounding whitespace."""
    result = run_select(db, """
        SELECT MIN(TRIM(issue_summary)) AS issue,
               COUNT(*) AS reports,
               SUM(CASE WHEN status <> 'Resolved' THEN 1 ELSE 0 END) AS unresolved,
               SUM(CASE WHEN status = 'Escalated' THEN 1 ELSE 0 END) AS escalated,
               SUM(CASE WHEN status <> 'Resolved' AND priority = 'Critical'
                        THEN 1 ELSE 0 END) AS critical_unresolved,
               CASE MAX(CASE priority WHEN 'Critical' THEN 4 WHEN 'High' THEN 3
                         WHEN 'Medium' THEN 2 WHEN 'Low' THEN 1 ELSE 0 END)
                   WHEN 4 THEN 'Critical' WHEN 3 THEN 'High'
                   WHEN 2 THEN 'Medium' WHEN 1 THEN 'Low' ELSE 'Unknown'
               END AS highest_reported_priority,
               COUNT(DISTINCT agent_id) AS agents_involved
        FROM tickets
        WHERE issue_summary IS NOT NULL AND LENGTH(TRIM(issue_summary)) > 0
        GROUP BY LOWER(TRIM(issue_summary))
        HAVING COUNT(*) >= ?
        ORDER BY reports DESC, critical_unresolved DESC, unresolved DESC, issue ASC
    """, (min_reports,), max_rows=MAX_ANALYTICS_ROWS)
    return {"issues": result["rows"], "min_reports": min_reports, "truncated": result["truncated"]}


def agent_workload(db: Path) -> dict:
    """Count assigned tickets and actual observations contributing to averages."""
    result = run_select(db, """
        SELECT agent_id, COUNT(*) AS assigned,
               SUM(CASE WHEN status <> 'Resolved' THEN 1 ELSE 0 END) AS unresolved,
               SUM(CASE WHEN status <> 'Resolved' AND priority = 'Critical'
                        THEN 1 ELSE 0 END) AS critical_unresolved,
               ROUND(AVG(CASE WHEN status = 'Resolved' AND resolution_time_hrs >= 0
                    THEN resolution_time_hrs END), 2) AS avg_resolution_hrs,
               COUNT(CASE WHEN status = 'Resolved' AND resolution_time_hrs >= 0
                    THEN resolution_time_hrs END) AS resolution_count,
               ROUND(AVG(customer_rating), 2) AS avg_rating,
               COUNT(customer_rating) AS rating_count
        FROM tickets GROUP BY agent_id
        ORDER BY unresolved DESC, critical_unresolved DESC, agent_id ASC
    """, max_rows=MAX_ANALYTICS_ROWS)
    return {"agents": result["rows"], "truncated": result["truncated"]}


def recommendations(db: Path) -> dict:
    """Deterministic suggestions based on existing tickets and anomaly flags."""
    counts = run_select(db, """
        SELECT COUNT(*) AS critical FROM tickets
        WHERE priority = 'Critical' AND status <> 'Resolved'
    """)["rows"][0]
    flags = run_select(db, """
        SELECT anomaly_type, COUNT(DISTINCT ticket_id) AS tickets
        FROM anomalies GROUP BY anomaly_type
    """)["rows"]
    by_type = {row["anomaly_type"]: row["tickets"] for row in flags}
    candidates = [
        ("critical_unresolved", "Review unresolved Critical tickets", counts["critical"],
         "Review these tickets for immediate escalation."),
        ("long_resolution", "Investigate delayed resolutions", by_type.get("long_resolution", 0),
         "Check for process bottlenecks or technical dependencies."),
        ("resolved_before_response", "Review ticket logging", by_type.get("resolved_before_response", 0),
         "Verify the response and resolution timestamps before using these records for performance decisions."),
    ]
    return {"actions": [{"id": key, "title": title, "ticket_count": count, "suggestion": suggestion}
                        for key, title, count, suggestion in candidates if count > 0]}


def sla_monitor(db: Path, as_of: str, critical: float, high: float, medium: float) -> dict:
    """Compare three priority groups against configurable resolution targets.

    Resolved tickets use their recorded resolution time. Pending tickets use elapsed
    time at the snapshot. Missing, negative or chronologically inconsistent readings
    are marked unknown, not silently treated as met. Low priority is unmonitored.
    """
    targets = {"Critical": critical, "High": high, "Medium": medium}
    # The datetime difference uses integer seconds, avoiding age_hrs rounding
    # near the configured deadline.
    result = run_select(db, """
        WITH measured AS (
            SELECT ticket_id, priority, status, agent_id, category, created_at, issue_summary,
                   CASE priority WHEN 'Critical' THEN ?1 WHEN 'High' THEN ?2
                                 WHEN 'Medium' THEN ?3 END AS target_hrs,
                   CASE WHEN status = 'Resolved' THEN
                        CASE WHEN resolution_time_hrs >= 0 AND
                                  (response_time_hrs IS NULL OR resolution_time_hrs >= response_time_hrs)
                             THEN resolution_time_hrs END
                        ELSE (STRFTIME('%s', ?4) - STRFTIME('%s', created_at))/3600.0
                   END AS elapsed_hrs
            FROM tickets WHERE priority IN ('Critical', 'High', 'Medium')
        )
        SELECT *, CASE
            WHEN elapsed_hrs IS NULL OR elapsed_hrs < 0 THEN 'Unknown'
            WHEN elapsed_hrs > target_hrs AND status = 'Resolved' THEN 'Resolved late'
            WHEN elapsed_hrs > target_hrs THEN 'Overdue'
            WHEN status = 'Resolved' THEN 'Met'
            ELSE 'Pending within target'
        END AS target_status
        FROM measured
        ORDER BY CASE priority WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 ELSE 2 END,
                 elapsed_hrs DESC, ticket_id ASC
    """, (critical, high, medium, as_of), max_rows=MAX_ANALYTICS_ROWS)
    rows = result["rows"]
    states = ("Overdue", "Resolved late", "Met", "Pending within target", "Unknown")
    summary = {priority: {state: 0 for state in states} for priority in targets}
    for row in rows:
        summary[row["priority"]][row["target_status"]] += 1
        if row["elapsed_hrs"] is not None:
            row["elapsed_hrs"] = round(row["elapsed_hrs"], 2)
    totals = {state: sum(group[state] for group in summary.values()) for state in states}
    excluded = run_select(db, "SELECT COUNT(*) AS n FROM tickets WHERE priority NOT IN ('Critical','High','Medium')")["rows"][0]["n"]
    return {"as_of": as_of, "targets": targets, "totals": totals, "by_priority": summary,
            "monitored": len(rows), "excluded": excluded, "tickets": rows, "truncated": result["truncated"]}
