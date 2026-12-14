# src/guardrails/security.py
import fnmatch
import os
from typing import Dict, Callable, Iterable, List, Set


ApprovalHandler = Callable[[str, str], tuple[bool, str]]

FORBIDDEN_TOKENS = [
    "rm -rf /",
    "rm -rf ~",
    "rm -rf $HOME",
    "dd if=",
    ":(){ :|:& };:",
    "chmod",
    "shutdown",
    "/testbed",
    ".env",
    "printenv",
]

SENSITIVE_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "id_ed25519*",
    "credentials*.json",
    "*secret*.json",
)

SAFE_ENV_TEMPLATE_NAMES = frozenset({
    ".env.example",
    ".env.sample",
    ".env.template",
})

ALLOWED_SUBPROCESS_ENV_VARS = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "TERM",
    "TMPDIR",
    "VIRTUAL_ENV",
    "PYTHONPATH",
)

SECRET_ENV_SUFFIXES = ("_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_CREDENTIAL", "_CREDENTIALS")


def is_within_workspace(target_path: str, allowed_root: str) -> bool:
    """Ensures file operations stay locked inside your designated sandbox folder."""
    real_root = os.path.realpath(allowed_root)
    real_target = os.path.realpath(target_path)
    return os.path.commonpath([real_root, real_target]) == real_root


def is_sensitive_path(target_path: str) -> bool:
    """Returns True if the target path or its symlink destination matches a protected secret file."""
    candidates = {
        os.path.basename(target_path).lower(),
        os.path.basename(os.path.realpath(target_path)).lower(),
    }
    for name in candidates:
        if not name or name in SAFE_ENV_TEMPLATE_NAMES:
            continue
        if any(fnmatch.fnmatch(name, pattern) for pattern in SENSITIVE_FILE_PATTERNS):
            return True
    return False


def build_sanitized_env(base_env: Dict[str, str] | None = None) -> Dict[str, str]:
    """Constructs a minimal allowlisted environment so .env API keys never leak into subprocesses."""
    source = base_env if base_env is not None else os.environ
    sanitized: Dict[str, str] = {}
    for key in ALLOWED_SUBPROCESS_ENV_VARS:
        if key in source:
            sanitized[key] = source[key]
    return sanitized


def collect_protected_secrets(env_paths: Iterable[str] = (".env",)) -> List[str]:
    """Collects non-trivial secret values from .env files and os.environ for output redaction."""
    secrets: Set[str] = set()

    for key, val in os.environ.items():
        if val and len(val.strip()) >= 8 and key.upper().endswith(SECRET_ENV_SUFFIXES):
            secrets.add(val.strip())

    for env_path in env_paths:
        if not env_path or not os.path.isfile(env_path):
            continue
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    _, value = line.split("=", 1)
                    cleaned = value.strip().strip("'\"")
                    if len(cleaned) >= 8:
                        secrets.add(cleaned)
        except OSError:
            continue

    # Sort longest-first so compound tokens are redacted cleanly before substrings
    return sorted(secrets, key=len, reverse=True)


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replaces any occurrences of protected secret values with [REDACTED_SECRET]."""
    if not text:
        return text
    redacted = text
    for secret in secrets:
        if secret and secret in redacted:
            redacted = redacted.replace(secret, "[REDACTED_SECRET]")
    return redacted


def check_command_safety(command: str) -> tuple[bool, str]:
    """Hard security block that triggers before the human prompt even appears."""
    clean_cmd = command.strip()
    for token in FORBIDDEN_TOKENS:
        if token in clean_cmd:
            return (
                False,
                f"Access denied: Blocked dangerous token '{token}' by local security policy.",
            )
    return True, "OK"


def request_human_approval(action_title: str, details: str) -> tuple[bool, str]:
    """Visual Interception Gate requiring explicit terminal confirmation."""
    print("\n" + "=" * 50)
    print(f"AGENT REQUESTING {action_title.upper()}")
    print(f"DETAILS: {details}")
    print("=" * 50)

    try:
        choice = input("Approve execution? (y/N): ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\nExecution canceled by user interface.")
        return False, "User cancelled execution."

    if choice != "y":
        user_instruction = input("add reason?: ")
        print("Action Denied. Sending refusal message to the AI.")
        return False, (
            "Execution Denied: The user inspected this action and rejected it. "
            f"user reasoning for denied: {user_instruction}"
        )

    return True, "Approved"
