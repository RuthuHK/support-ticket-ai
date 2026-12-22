"""Step 6: the REST API. Interactive docs are at /docs."""
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.analytics_api import router as analytics_router
from app.config import load_settings
from app.database import QueryError, run_select
from app.ingest import build_database
from app.llm import LLMClient, LLMError
from app.query_engine import QueryEngine


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load the data once at startup. A bad file stops the app with a clear error."""
    settings = load_settings()
    app.state.settings = settings
    app.state.summary = build_database(settings.tickets_file, settings.db_path, settings.as_of)
    app.state.llm = LLMClient(settings)
    app.state.engine = QueryEngine(app.state.llm, settings.db_path, app.state.summary["as_of"])
    yield


app = FastAPI(title="Support Ticket AI", version="1.0.0", lifespan=lifespan)
app.include_router(analytics_router)


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=3, max_length=500, examples=["How many tickets are open?"])


@app.exception_handler(LLMError)
def llm_error(_: Request, exc: LLMError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(QueryError)
def query_error(_: Request, exc: QueryError):
    return JSONResponse(status_code=422, content={
        "detail": f"Could not turn that question into a valid query. Try rephrasing. ({exc})"})


@app.get("/health")
def health(request: Request):
    """Is the service up, is the data loaded, and is an LLM configured?"""
    state = request.app.state
    return {"status": "ok", "data": state.summary,
            "llm": {"provider": state.settings.provider, "model": state.settings.model,
                    "configured": state.llm.configured}}


@app.post("/query")
def query(body: Question, request: Request):
    """Answer a natural language question. The SQL is returned so answers can be checked."""
    return request.app.state.engine.ask(body.question)


@app.get("/anomalies")
def anomalies(
    request: Request,
    type: Literal["long_resolution", "stale_high_priority", "resolved_before_response"] | None = None,
    severity: Literal["low", "medium", "high", "critical"] | None = None,
):
    """List flagged tickets, worst first. Works without an LLM."""
    result = run_select(request.app.state.settings.db_path, """
        SELECT a.ticket_id, a.anomaly_type, a.severity, a.reason, a.value_hrs, a.threshold_hrs,
               t.priority, t.status, t.category, t.agent_id, t.created_at, t.issue_summary
        FROM anomalies a JOIN tickets t ON t.ticket_id = a.ticket_id
        WHERE (?1 IS NULL OR a.anomaly_type = ?1) AND (?2 IS NULL OR a.severity = ?2)
        ORDER BY CASE a.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1
                                 WHEN 'medium' THEN 2 ELSE 3 END,
                 a.value_hrs / a.threshold_hrs DESC""", (type, severity), max_rows=5000)
    counts: dict[str, int] = {}
    for row in result["rows"]:
        counts[row["anomaly_type"]] = counts.get(row["anomaly_type"], 0) + 1
    return {"total": len(result["rows"]), "by_type": counts, "anomalies": result["rows"]}
