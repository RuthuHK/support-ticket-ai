"""Step 1: read the ticket file, validate it, and load it into SQLite."""
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from app.anomalies import detect_anomalies

COLUMNS = ["ticket_id", "created_at", "category", "priority", "status", "response_time_hrs",
           "resolution_time_hrs", "agent_id", "customer_rating", "issue_summary"]
ALLOWED = {
    "category": {"Billing", "Technical", "General"},
    "priority": {"Low", "Medium", "High", "Critical"},
    "status": {"Open", "Resolved", "Escalated"},
}

# NOCASE makes  status = 'open'  match 'Open', so a casing slip by the LLM still works.
SCHEMA = """
DROP TABLE IF EXISTS anomalies;
DROP TABLE IF EXISTS tickets;
CREATE TABLE tickets (
    ticket_id           TEXT PRIMARY KEY COLLATE NOCASE,
    created_at          TEXT NOT NULL,
    category            TEXT NOT NULL COLLATE NOCASE,
    priority            TEXT NOT NULL COLLATE NOCASE,
    status              TEXT NOT NULL COLLATE NOCASE,
    response_time_hrs   REAL,
    resolution_time_hrs REAL,
    agent_id            TEXT NOT NULL COLLATE NOCASE,
    customer_rating     INTEGER,
    issue_summary       TEXT,
    age_hrs             REAL
);
CREATE TABLE anomalies (
    ticket_id     TEXT NOT NULL COLLATE NOCASE REFERENCES tickets(ticket_id),
    anomaly_type  TEXT NOT NULL COLLATE NOCASE,
    severity      TEXT NOT NULL COLLATE NOCASE,
    value_hrs     REAL,
    threshold_hrs REAL,
    reason        TEXT NOT NULL
);
"""


class IngestError(ValueError):
    """The input file cannot be used."""


def read_tickets(path: Path) -> pd.DataFrame:
    """Read .csv or .xlsx and return a clean, typed DataFrame, or raise IngestError."""
    if not path.exists():
        raise IngestError(f"Ticket file not found: {path}")
    df = pd.read_excel(path) if path.suffix.lower() == ".xlsx" else pd.read_csv(path)
    df.columns = [str(c).strip().lower() for c in df.columns]

    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise IngestError(f"Missing columns: {missing}")
    df = df[COLUMNS].copy()
    if df.empty:
        raise IngestError("The ticket file has no rows")

    df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")
    for col in ("response_time_hrs", "resolution_time_hrs", "customer_rating"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col, allowed in ALLOWED.items():
        df[col] = df[col].astype(str).str.strip().str.title()
        bad = set(df[col]) - allowed
        if bad:
            raise IngestError(f"Unexpected values in '{col}': {sorted(bad)}")
    if df["created_at"].isna().any():
        raise IngestError("Some created_at values are missing or not valid dates")
    if df["agent_id"].isna().any() or df["ticket_id"].isna().any():
        raise IngestError("Some ticket_id or agent_id values are missing")
    if df["ticket_id"].duplicated().any():
        raise IngestError("Duplicate ticket_id values found")
    return df


def build_database(source: Path, db_path: Path, as_of: str | None = None) -> dict:
    """Rebuild the database from the source file and return a short summary."""
    df = read_tickets(source)

    # The data is historical, so "now" is the newest ticket, not today's real date.
    now = pd.Timestamp(as_of) if as_of else df["created_at"].max()

    unresolved = df["status"] != "Resolved"
    df["age_hrs"] = ((now - df["created_at"]).dt.total_seconds() / 3600).round(1).where(unresolved)
    anomalies = detect_anomalies(df)

    first, last = df["created_at"].min(), df["created_at"].max()
    df["created_at"] = df["created_at"].dt.strftime("%Y-%m-%d %H:%M")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        df.to_sql("tickets", conn, if_exists="append", index=False)
        anomalies.to_sql("anomalies", conn, if_exists="append", index=False)

    return {"tickets": len(df), "anomalies": len(anomalies),
            "status_counts": {str(k): int(v) for k, v in df["status"].value_counts().items()},
            "category_counts": {str(k): int(v) for k, v in df["category"].value_counts().items()},
            "first_ticket": f"{first:%Y-%m-%d %H:%M}", "last_ticket": f"{last:%Y-%m-%d %H:%M}",
            "as_of": f"{now:%Y-%m-%d %H:%M}"}
