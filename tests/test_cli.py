from app.cli import main


def test_scan_secrets_cli_returns_zero_for_clean_file(tmp_path) -> None:
    clean = tmp_path / "config.yaml"
    clean.write_text("host: api.internal\n", encoding="utf-8")

    assert main(["scan-secrets", str(clean)]) == 0


def test_scan_secrets_cli_returns_one_for_secret(tmp_path) -> None:
    leaked = tmp_path / "config.yaml"
    leaked.write_text("password: supersecretvalue\n", encoding="utf-8")

    assert main(["scan-secrets", str(leaked)]) == 1
