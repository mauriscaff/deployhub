import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.manifest_validator import ManifestValidator


def _read_files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if any(part.startswith(".git") for part in path.relative_to(root).parts):
            continue
        files[relative] = path.read_bytes()
    return files


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate Kubernetes manifests or Helm charts with kubectl dry-run."
    )
    parser.add_argument("path", nargs="?", default=".", help="Manifest or chart directory.")
    parser.add_argument("--kubectl", default="kubectl", help="kubectl executable.")
    parser.add_argument("--helm", default="helm", help="helm executable.")
    parser.add_argument(
        "--validate",
        default="true",
        choices=("true", "false", "strict", "warn", "ignore"),
        help="Value passed to kubectl --validate.",
    )
    args = parser.parse_args()

    root = Path(args.path).resolve()
    if not root.exists():
        print(f"manifest path not found: {root}", file=sys.stderr)
        return 2
    if root.is_file():
        files = {root.name: root.read_bytes()}
    else:
        files = _read_files(root)

    result = ManifestValidator(
        kubectl=args.kubectl,
        helm=args.helm,
        validate=args.validate,
    ).validate_files(files)
    stream = sys.stdout if result.ok else sys.stderr
    for line in result.logs:
        print(line, file=stream)
    if result.ok:
        print("manifest validation succeeded", file=stream)
        return 0
    print("manifest validation failed", file=stream)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
