import subprocess
from pathlib import Path

from app.services.manifest_validator import ManifestValidator


class RecordingRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(
        self,
        command: list[str] | tuple[str, ...],
        cwd: Path,
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(list(command))
        if list(command[:2]) == ["helm", "template"]:
            return subprocess.CompletedProcess(
                list(command),
                0,
                stdout="apiVersion: v1\nkind: Service\nmetadata:\n  name: app\n",
                stderr="",
            )
        return subprocess.CompletedProcess(
            list(command),
            0,
            stdout="deployment.apps/app configured (dry run)",
            stderr="",
        )


def test_manifest_validator_runs_kubectl_dry_run_for_manifests() -> None:
    runner = RecordingRunner()
    validator = ManifestValidator(runner=runner)

    result = validator.validate_files(
        {
            "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: app
spec: {}
"""
        }
    )

    assert result.ok is True
    assert runner.commands == [
        [
            "kubectl",
            "apply",
            "--dry-run=client",
            "--validate=true",
            "-f",
            runner.commands[0][-1],
        ]
    ]
    assert "deployment.apps/app configured" in "\n".join(result.logs)


def test_manifest_validator_reports_yaml_syntax_error() -> None:
    validator = ManifestValidator(runner=RecordingRunner())

    result = validator.validate_files({"k8s/deployment.yaml": b"apiVersion: v1\nkind: ["})

    assert result.ok is False
    assert "YAML syntax error in k8s/deployment.yaml" in "\n".join(result.logs)


def test_manifest_validator_reports_kubectl_failure_logs() -> None:
    def failing_runner(
        command: list[str] | tuple[str, ...],
        cwd: Path,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            list(command),
            1,
            stdout="",
            stderr="error: unable to recognize no matches for kind Deployment in version apps/v9",
        )

    validator = ManifestValidator(runner=failing_runner)

    result = validator.validate_files(
        {
            "deployment.yaml": b"""apiVersion: apps/v9
kind: Deployment
metadata:
  name: app
"""
        }
    )

    assert result.ok is False
    logs = "\n".join(result.logs)
    assert "apps/v9" in logs
    assert "Command failed with exit code 1" in logs


def test_manifest_validator_templates_helm_chart_before_kubectl() -> None:
    runner = RecordingRunner()
    validator = ManifestValidator(runner=runner)

    result = validator.validate_files(
        {
            "chart/Chart.yaml": b"apiVersion: v2\nname: app\nversion: 0.1.0\n",
            "chart/templates/service.yaml": b"""apiVersion: v1
kind: Service
metadata:
  name: app
""",
        }
    )

    assert result.ok is True
    assert runner.commands[0][:2] == ["helm", "template"]
    assert runner.commands[1][:2] == ["kubectl", "apply"]
