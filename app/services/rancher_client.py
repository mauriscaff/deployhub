from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.services.observability import get_logger, log_event

logger = get_logger(__name__)


class RancherError(RuntimeError):
    pass


@dataclass(frozen=True)
class RancherClient:
    base_url: str
    username: str
    password: str
    verify_ssl: bool = True

    def __post_init__(self) -> None:
        normalized = self.base_url.rstrip("/")
        for suffix in ("/dashboard/home", "/dashboard"):
            if normalized.endswith(suffix):
                normalized = normalized[: -len(suffix)]
        object.__setattr__(self, "base_url", normalized)

    async def health(self) -> dict:
        token = await self._login()
        return {"authenticated": bool(token)}

    async def runtime_snapshot(
        self,
        namespace: str,
        app_name: str,
        tail_lines: int = 160,
    ) -> dict:
        log_event(
            logger,
            20,
            "Rancher runtime snapshot started",
            namespace=namespace,
            app=app_name,
            tail_lines=tail_lines,
        )
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            pods = await self._pods(client, cluster_id, namespace, app_name)
            services = await self._services(client, cluster_id, namespace, app_name)
            events = await self._events(client, cluster_id, namespace, app_name)
            for pod in pods:
                pod["logs"] = await self._pod_logs(
                    client,
                    cluster_id,
                    namespace,
                    pod["name"],
                    pod.get("container"),
                    tail_lines,
                )
            for pod in pods:
                log_event(
                    logger,
                    20,
                    "Rancher pod status",
                    namespace=namespace,
                    pod=pod.get("name"),
                    phase=pod.get("phase"),
                    ready=pod.get("ready"),
                    restarts=pod.get("restart_count"),
                    image=pod.get("image"),
                )
            result = {
                "cluster": {"id": cluster_id, "name": cluster.get("name")},
                "namespace": namespace,
                "pods": pods,
                "services": services,
                "events": events,
            }
            log_event(
                logger,
                20,
                "Rancher runtime snapshot completed",
                namespace=namespace,
                app=app_name,
                pods=len(pods),
                services=len(services),
                events=len(events),
            )
            return result

    async def cluster_pods(self) -> dict:
        log_event(logger, 20, "Rancher cluster pod inventory started")
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=30,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            pods = []
            continue_token: str | None = None
            while True:
                params = {"continue": continue_token} if continue_token else None
                response = await client.get(
                    f"/k8s/clusters/{cluster_id}/api/v1/pods",
                    params=params,
                )
                if response.status_code >= 400:
                    raise RancherError(f"Rancher pod list failed: {response.status_code}")
                payload = response.json()
                pods.extend(
                    self._pod_inventory_item(item, cluster_id, cluster.get("name"))
                    for item in payload.get("items", [])
                )
                continue_token = payload.get("metadata", {}).get("continue")
                if not continue_token:
                    break
            pods.sort(
                key=lambda pod: (
                    pod["namespace"],
                    pod["app_name"] or pod["name"],
                    pod["name"],
                )
            )
            log_event(logger, 20, "Rancher cluster pod inventory completed", pods=len(pods))
            return {
                "cluster": {"id": cluster_id, "name": cluster.get("name")},
                "pods": pods,
            }

    async def delete_namespace(self, namespace: str) -> dict:
        log_event(logger, 20, "Rancher namespace delete started", namespace=namespace)
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            response = await client.delete(
                f"/k8s/clusters/{cluster['id']}/api/v1/namespaces/{namespace}"
            )
            if response.status_code == 404:
                return {"namespace": namespace, "status": "missing"}
            if response.status_code >= 400:
                log_event(
                    logger,
                    40,
                    "ALERT Rancher namespace delete failed",
                    namespace=namespace,
                    status=response.status_code,
                )
                raise RancherError(
                    f"Rancher namespace delete failed: {response.status_code} {response.text}"
                )
            return {"namespace": namespace, "status": "deleted"}

    async def delete_argocd_application(
        self,
        name: str,
        namespace: str = "argocd",
    ) -> dict:
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            namespaces = [namespace]
            discovered_namespace = await self._find_argocd_application_namespace(
                client,
                cluster_id,
                name,
            )
            if discovered_namespace and discovered_namespace not in namespaces:
                namespaces.insert(0, discovered_namespace)

            last_error: str | None = None
            for candidate_namespace in namespaces:
                response = await client.delete(
                    f"/k8s/clusters/{cluster_id}/apis/argoproj.io/v1alpha1/"
                    f"namespaces/{candidate_namespace}/applications/{name}"
                )
                if response.status_code == 404:
                    continue
                if response.status_code >= 400:
                    last_error = f"{response.status_code} {response.text}"
                    continue
                return {
                    "name": name,
                    "namespace": candidate_namespace,
                    "status": "deleted",
                }

            if last_error:
                raise RancherError(f"Rancher ArgoCD application delete failed: {last_error}")
            return {"name": name, "namespace": namespace, "status": "missing"}

    async def ensure_namespace(self, namespace: str) -> dict:
        log_event(logger, 20, "Rancher namespace ensure started", namespace=namespace)
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            url = f"/k8s/clusters/{cluster['id']}/api/v1/namespaces/{namespace}"
            response = await client.get(url)
            if response.status_code == 200:
                log_event(logger, 20, "Rancher namespace exists", namespace=namespace)
                return {"namespace": namespace, "status": "exists"}
            if response.status_code != 404:
                log_event(
                    logger,
                    40,
                    "ALERT Rancher namespace read failed",
                    namespace=namespace,
                    status=response.status_code,
                )
                raise RancherError(
                    f"Rancher namespace read failed: {response.status_code} {response.text}"
                )
            create = await client.post(
                f"/k8s/clusters/{cluster['id']}/api/v1/namespaces",
                json={
                    "apiVersion": "v1",
                    "kind": "Namespace",
                    "metadata": {"name": namespace},
                },
            )
            if create.status_code >= 400 and create.status_code != 409:
                log_event(
                    logger,
                    40,
                    "ALERT Rancher namespace create failed",
                    namespace=namespace,
                    status=create.status_code,
                )
                raise RancherError(
                    f"Rancher namespace create failed: {create.status_code} {create.text}"
                )
            log_event(logger, 20, "Rancher namespace ensured", namespace=namespace)
            return {"namespace": namespace, "status": "created"}

    async def secret_keys(self, namespace: str, name: str) -> set[str]:
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            response = await client.get(
                f"/k8s/clusters/{cluster['id']}/api/v1/namespaces/{namespace}/secrets/{name}"
            )
            if response.status_code == 404:
                return set()
            if response.status_code >= 400:
                raise RancherError(
                    f"Rancher secret read failed: {response.status_code} {response.text}"
                )
            data = response.json().get("data") or {}
            return {str(key) for key in data}

    async def find_secret_values(
        self,
        keys: set[str],
        *,
        preferred_secret_names: set[str] | None = None,
    ) -> dict[str, str]:
        keys = {str(key) for key in keys if str(key).strip()}
        if not keys:
            return {}

        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        preferred_secret_names = preferred_secret_names or set()
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            namespaces_response = await client.get(
                f"/k8s/clusters/{cluster_id}/api/v1/namespaces"
            )
            if namespaces_response.status_code >= 400:
                raise RancherError(
                    f"Rancher namespace list failed: {namespaces_response.status_code}"
                )

            candidates: list[tuple[int, dict]] = []
            for namespace in namespaces_response.json().get("items", []):
                namespace_name = namespace.get("metadata", {}).get("name")
                if not namespace_name:
                    continue
                secrets_response = await client.get(
                    f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace_name}/secrets"
                )
                if secrets_response.status_code >= 400:
                    continue
                for item in secrets_response.json().get("items", []):
                    metadata = item.get("metadata", {})
                    secret_name = str(metadata.get("name") or "")
                    data = item.get("data")
                    if not isinstance(data, dict) or not (keys & set(data)):
                        continue
                    labels = metadata.get("labels") or {}
                    score = 0
                    if secret_name in preferred_secret_names:
                        score += 100
                    if secret_name.endswith("-runtime-secret"):
                        score += 20
                    if labels.get("app.kubernetes.io/managed-by") == "deployhub":
                        score += 10
                    candidates.append((score, item))

            resolved: dict[str, str] = {}
            for _, item in sorted(candidates, key=lambda candidate: candidate[0], reverse=True):
                for key, encoded in (item.get("data") or {}).items():
                    if key not in keys or key in resolved:
                        continue
                    try:
                        value = base64.b64decode(str(encoded).encode("ascii")).decode("utf-8")
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if value and not self._is_placeholder_secret_value(value):
                        resolved[key] = value
                if keys <= set(resolved):
                    break
            return resolved

    async def upsert_secret_data(
        self,
        namespace: str,
        name: str,
        values: dict[str, str],
    ) -> dict:
        if not values:
            return {"namespace": namespace, "secret": name, "status": "unchanged"}

        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        encoded = {
            key: base64.b64encode(str(value).encode("utf-8")).decode("ascii")
            for key, value in values.items()
        }
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            url = f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/secrets/{name}"
            existing = await client.get(url)
            if existing.status_code == 404:
                response = await client.post(
                    f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/secrets",
                    json={
                        "apiVersion": "v1",
                        "kind": "Secret",
                        "metadata": {
                            "name": name,
                            "labels": {"app.kubernetes.io/managed-by": "deployhub"},
                        },
                        "type": "Opaque",
                        "data": encoded,
                    },
                )
                action = "created"
            elif existing.status_code < 400:
                response = await client.patch(
                    url,
                    headers={"Content-Type": "application/merge-patch+json"},
                    json={"data": encoded},
                )
                action = "updated"
            else:
                raise RancherError(
                    f"Rancher secret read failed: {existing.status_code} {existing.text}"
                )
            if response.status_code >= 400:
                raise RancherError(
                    f"Rancher secret {action} failed: {response.status_code} {response.text}"
                )
            return {"namespace": namespace, "secret": name, "status": action}

    async def upsert_dockerconfig_secret(
        self,
        namespace: str,
        name: str,
        registry: str,
        username: str,
        password: str,
    ) -> dict:
        auth = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        docker_config = {
            "auths": {
                registry: {
                    "username": username,
                    "password": password,
                    "auth": auth,
                }
            }
        }
        encoded = base64.b64encode(
            json.dumps(docker_config, separators=(",", ":")).encode("utf-8"),
        ).decode("ascii")
        return await self._upsert_secret_raw(
            namespace,
            name,
            secret_type="kubernetes.io/dockerconfigjson",
            data={".dockerconfigjson": encoded},
        )

    async def _upsert_secret_raw(
        self,
        namespace: str,
        name: str,
        *,
        secret_type: str,
        data: dict[str, str],
    ) -> dict:
        token = await self._login()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            cluster = await self._first_cluster(client)
            cluster_id = cluster["id"]
            url = f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/secrets/{name}"
            existing = await client.get(url)
            body = {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": name,
                    "labels": {"app.kubernetes.io/managed-by": "deployhub"},
                },
                "type": secret_type,
                "data": data,
            }
            if existing.status_code == 404:
                response = await client.post(
                    f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/secrets",
                    json=body,
                )
                action = "created"
            elif existing.status_code < 400:
                response = await client.patch(
                    url,
                    headers={"Content-Type": "application/merge-patch+json"},
                    json={"type": secret_type, "data": data},
                )
                action = "updated"
            else:
                raise RancherError(
                    f"Rancher secret read failed: {existing.status_code} {existing.text}"
                )
            if response.status_code >= 400:
                raise RancherError(
                    f"Rancher secret {action} failed: {response.status_code} {response.text}"
                )
            return {"namespace": namespace, "secret": name, "status": action}

    async def _login(self) -> str:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=20,
        ) as client:
            response = await client.post(
                "/v3-public/localProviders/local?action=login",
                json={"username": self.username, "password": self.password},
            )
        if response.status_code >= 400:
            raise RancherError(f"Rancher login failed: {response.status_code} {response.text}")
        token = response.json().get("token")
        if not token:
            raise RancherError("Rancher login did not return a token.")
        return str(token)

    @staticmethod
    def _is_placeholder_secret_value(value: str) -> bool:
        text = str(value).strip().lower()
        placeholder_tokens = (
            "placeholder",
            "changeme",
            "change_me",
            "replace-me",
            "replace_me",
            "example",
            "exemplo",
            "informe",
            "your_",
            "fake",
            "auto-generated",
            "deployhub-generated",
            "deployhub-auto-",
        )
        return not text or any(token in text for token in placeholder_tokens)

    @staticmethod
    async def _first_cluster(client: httpx.AsyncClient) -> dict:
        response = await client.get("/v3/clusters")
        if response.status_code >= 400:
            raise RancherError(f"Rancher cluster list failed: {response.status_code}")
        clusters = response.json().get("data", [])
        if not clusters:
            raise RancherError("Rancher did not return any cluster.")
        return clusters[0]

    @staticmethod
    async def _find_argocd_application_namespace(
        client: httpx.AsyncClient,
        cluster_id: str,
        name: str,
    ) -> str | None:
        response = await client.get(
            f"/k8s/clusters/{cluster_id}/apis/argoproj.io/v1alpha1/applications"
        )
        if response.status_code >= 400:
            return None
        for item in response.json().get("items", []):
            metadata = item.get("metadata") or {}
            if metadata.get("name") == name and metadata.get("namespace"):
                return str(metadata["namespace"])
        return None

    @staticmethod
    async def _pods(
        client: httpx.AsyncClient,
        cluster_id: str,
        namespace: str,
        app_name: str,
    ) -> list[dict]:
        response = await client.get(
            f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/pods"
        )
        if response.status_code >= 400:
            raise RancherError(f"Rancher pod list failed: {response.status_code}")
        pods = []
        for item in response.json().get("items", []):
            name = item.get("metadata", {}).get("name", "")
            labels = item.get("metadata", {}).get("labels", {})
            if app_name not in name and app_name not in labels.values():
                continue
            container_statuses = item.get("status", {}).get("containerStatuses", [])
            first_container = container_statuses[0] if container_statuses else {}
            ready_condition = next(
                (
                    condition
                    for condition in item.get("status", {}).get("conditions", [])
                    if condition.get("type") == "Ready"
                ),
                {},
            )
            state = first_container.get("state", {})
            waiting = state.get("waiting") or {}
            running = state.get("running") or {}
            terminated = state.get("terminated") or {}
            last_terminated = first_container.get("lastState", {}).get("terminated") or {}
            pods.append(
                {
                    "name": name,
                    "phase": item.get("status", {}).get("phase"),
                    "ready": ready_condition.get("status") == "True",
                    "ready_reason": ready_condition.get("reason"),
                    "container": first_container.get("name"),
                    "restart_count": first_container.get("restartCount", 0),
                    "image": first_container.get("image"),
                    "image_id": first_container.get("imageID"),
                    "state": (
                        "waiting"
                        if waiting
                        else "running"
                        if running
                        else "terminated"
                        if terminated
                        else "unknown"
                    ),
                    "state_reason": waiting.get("reason")
                    or terminated.get("reason")
                    or last_terminated.get("reason"),
                    "last_exit_code": last_terminated.get("exitCode"),
                    "started_at": running.get("startedAt") or terminated.get("startedAt"),
                    "finished_at": terminated.get("finishedAt")
                    or last_terminated.get("finishedAt"),
                }
            )
        return pods

    @staticmethod
    def _pod_inventory_item(item: dict, cluster_id: str, cluster_name: str | None) -> dict:
        metadata = item.get("metadata", {}) or {}
        status = item.get("status", {}) or {}
        spec = item.get("spec", {}) or {}
        labels = {
            str(key): str(value)
            for key, value in (metadata.get("labels") or {}).items()
            if value is not None
        }
        container_statuses = status.get("containerStatuses", []) or []
        restart_count = sum(
            int(container.get("restartCount") or 0) for container in container_statuses
        )
        images = [
            str(container.get("image"))
            for container in container_statuses
            if container.get("image")
        ]
        ready_condition = next(
            (
                condition
                for condition in status.get("conditions", [])
                if condition.get("type") == "Ready"
            ),
            {},
        )
        workload = RancherClient._pod_workload(metadata)
        app_name = (
            labels.get("app.kubernetes.io/name")
            or labels.get("app")
            or labels.get("k8s-app")
            or labels.get("app.kubernetes.io/instance")
            or workload
            or metadata.get("name")
        )
        namespace = str(metadata.get("namespace") or "default")
        name = str(metadata.get("name") or "")
        return {
            "id": f"{cluster_id}:{namespace}:{name}",
            "cluster_id": str(cluster_id),
            "cluster_name": cluster_name,
            "namespace": namespace,
            "name": name,
            "workload": workload,
            "app_name": str(app_name) if app_name else None,
            "phase": status.get("phase"),
            "ready": ready_condition.get("status") == "True",
            "restart_count": restart_count,
            "image": images[0] if images else None,
            "node_name": spec.get("nodeName"),
            "created_at": metadata.get("creationTimestamp"),
            "labels": labels,
        }

    @staticmethod
    def _pod_workload(metadata: dict) -> str | None:
        owner_references = metadata.get("ownerReferences") or []
        if not owner_references:
            return None
        owner = owner_references[0]
        name = str(owner.get("name") or "")
        kind = str(owner.get("kind") or "")
        if kind == "ReplicaSet" and "-" in name:
            parts = name.rsplit("-", 1)
            if len(parts[-1]) >= 5:
                return parts[0]
        return name or None

    @staticmethod
    async def _events(
        client: httpx.AsyncClient,
        cluster_id: str,
        namespace: str,
        app_name: str,
    ) -> list[dict]:
        response = await client.get(
            f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/events"
        )
        if response.status_code >= 400:
            return []
        events = []
        for item in response.json().get("items", []):
            involved = item.get("involvedObject", {})
            involved_name = involved.get("name", "")
            if app_name not in involved_name:
                continue
            events.append(
                {
                    "type": item.get("type"),
                    "reason": item.get("reason"),
                    "message": item.get("message"),
                    "object": involved_name,
                    "last_timestamp": item.get("lastTimestamp")
                    or item.get("eventTime")
                    or item.get("metadata", {}).get("creationTimestamp"),
                }
            )
        return events[-30:]

    @staticmethod
    async def _services(
        client: httpx.AsyncClient,
        cluster_id: str,
        namespace: str,
        app_name: str,
    ) -> list[dict]:
        response = await client.get(
            f"/k8s/clusters/{cluster_id}/api/v1/namespaces/{namespace}/services"
        )
        if response.status_code >= 400:
            return []
        services = []
        for item in response.json().get("items", []):
            metadata = item.get("metadata", {}) or {}
            spec = item.get("spec", {}) or {}
            name = str(metadata.get("name") or "")
            labels = metadata.get("labels") or {}
            selector = spec.get("selector") or {}
            if (
                app_name not in name
                and app_name not in labels.values()
                and app_name not in selector.values()
            ):
                continue
            services.append(
                {
                    "name": name,
                    "type": spec.get("type"),
                    "cluster_ip": spec.get("clusterIP"),
                    "ports": spec.get("ports") or [],
                    "selector": selector,
                }
            )
        return services

    @staticmethod
    async def _pod_logs(
        client: httpx.AsyncClient,
        cluster_id: str,
        namespace: str,
        pod_name: str,
        container: str | None,
        tail_lines: int,
    ) -> str:
        params: dict[str, str | int] = {"tailLines": tail_lines}
        if container:
            params["container"] = container
        url = urljoin(
            f"/k8s/clusters/{cluster_id}/",
            f"api/v1/namespaces/{namespace}/pods/{pod_name}/log",
        )
        response = await client.get(url, params=params)
        if response.status_code >= 400:
            return f"Rancher log read failed: {response.status_code} {response.text}"
        return response.text
