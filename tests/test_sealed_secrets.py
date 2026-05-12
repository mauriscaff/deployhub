import pytest

from app.services.sealed_secrets import (
    KubesealSecretSealer,
    PlainSecretFoundError,
    SecretSealingError,
    seal_or_reject_kubernetes_secrets,
)


class FakeSealer:
    async def seal(self, manifest: bytes) -> bytes:
        assert b"kind: Secret" in manifest
        return b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"


class BrokenSealer:
    async def seal(self, manifest: bytes) -> bytes:
        return manifest


@pytest.mark.asyncio
async def test_seal_or_reject_blocks_plain_secret_without_sealer() -> None:
    files = {"k8s/secret.yaml": b"apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"}

    with pytest.raises(PlainSecretFoundError, match="plain Kubernetes Secret"):
        await seal_or_reject_kubernetes_secrets(files)


@pytest.mark.asyncio
async def test_seal_or_reject_replaces_plain_secret_when_sealer_exists() -> None:
    files = {"k8s/secret.yaml": b"apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"}

    sealed = await seal_or_reject_kubernetes_secrets(files, FakeSealer())

    assert sealed["k8s/secret.yaml"] == b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"


@pytest.mark.asyncio
async def test_seal_or_reject_rejects_sealer_output_that_is_still_plain_secret() -> None:
    files = {"k8s/secret.yaml": b"apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"}

    with pytest.raises(SecretSealingError, match="still contains kind: Secret"):
        await seal_or_reject_kubernetes_secrets(files, BrokenSealer())


@pytest.mark.asyncio
async def test_seal_or_reject_ignores_sealed_secret() -> None:
    files = {
        "k8s/sealed-secret.yaml": (
            b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\nmetadata:\n  name: app\n"
        )
    }

    sealed = await seal_or_reject_kubernetes_secrets(files)

    assert sealed == files


@pytest.mark.asyncio
async def test_kubeseal_secret_sealer_reports_missing_binary() -> None:
    sealer = KubesealSecretSealer(kubeseal_bin="kubeseal-that-does-not-exist")

    with pytest.raises(SecretSealingError, match="kubeseal binary was not found"):
        await sealer.seal(b"apiVersion: v1\nkind: Secret\n")
