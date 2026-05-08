CRITICAL_POD_REASONS = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "CreateContainerConfigError",
    "CreateContainerError",
    "RunContainerError",
    "OOMKilled",
}

CRITICAL_EVENT_REASONS = {
    "BackOff",
    "Failed",
    "FailedMount",
    "FailedScheduling",
    "FailedCreate",
    "Unhealthy",
}

CRITICAL_LOG_PATTERNS = (
    (
        "application credential failure",
        (
            "erro api login",
            "the user name or password is incorrect",
            "invalid username or password",
            "invalid credentials",
            "authentication failed",
            "unauthorized",
        ),
    ),
    (
        "application upstream connectivity failure",
        (
            "connection refused",
            "connection timed out",
            "network is unreachable",
            "no route to host",
            "temporary failure in name resolution",
        ),
    ),
)


def evaluate_runtime_circuit(
    snapshot: dict,
    *,
    max_restart_count: int = 3,
    min_ready_pods: int = 1,
) -> dict:
    breaches: list[str] = []
    pods = snapshot.get("pods") or []
    events = snapshot.get("events") or []

    ready_pods = 0
    active_pod_names = {
        str(pod.get("name") or "")
        for pod in pods
        if pod.get("phase") == "Running" or pod.get("ready")
    }
    for pod in pods:
        name = pod.get("name") or "pod"
        if pod.get("ready"):
            ready_pods += 1
        reason = pod.get("state_reason")
        if reason in CRITICAL_POD_REASONS:
            breaches.append(f"{name}: {reason}")
        restart_count = int(pod.get("restart_count") or 0)
        if restart_count > max_restart_count:
            breaches.append(f"{name}: restart_count={restart_count}")
        if pod.get("last_exit_code") not in (None, 0):
            breaches.append(f"{name}: last_exit_code={pod.get('last_exit_code')}")
        breaches.extend(_log_breaches(name, str(pod.get("logs") or "")))

    for event in events:
        event_object = str(event.get("object") or "")
        if event_object and active_pod_names and event_object not in active_pod_names:
            continue
        reason = event.get("reason")
        if reason in CRITICAL_EVENT_REASONS:
            message = str(event.get("message") or "").strip()
            breaches.append(f"event {reason}: {message[:180]}")

    if pods and ready_pods < min_ready_pods:
        breaches.append(f"ready_pods={ready_pods} below minimum {min_ready_pods}")

    return {
        "ok": not breaches,
        "breaches": breaches,
        "ready_pods": ready_pods,
        "pod_count": len(pods),
    }


def _log_breaches(pod_name: str, logs: str) -> list[str]:
    if not logs:
        return []
    lower_logs = logs.lower()
    breaches: list[str] = []
    for label, patterns in CRITICAL_LOG_PATTERNS:
        matched = next((pattern for pattern in patterns if pattern in lower_logs), None)
        if matched:
            line = _first_matching_line(logs, matched)
            suffix = f": {line[:180]}" if line else ""
            breaches.append(f"{pod_name}: {label}{suffix}")
    return breaches


def _first_matching_line(logs: str, pattern: str) -> str:
    pattern = pattern.lower()
    for line in logs.splitlines():
        if pattern in line.lower():
            return line.strip()
    return ""


def build_observability_report(snapshot: dict) -> dict:
    circuit = evaluate_runtime_circuit(snapshot)
    recommendations = _recommendations(circuit["breaches"])
    logs_excerpt: list[str] = []
    for pod in snapshot.get("pods") or []:
        logs = str(pod.get("logs") or "").strip()
        if logs:
            logs_excerpt.extend(logs.splitlines()[-20:])

    return {
        "status": "healthy" if circuit["ok"] else "degraded",
        "cluster": snapshot.get("cluster"),
        "namespace": snapshot.get("namespace"),
        "circuit_breaker": circuit,
        "pods": snapshot.get("pods") or [],
        "events": snapshot.get("events") or [],
        "logs_excerpt": logs_excerpt[-40:],
        "recommendations": recommendations,
    }


def _recommendations(breaches: list[str]) -> list[str]:
    recommendations: list[str] = []
    text = "\n".join(breaches)
    if "ImagePullBackOff" in text or "ErrImagePull" in text:
        recommendations.append("Validate Harbor tag and imagePullSecret for the namespace.")
    if "CrashLoopBackOff" in text or "last_exit_code" in text:
        recommendations.append("Check application logs and required runtime environment variables.")
    if "OOMKilled" in text:
        recommendations.append("Increase memory limits or reduce application memory pressure.")
    if "Unhealthy" in text or "ready_pods=0" in text:
        recommendations.append("Review readiness/liveness probe paths and startup time.")
    if "FailedMount" in text:
        recommendations.append("Check referenced ConfigMaps, Secrets, and volumes.")
    if "application credential failure" in text:
        recommendations.append("Check runtime credentials, Secrets, and storage/API login values.")
    if "application upstream connectivity failure" in text:
        recommendations.append(
            "Validate pod egress, firewall rules, DNS, and upstream service ports."
        )
    return recommendations or ["No automated recommendation for the current runtime state."]
