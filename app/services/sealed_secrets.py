import subprocess
from typing import Protocol

import yaml


class SecretSealingError(RuntimeError):
    pass


class PlainSecretFoundError(SecretSealingError):
    pass


class SecretSealer(Protocol):
    async def seal(self, manifest: bytes) -> bytes:
        pass


async def seal_or_reject_kubernetes_secrets(
    files: dict[str, bytes],
    sealer: SecretSealer | None = None,
) -> dict[str, bytes]:
    sealed_files = dict(files)
    for path, content in files.items():
        if not path.endswith((".yaml", ".yml")) or not _contains_plain_secret(content):
            continue

        if sealer is None:
            raise PlainSecretFoundError(
                f"Refusing to commit plain Kubernetes Secret generated at '{path}'."
            )
        sealed_files[path] = await sealer.seal(content)

    return sealed_files


class KubesealSecretSealer:
    def __init__(self, cert_path: str | None = None, kubeseal_bin: str = "kubeseal") -> None:
        self.cert_path = cert_path
        self.kubeseal_bin = kubeseal_bin

    async def seal(self, manifest: bytes) -> bytes:
        command = [self.kubeseal_bin, "--format", "yaml"]
        if self.cert_path:
            command.extend(["--cert", self.cert_path])

        try:
            result = subprocess.run(
                command,
                input=manifest,
                capture_output=True,
                check=True,
            )
        except FileNotFoundError as exc:
            raise SecretSealingError("kubeseal binary was not found.") from exc
        except subprocess.CalledProcessError as exc:
            error = exc.stderr.decode("utf-8", errors="replace").strip()
            raise SecretSealingError(f"kubeseal failed: {error}") from exc

        return result.stdout


def _contains_plain_secret(content: bytes) -> bool:
    try:
        documents = list(yaml.safe_load_all(content.decode("utf-8")))
    except yaml.YAMLError:
        text = content.decode("utf-8", errors="ignore")
        return "kind: Secret" in text or "kind:Secret" in text

    for document in documents:
        if not isinstance(document, dict):
            continue
        if document.get("kind") == "Secret" and document.get("apiVersion") == "v1":
            return True
    return False
