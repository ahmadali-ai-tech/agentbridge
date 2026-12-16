"""Secret detection and redaction utilities to prevent credential leaks."""

from __future__ import annotations

from pathlib import Path
import re


SECRET_FILENAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.development",
        ".env.production",
        ".env.staging",
        ".env.test",
        ".npmrc",
        ".pypirc",
        ".netrc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "service-account.json",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "secrets.toml",
    }
)

SECRET_EXTENSIONS = frozenset({".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"})
SAFE_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")

# Common token/key patterns + generic assignment patterns
SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(https?://)([^:/\s]+):([^@/\s]+)@"), r"\1\2:[REDACTED]@"),
    (
        re.compile(
            r"""((?:api[_-]?key|secret|password|passwd|pwd|token|private[_-]?key|client[_-]?secret|access[_-]?key)\s*[:=]\s*['"]?)([^\s'",;}{]{4,})(['"]?)""",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]\3",
    ),
]


def is_secret_file(rel_path: str) -> bool:
    """Return True if file path likely contains raw secrets/credentials."""
    name = Path(rel_path).name.lower()
    if any(name.endswith(sfx) for sfx in SAFE_TEMPLATE_SUFFIXES):
        return False
    if name in SECRET_FILENAMES:
        return True
    if name.startswith(".env."):
        return True
    if Path(name).suffix.lower() in SECRET_EXTENSIONS:
        return True
    if any(tok in name for tok in ("secret", "credential", "private_key", "privatekey")) and Path(name).suffix.lower() in {
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".conf",
        ".txt",
        "",
    }:
        return True
    return False


def redact_secrets(text: str) -> str:
    """Scrub likely API keys, tokens, passwords, and basic-auth URLs from text."""
    if not text:
        return text
    cleaned = text
    for pattern, replacement in SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def redact_lines(lines: list[str]) -> list[str]:
    """Apply secret redaction across a list of lines."""
    return [redact_secrets(line) for line in lines]
