"""Step 3: run SQL safely. SQL written by an LLM is treated as untrusted input."""
import sqlite3
import time
from contextlib import closing
from pathlib import Path

MAX_ROWS = 200
TIMEOUT_SECONDS = 3


class QueryError(ValueError):
    """The SQL was rejected or failed."""


def _authorizer(action, arg1, arg2, _db, _trigger):
    """SQLite calls this for every operation a statement needs. Allow reading only."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    # The database holds only our two tables; block SQLite's internal ones (sqlite_master...).
    if action == sqlite3.SQLITE_READ and not arg1.lower().startswith("sqlite_"):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and arg2 != "load_extension":
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def run_select(db_path: Path, sql: str, params: tuple = (), max_rows: int = MAX_ROWS) -> dict:
    """Run one read-only statement. Returns columns, rows (as dicts) and a truncated flag."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            conn.set_authorizer(_authorizer)
            conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
            cursor = conn.execute(sql, params)  # execute() refuses multiple statements
            if cursor.description is None:
                raise QueryError("Only SELECT statements are allowed")
            columns = [c[0] for c in cursor.description]
            rows = cursor.fetchmany(max_rows + 1)
    except (sqlite3.Error, sqlite3.Warning) as exc:
        raise QueryError(str(exc)) from exc
    return {"columns": columns,
            "rows": [dict(zip(columns, r)) for r in rows[:max_rows]],
            "truncated": len(rows) > max_rows}
