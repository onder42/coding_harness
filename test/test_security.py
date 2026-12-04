import pytest
from src.guardrails.security import (
    FORBIDDEN_TOKENS,
    check_command_safety,
    is_within_workspace,
    request_human_approval,
)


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
