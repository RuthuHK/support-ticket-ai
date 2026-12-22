"""Step 2: flag unusual tickets with explainable rules (no LLM involved)."""
import pandas as pd

STALE_AFTER_HRS = 24
FIELDS = ["ticket_id", "anomaly_type", "severity", "value_hrs", "threshold_hrs", "reason"]


def detect_anomalies(df: pd.DataFrame) -> pd.DataFrame:
    """Return one row per flag. A ticket can have more than one flag."""
    flags = [*_long_resolution(df), *_stale_high_priority(df), *_resolved_before_response(df)]
    return pd.DataFrame(flags, columns=FIELDS)


def _long_resolution(df: pd.DataFrame):
    """IQR rule, computed separately for each priority.

    A 60h resolution is ordinary for a Low ticket but extreme for a Critical one, so a
    single global threshold would miss some tickets and wrongly flag others.
    """
    resolved = df[df["resolution_time_hrs"].notna()]
    for priority, group in resolved.groupby("priority"):
        hours = group["resolution_time_hrs"]
        q1, q3 = hours.quantile([0.25, 0.75])
        limit = q3 + 1.5 * (q3 - q1)
        extreme = q3 + 3 * (q3 - q1)
        for row in group[hours > limit].itertuples():
            value = row.resolution_time_hrs
            yield (row.ticket_id, "long_resolution", "high" if value > extreme else "medium",
                   value, round(limit, 1),
                   f"Took {value:.1f}h; the normal upper limit for {priority} tickets is {limit:.1f}h")


def _stale_high_priority(df: pd.DataFrame):
    """High/Critical tickets still unresolved after 24 hours."""
    stale = df[df["priority"].isin(["High", "Critical"]) & (df["age_hrs"] > STALE_AFTER_HRS)]
    for row in stale.itertuples():
        yield (row.ticket_id, "stale_high_priority",
               "critical" if row.priority == "Critical" else "high",
               row.age_hrs, float(STALE_AFTER_HRS),
               f"{row.priority} ticket still {row.status.lower()} after {row.age_hrs / 24:.1f} days")


def _resolved_before_response(df: pd.DataFrame):
    """Both times are measured from creation, so this order points to bad data."""
    for row in df[df["resolution_time_hrs"] < df["response_time_hrs"]].itertuples():
        yield (row.ticket_id, "resolved_before_response", "low",
               row.resolution_time_hrs, row.response_time_hrs,
               f"Resolved at {row.resolution_time_hrs}h but first response at "
               f"{row.response_time_hrs}h; likely a logging error")
