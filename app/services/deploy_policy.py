import re
from dataclasses import dataclass

import yaml

SENSITIVE_KEYWORDS = (
    "PASS",
    "PASSWORD",
    "PASSWD",
    "PWD",
    "TOKEN",
    "SECRET",
    "API_KEY",
    "APIKEY",
    "PRIVATE_KEY",
    "CREDENTIAL",
    "AUTH",
)

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?im)^\s*(password|passwd|pwd|api[_-]?key|apikey|token|secret)"
            r"\s*[:=]\s*['\"]?(?!\$ENV:)[^'\"\s#]{8,}"
        ),
        "possible plaintext secret assignment",
    ),
    (
        re.compile(r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}"),
        "possible JWT token",
    ),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "possible AWS access key"),
    (re.compile(r"-----BEGIN (RSA|EC|OPENSSH) PRIVATE KEY-----"), "private key material"),
)

EGRESS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:https?|redis|postgres|mysql|mongodb)://[^\s\"'<>]+", re.IGNORECASE),
    re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}:\d{2,5}\b"),
    re.compile(r"\b[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,}:\d{2,5}\b"),
)


@dataclass(frozen=True)
class SecretFinding:
    path: str
    reason: str
    line: int

    def render(self) -> str:
        return f"{self.path}:{self.line} {self.reason}"


def is_sensitive_key(name: str) -> bool:
    normalized = name.upper().replace("-", "_")
    return any(keyword in normalized for keyword in SENSITIVE_KEYWORDS)


def plaintext_secret_env_names(env: dict[str, str]) -> list[str]:
    return sorted(name for name, value in env.items() if value and is_sensitive_key(name))


def scan_plaintext_secrets(files: dict[str, bytes]) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for path, content in files.items():
        normalized_path = path.replace("\\", "/")
        if _skip_secret_scan(normalized_path):
            continue
        text = content.decode("utf-8", errors="ignore")
        for pattern, reason in SECRET_PATTERNS:
            for match in pattern.finditer(text):
                findings.append(
                    SecretFinding(
                        path=normalized_path,
                        reason=reason,
                        line=text.count("\n", 0, match.start()) + 1,
                    )
                )
    return findings


def scan_sensitive_configmap_values(files: dict[str, bytes]) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for path, content in files.items():
        normalized_path = path.replace("\\", "/")
        if not normalized_path.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all(content.decode("utf-8")))
        except (UnicodeDecodeError, yaml.YAMLError):
            continue
        line_lookup = _line_lookup(content.decode("utf-8", errors="ignore"))
        for document in documents:
            if not isinstance(document, dict) or document.get("kind") != "ConfigMap":
                continue
            data = document.get("data")
            if not isinstance(data, dict):
                continue
            for key, value in data.items():
                key_text = str(key)
                if not is_sensitive_key(key_text):
                    continue
                reason = (
                    "sensitive ConfigMap key has empty value"
                    if value in (None, "")
                    else "sensitive value must be provided through Secret or SealedSecret"
                )
                findings.append(
                    SecretFinding(
                        path=normalized_path,
                        reason=f"{reason}: {key_text}",
                        line=line_lookup.get(key_text, 1),
                    )
                )
    return findings


def detect_egress_targets(files: dict[str, bytes]) -> list[str]:
    targets: set[str] = set()
    for content in files.values():
        text = content.decode("utf-8", errors="ignore")
        for pattern in EGRESS_PATTERNS:
            targets.update(match.group(0).rstrip("),.;") for match in pattern.finditer(text))
    return sorted(targets)


def _line_lookup(text: str) -> dict[str, int]:
    lookup: dict[str, int] = {}
    for index, line in enumerate(text.splitlines(), start=1):
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_-]*)\s*:", line)
        if match:
            lookup.setdefault(match.group(1), index)
    return lookup


def _skip_secret_scan(path: str) -> bool:
    lowered = path.lower()
    if lowered.endswith((".md", ".txt")):
        return True
    return any(part in lowered for part in ("/tests/", "/test/", ".example", ".sample"))
