from fastapi import APIRouter

from app.api.analyze import router as analyze_router
from app.api.apps import events_router
from app.api.apps import router as apps_router
from app.api.credentials import router as credentials_router
from app.api.health import router as health_router
from app.api.metrics import router as metrics_router
from app.api.system import router as system_router

router = APIRouter()
router.include_router(health_router)
router.include_router(metrics_router)
router.include_router(analyze_router, prefix="/api", tags=["analysis"])
router.include_router(apps_router, prefix="/api")
router.include_router(events_router, prefix="/api")
router.include_router(credentials_router, prefix="/api")
router.include_router(system_router, prefix="/api")
