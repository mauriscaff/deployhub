import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from threading import Lock
from typing import Any


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    message: str,
    **fields: object,
) -> None:
    if fields:
        rendered = " ".join(f"{key}={_render_value(value)}" for key, value in fields.items())
        logger.log(level, "%s | %s", message, rendered)
        return
    logger.log(level, message)


def _render_value(value: object) -> str:
    text = str(value)
    if any(char.isspace() for char in text):
        return repr(text)
    return text


@dataclass
class DeploymentMetrics:
    total: int = 0
    success: int = 0
    failure: int = 0
    running: int = 0
    duration_seconds_sum: float = 0.0
    last_duration_seconds: float | None = None
    last_status: str | None = None
    last_error: str | None = None
    by_phase: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def average_duration_seconds(self) -> float:
        completed = self.success + self.failure
        if completed == 0:
            return 0.0
        return self.duration_seconds_sum / completed


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = Lock()
        self.deployments = DeploymentMetrics()
        self.recent_alerts: deque[dict[str, Any]] = deque(maxlen=50)

    def deploy_started(self) -> float:
        started_at = time.perf_counter()
        with self._lock:
            self.deployments.total += 1
            self.deployments.running += 1
            self.deployments.last_status = "running"
        return started_at

    def deploy_finished(
        self,
        started_at: float,
        *,
        success: bool,
        error: str | None = None,
    ) -> None:
        duration = time.perf_counter() - started_at
        with self._lock:
            self.deployments.running = max(0, self.deployments.running - 1)
            self.deployments.duration_seconds_sum += duration
            self.deployments.last_duration_seconds = duration
            self.deployments.last_status = "success" if success else "failed"
            self.deployments.last_error = error
            if success:
                self.deployments.success += 1
            else:
                self.deployments.failure += 1

    def phase(self, phase: str, status: str) -> None:
        with self._lock:
            self.deployments.by_phase[f"{phase}:{status}"] += 1

    def alert(self, source: str, message: str, **fields: object) -> None:
        payload = {
            "source": source,
            "message": message,
            "timestamp": time.time(),
            "fields": dict(fields),
        }
        with self._lock:
            self.recent_alerts.appendleft(payload)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            deployments = {
                "total": self.deployments.total,
                "success": self.deployments.success,
                "failure": self.deployments.failure,
                "running": self.deployments.running,
                "duration_seconds_sum": self.deployments.duration_seconds_sum,
                "last_duration_seconds": self.deployments.last_duration_seconds,
                "average_duration_seconds": self.deployments.average_duration_seconds,
                "last_status": self.deployments.last_status,
                "last_error": self.deployments.last_error,
                "by_phase": dict(self.deployments.by_phase),
            }
            alerts = list(self.recent_alerts)
        return {"deployments": deployments, "alerts": alerts}

    def prometheus_text(self) -> str:
        snapshot = self.snapshot()
        deployments = snapshot["deployments"]
        assert isinstance(deployments, dict)
        lines = [
            "# HELP deployhub_deploys_total Total deploy executions.",
            "# TYPE deployhub_deploys_total counter",
            f"deployhub_deploys_total {deployments['total']}",
            "# HELP deployhub_deploys_success_total Successful deploy executions.",
            "# TYPE deployhub_deploys_success_total counter",
            f"deployhub_deploys_success_total {deployments['success']}",
            "# HELP deployhub_deploys_failure_total Failed deploy executions.",
            "# TYPE deployhub_deploys_failure_total counter",
            f"deployhub_deploys_failure_total {deployments['failure']}",
            "# HELP deployhub_deploys_running Current deploys in progress.",
            "# TYPE deployhub_deploys_running gauge",
            f"deployhub_deploys_running {deployments['running']}",
            "# HELP deployhub_deploy_duration_seconds_sum Sum of deploy durations.",
            "# TYPE deployhub_deploy_duration_seconds_sum counter",
            f"deployhub_deploy_duration_seconds_sum {deployments['duration_seconds_sum']}",
            "# HELP deployhub_deploy_duration_seconds_avg Average deploy duration.",
            "# TYPE deployhub_deploy_duration_seconds_avg gauge",
            f"deployhub_deploy_duration_seconds_avg {deployments['average_duration_seconds']}",
        ]
        return "\n".join(lines) + "\n"


metrics = MetricsRegistry()
