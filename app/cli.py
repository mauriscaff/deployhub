import argparse
import sys
from pathlib import Path

from app.services.deploy_policy import scan_plaintext_secrets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deployhub")
    subparsers = parser.add_subparsers(dest="command", required=True)
    scan_parser = subparsers.add_parser("scan-secrets")
    scan_parser.add_argument("paths", nargs="*", default=["."])
    scan_parser.add_argument("--staged", action="store_true", help="Accepted for pre-commit hooks.")
    args = parser.parse_args(argv)

    if args.command == "scan-secrets":
        return _scan_secrets(args.paths)
    return 1


def _scan_secrets(paths: list[str]) -> int:
    files: dict[str, bytes] = {}
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists():
            continue
        if path.is_file():
            files[str(path)] = path.read_bytes()
            continue
        for item in path.rglob("*"):
            if item.is_file() and ".git" not in item.parts and ".venv" not in item.parts:
                files[str(item)] = item.read_bytes()

    findings = scan_plaintext_secrets(files)
    for finding in findings:
        print(finding.render(), file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
