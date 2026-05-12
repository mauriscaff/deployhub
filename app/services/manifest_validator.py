import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ManifestValidationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ManifestValidationResult:
    ok: bool
    logs: list[str] = field(default_factory=list)


CommandRunner = Callable[[Sequence[str], Path], subprocess.CompletedProcess[str]]


class ManifestValidator:
    def __init__(
        self,
        *,
        kubectl: str = "kubectl",
        helm: str = "helm",
        validate: str = "true",
        runner: CommandRunner | None = None,
    ) -> None:
        self.kubectl = kubectl
        self.helm = helm
        self.validate = validate
        self._uses_default_runner = runner is None
        self.runner = runner or self._run_command

    def validate_files(self, files: dict[str, bytes | str]) -> ManifestValidationResult:
        logs: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="deployhub-manifests-") as tmp:
                root = Path(tmp)
                self._write_files(root, files)
                self._validate_yaml_syntax(root, files)

                charts = self._chart_dirs(root)
                if charts:
                    for chart in charts:
                        rendered = root / f".deployhub-rendered-{chart.name}.yaml"
                        self._run_checked(
                            [self.helm, "template", chart.name, str(chart)],
                            root,
                            logs,
                            output_file=rendered,
                        )
                        self._run_checked(
                            [
                                self.kubectl,
                                "apply",
                                "--dry-run=client",
                                f"--validate={self.validate}",
                                "-f",
                                str(rendered),
                            ],
                            root,
                            logs,
                        )
                    return ManifestValidationResult(ok=True, logs=logs)

                kustomizations = self._kustomization_dirs(root)
                if kustomizations:
                    for directory in kustomizations:
                        self._run_checked(
                            [
                                self.kubectl,
                                "apply",
                                "--dry-run=client",
                                f"--validate={self.validate}",
                                "-k",
                                str(directory),
                            ],
                            root,
                            logs,
                        )
                    return ManifestValidationResult(ok=True, logs=logs)

                manifest_bundle = root / ".deployhub-manifest-bundle.yaml"
                self._write_manifest_bundle(root, files, manifest_bundle)
                self._run_checked(
                    [
                        self.kubectl,
                        "apply",
                        "--dry-run=client",
                        f"--validate={self.validate}",
                        "-f",
                        str(manifest_bundle),
                    ],
                    root,
                    logs,
                )
                return ManifestValidationResult(ok=True, logs=logs)
        except ManifestValidationError as exc:
            logs.append(str(exc))
            return ManifestValidationResult(ok=False, logs=logs)

    @staticmethod
    def require_success(result: ManifestValidationResult) -> None:
        if not result.ok:
            rendered = "\n".join(result.logs)
            raise ManifestValidationError(f"Manifest validation failed:\n{rendered}")

    @staticmethod
    def _write_files(root: Path, files: dict[str, bytes | str]) -> None:
        for path, content in files.items():
            destination = root / path.replace("\\", "/")
            destination.parent.mkdir(parents=True, exist_ok=True)
            raw = content.encode("utf-8") if isinstance(content, str) else content
            destination.write_bytes(raw)

    @staticmethod
    def _validate_yaml_syntax(root: Path, files: dict[str, bytes | str]) -> None:
        for path, content in files.items():
            if not path.replace("\\", "/").lower().endswith((".yaml", ".yml")):
                continue
            try:
                text = content if isinstance(content, str) else content.decode("utf-8")
                list(yaml.safe_load_all(text))
            except (UnicodeDecodeError, yaml.YAMLError) as exc:
                raise ManifestValidationError(
                    f"YAML syntax error in {path}: {exc}"
                ) from exc

    @staticmethod
    def _chart_dirs(root: Path) -> list[Path]:
        return sorted(path.parent for path in root.rglob("Chart.yaml"))

    @staticmethod
    def _kustomization_dirs(root: Path) -> list[Path]:
        names = {"kustomization.yaml", "kustomization.yml", "Kustomization"}
        return sorted(
            path.parent
            for path in root.rglob("*")
            if path.is_file() and path.name in names
        )

    @staticmethod
    def _write_manifest_bundle(
        root: Path,
        files: dict[str, bytes | str],
        destination: Path,
    ) -> None:
        documents: list[str] = []
        for path, content in sorted(files.items()):
            if not path.replace("\\", "/").lower().endswith((".yaml", ".yml")):
                continue
            text = content if isinstance(content, str) else content.decode("utf-8")
            if ManifestValidator._contains_kubernetes_resource(text):
                documents.append(f"# Source: {path}\n{text.strip()}\n")
        if not documents:
            raise ManifestValidationError("No Kubernetes manifests or Helm charts found.")
        destination.write_text("---\n".join(documents), encoding="utf-8")

    @staticmethod
    def _contains_kubernetes_resource(text: str) -> bool:
        try:
            documents = yaml.safe_load_all(text)
            return any(
                isinstance(document, dict)
                and isinstance(document.get("apiVersion"), str)
                and isinstance(document.get("kind"), str)
                and document.get("kind") != "Kustomization"
                for document in documents
            )
        except yaml.YAMLError:
            return False

    def _run_checked(
        self,
        command: Sequence[str],
        cwd: Path,
        logs: list[str],
        *,
        output_file: Path | None = None,
    ) -> None:
        executable = command[0]
        if shutil.which(executable) is None and self._uses_default_runner:
            raise ManifestValidationError(
                f"Required validation tool not found in PATH: {executable}"
            )
        logs.append(f"$ {' '.join(command)}")
        result = self.runner(command, cwd)
        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        if stdout:
            logs.append(stdout)
        if stderr:
            logs.append(stderr)
        if result.returncode != 0:
            raise ManifestValidationError(
                f"Command failed with exit code {result.returncode}: {' '.join(command)}"
            )
        if output_file is not None:
            output_file.write_text(result.stdout or "", encoding="utf-8")

    @staticmethod
    def _run_command(
        command: Sequence[str],
        cwd: Path,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(command),
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
        )
