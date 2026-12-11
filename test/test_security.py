# test/test_security.py
import os
import pytest
from src.guardrails.security import (
    FORBIDDEN_TOKENS,
    build_sanitized_env,
    check_command_safety,
    collect_protected_secrets,
    is_sensitive_path,
    is_within_workspace,
    redact_secrets,
    request_human_approval,
)
from src.infrastructure.file_handler import FileHandler
from src.infrastructure.terminal_sandbox import PersistentBashSandbox


def test_is_within_workspace_allows_valid_paths(tmp_path):
    root = str(tmp_path)
    nested = str(tmp_path / "src" / "app.py")

    assert is_within_workspace(root, root) is True
    assert is_within_workspace(nested, root) is True


def test_is_within_workspace_blocks_traversal_and_prefix_tricks(tmp_path):
    root = str(tmp_path / "workspace")
    outside_parent = str(tmp_path / "secret.txt")
    sibling_prefix = str(tmp_path / "workspace_evil" / "file.txt")

    assert is_within_workspace(outside_parent, root) is False
    assert is_within_workspace(sibling_prefix, root) is False


def test_is_within_workspace_blocks_symlink_escape(tmp_path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside.txt"
    workspace.mkdir()
    outside.write_text("sensitive outside data", encoding="utf-8")

    escape_link = workspace / "escape_link.txt"
    escape_link.symlink_to(outside)

    assert is_within_workspace(str(escape_link), str(workspace)) is False


def test_check_command_safety_allows_safe_commands():
    for cmd in ["pytest -v", "ls -la", "python src/main.py", "git status"]:
        is_safe, msg = check_command_safety(cmd)
        assert is_safe is True
        assert msg == "OK"


@pytest.mark.parametrize("token", FORBIDDEN_TOKENS)
def test_check_command_safety_blocks_all_forbidden_tokens(token):
    is_safe, msg = check_command_safety(f"echo start && {token} something")
    assert is_safe is False
    assert "Access denied" in msg
    assert token in msg


def test_request_human_approval_approved(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "y")
    approved, msg = request_human_approval("File Write", "Write 10 chars")
    assert approved is True
    assert msg == "Approved"


def test_request_human_approval_denied_with_reason(monkeypatch):
    responses = iter(["n", "Do not modify config files"])
    monkeypatch.setattr("builtins.input", lambda _: next(responses))

    approved, msg = request_human_approval("File Write", "Write config.py")
    assert approved is False
    assert "Execution Denied" in msg
    assert "Do not modify config files" in msg


def test_request_human_approval_keyboard_interrupt(monkeypatch):
    def raise_interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", raise_interrupt)
    approved, msg = request_human_approval("Terminal Access", "ls")
    assert approved is False
    assert "User cancelled execution." in msg


def test_is_sensitive_path_blocks_secrets_and_allows_templates(tmp_path):
    assert is_sensitive_path(str(tmp_path / ".env")) is True
    assert is_sensitive_path(str(tmp_path / ".env.local")) is True
    assert is_sensitive_path(str(tmp_path / ".env.production")) is True
    assert is_sensitive_path(str(tmp_path / "private.pem")) is True
    assert is_sensitive_path(str(tmp_path / "server.key")) is True
    assert is_sensitive_path(str(tmp_path / "id_rsa")) is True
    assert is_sensitive_path(str(tmp_path / "id_ed25519.pub")) is True
    assert is_sensitive_path(str(tmp_path / "credentials.json")) is True
    assert is_sensitive_path(str(tmp_path / "client_secret_123.json")) is True

    # Safe templates and normal files remain allowed
    assert is_sensitive_path(str(tmp_path / ".env.example")) is False
    assert is_sensitive_path(str(tmp_path / ".env.sample")) is False
    assert is_sensitive_path(str(tmp_path / ".env.template")) is False
    assert is_sensitive_path(str(tmp_path / "src" / "config.py")) is False


def test_is_sensitive_path_catches_symlink_to_env(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("YOUTUBE_API_KEY=super_secret_value_123", encoding="utf-8")

    disguised_link = tmp_path / "notes.txt"
    disguised_link.symlink_to(env_file)

    assert is_sensitive_path(str(disguised_link)) is True


def test_build_sanitized_env_strips_api_keys():
    fake_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/chris",
        "VIRTUAL_ENV": "/home/chris/venv",
        "GOOGLE_API_KEY": "AIzaSySecretKey12345",
        "YOUTUBE_API_KEY": "yt_secret_987654321",
        "DDG_SECRET_TOKEN": "ddg_secret_abcdef",
    }

    sanitized = build_sanitized_env(fake_env)

    assert sanitized == {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/chris",
        "VIRTUAL_ENV": "/home/chris/venv",
    }
    assert "GOOGLE_API_KEY" not in sanitized
    assert "YOUTUBE_API_KEY" not in sanitized
    assert "DDG_SECRET_TOKEN" not in sanitized


def test_collect_and_redact_secrets(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# Comment line\nYOUTUBE_API_KEY="yt_live_secret_998877"\nSHORT=123\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("CUSTOM_SERVICE_TOKEN", "tok_env_secret_554433")

    secrets = collect_protected_secrets([str(env_file)])
    assert "yt_live_secret_998877" in secrets
    assert "tok_env_secret_554433" in secrets
    assert "123" not in secrets

    raw_output = (
        "Loaded key yt_live_secret_998877 and token tok_env_secret_554433 from config."
    )
    scrubbed = redact_secrets(raw_output, secrets)
    assert "yt_live_secret_998877" not in scrubbed
    assert "tok_env_secret_554433" not in scrubbed
    assert scrubbed == (
        "Loaded key [REDACTED_SECRET] and token [REDACTED_SECRET] from config."
    )


def test_file_handler_hides_and_blocks_env_files(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".env").write_text("YOUTUBE_API_KEY=secret_key_value", encoding="utf-8")
    (workspace / ".env.example").write_text("YOUTUBE_API_KEY=your_key_here", encoding="utf-8")
    (workspace / "app.py").write_text("print('hello')", encoding="utf-8")

    sandbox = PersistentBashSandbox(initial_dir=str(workspace))
    try:
        handler = FileHandler(sandbox, str(workspace))

        listed = handler.list_files()
        assert ".env" not in listed
        assert ".env.example" in listed
        assert "app.py" in listed

        with pytest.raises(PermissionError, match="blocked by security policy"):
            handler.read_file(".env")

        with pytest.raises(PermissionError, match="blocked by security policy"):
            handler.write_file(".env", "OVERWRITE=1")

        # Subprocess shell has zero access to parent API keys
        os.environ["TEST_LEAK_API_KEY"] = "secret_should_not_leak_999"
        try:
            env_dump = sandbox.execute_command("env")
            assert "secret_should_not_leak_999" not in env_dump
        finally:
            del os.environ["TEST_LEAK_API_KEY"]
    finally:
        sandbox.close()
