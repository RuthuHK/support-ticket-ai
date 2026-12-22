"""Endpoints for business analytics, with no additional LLM calls."""
from fastapi import APIRouter, Query, Request

from app.analytics import agent_workload, recommendations, recurring_issues, sla_monitor

router = APIRouter(prefix="/analytics", tags=["Business analytics"])


@router.get("/issues")
def issues(request: Request, min_reports: int = Query(2, ge=2, le=500)):
    """Repeated issue descriptions and open/urgent counts."""
    return recurring_issues(request.app.state.settings.db_path, min_reports)


@router.get("/agents")
def agents(request: Request):
    """Assigned tickets, workload and average metrics with observation counts."""
    return agent_workload(request.app.state.settings.db_path)


@router.get("/recommendations")
def actions(request: Request):
    """Deterministic suggested actions, based on tickets and original anomaly rules."""
    return recommendations(request.app.state.settings.db_path)


@router.get("/sla")
def targets(
    request: Request,
    critical: float = Query(12, gt=0, le=8760),
    high: float = Query(24, gt=0, le=8760),
    medium: float = Query(48, gt=0, le=8760),
):
    """Check illustrative resolution targets without altering the anomaly rules."""
    state = request.app.state
    return sla_monitor(state.settings.db_path, state.summary["as_of"], critical, high, medium)
