from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app.services.observability import metrics

router = APIRouter(tags=["metrics"])


@router.get("/api/metrics")
async def metrics_snapshot() -> dict[str, object]:
    return metrics.snapshot()


@router.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
async def prometheus_metrics() -> str:
    return metrics.prometheus_text()
