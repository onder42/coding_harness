import os
from src.infrastructure.terminal_sandbox import PersistentBashSandbox


def test_sandbox_executes_command_and_captures_output(sandbox):
    output = sandbox.execute_command("echo 'hello harness'")
    assert output == "hello harness"


def test_sandbox_empty_command_returns_error(sandbox):
    assert sandbox.execute_command("   ") == "Error: Empty command."


def test_sandbox_persists_directory_and_env_across_calls(sandbox, tmp_path):
    sub = tmp_path / "nested_dir"
    sub.mkdir()

    sandbox.execute_command("export TEST_VAR=42")
    sandbox.execute_command("cd nested_dir")

    assert sandbox.get_cwd() == str(sub)
    assert sandbox.execute_command("echo $TEST_VAR") == "42"


def test_sandbox_reports_nonzero_exit_code(sandbox):
    result = sandbox.execute_command("bash -c 'echo bad stuff; exit 3'")
    assert result.startswith("[Exit Code: 3]")
    assert "bad stuff" in result


def test_sandbox_handles_command_with_no_output(sandbox):
    result = sandbox.execute_command("true")
    assert result == "(Command succeeded with no output)"


def test_sandbox_blocks_cd_outside_workspace_and_resets(sandbox, tmp_path):
    result = sandbox.execute_command("cd ..")
    assert "Security Warning" in result
    assert sandbox.get_cwd() == os.path.abspath(str(tmp_path))


def test_sandbox_timeout_restarts_shell_cleanly(tmp_path):
    fast_sandbox = PersistentBashSandbox(initial_dir=str(tmp_path), timeout_seconds=0.3)
    try:
        timeout_msg = fast_sandbox.execute_command("sleep 2")
        assert "Error: Command timed out" in timeout_msg

        # Verify the restarted background shell still works after a timeout
        recovery = fast_sandbox.execute_command("echo 'recovered'")
        assert recovery == "recovered"
        assert fast_sandbox.get_cwd() == str(tmp_path)
    finally:
        fast_sandbox.close()
