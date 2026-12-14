import selectors
import shlex
import subprocess
import time
import uuid
from src.guardrails.security import build_sanitized_env, is_within_workspace


class PersistentBashSandbox:
    def __init__(self, initial_dir: str, timeout_seconds: float = 20.0):
        self.workspace_root = initial_dir
        self.timeout_seconds = timeout_seconds
        self._start_process()

    def _start_process(self):
        self.process = subprocess.Popen(
            ["bash", "--noprofile", "--norc"],
            cwd=self.workspace_root,
            env=build_sanitized_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def _restart_process(self):
        self.close()
        self._start_process()

    def _send(self, text: str) -> None:
        self.process.stdin.write(text.encode("utf-8"))
        self.process.stdin.flush()

    def _readline(self) -> str:
        raw = self.process.stdout.readline()
        return raw.decode("utf-8", errors="replace") if raw else ""

    def _run_with_timeout(
        self, command: str, timeout: float
    ) -> tuple[bool, int, str]:
        """Runs a shell command with a strict deadline and unique per-call sentinel."""
        if self.process.poll() is not None:
            self._restart_process()

        sentinel = f"---COMMAND_FINISHED_SENTINEL-{uuid.uuid4().hex}---"
        try:
            self._send(f'{command}\necho "$? {sentinel}"\n')
        except (BrokenPipeError, OSError):
            self._restart_process()
            return False, -1, "Error: Shell pipe broke and background shell was restarted."

        output_lines: list[str] = []
        exit_code = 0
        deadline = time.monotonic() + timeout

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._restart_process()
                return (
                    False,
                    -1,
                    f"Error: Command timed out after {timeout}s. "
                    "Background shell was restarted in workspace root.",
                )

            events = self.selector.select(timeout=min(0.05, remaining))
            if not events:
                continue

            line = self._readline()
            if not line:
                self._restart_process()
                return (
                    False,
                    -1,
                    "Error: Shell process terminated unexpectedly and was restarted.",
                )

            if sentinel in line:
                prefix = line.split(sentinel)[0].strip()
                if prefix.isdigit():
                    exit_code = int(prefix)
                break

            output_lines.append(line)

        return True, exit_code, "".join(output_lines).strip()

    def execute_command(self, command: str) -> str:
        command = command.strip()
        if not command:
            return "Error: Empty command."

        ok, exit_code, output = self._run_with_timeout(command, self.timeout_seconds)
        if not ok:
            return output

        try:
            current_dir = self._raw_pwd()
        except RuntimeError as e:
            return f"Error: {e}"

        if not is_within_workspace(current_dir, self.workspace_root):
            try:
                self._raw_cd(self.workspace_root)
            except RuntimeError as e:
                return f"Error: {e}"
            return (
                f"Security Warning: Command attempted to navigate outside workspace "
                f"('{current_dir}'). Shell reset to '{self.workspace_root}'."
            )

        if exit_code != 0:
            return f"[Exit Code: {exit_code}]\n{output}".strip()

        return output if output else "(Command succeeded with no output)"

    def _raw_pwd(self) -> str:
        ok, exit_code, output = self._run_with_timeout("pwd", timeout=2.0)
        if not ok or exit_code != 0 or not output:
            raise RuntimeError("Failed to query shell working directory; shell restarted.")
        return output.splitlines()[-1].strip()

    def _raw_cd(self, target_dir: str) -> None:
        safe_dir = shlex.quote(target_dir)
        ok, exit_code, _ = self._run_with_timeout(f"cd {safe_dir}", timeout=2.0)
        if not ok or exit_code != 0:
            raise RuntimeError(f"Failed to reset shell directory to '{target_dir}'; shell restarted.")

    def get_cwd(self) -> str:
        try:
            return self._raw_pwd()
        except RuntimeError:
            return self.workspace_root

    def close(self):
        if hasattr(self, "selector"):
            try:
                self.selector.unregister(self.process.stdout)
            except Exception:
                pass
            self.selector.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
