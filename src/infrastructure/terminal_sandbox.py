# src/infrastructure/terminal_sandbox.py
import selectors
import shlex
import subprocess
import time
from src.guardrails.security import build_sanitized_env, is_within_workspace


class PersistentBashSandbox:
    def __init__(self, initial_dir: str, timeout_seconds: float = 20.0):
        self.workspace_root = initial_dir
        self.timeout_seconds = timeout_seconds
        self.sentinel = "---COMMAND_FINISHED_SENTINEL---"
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

    def execute_command(self, command: str) -> str:
        command = command.strip()
        if not command:
            return "Error: Empty command."

        self._send(f'{command}\necho "$? {self.sentinel}"\n')

        output_lines = []
        exit_code = 0
        deadline = time.monotonic() + self.timeout_seconds

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._restart_process()
                return (
                    f"Error: Command timed out after {self.timeout_seconds}s. "
                    "Background shell was restarted in workspace root."
                )

            events = self.selector.select(timeout=min(0.05, remaining))
            if not events:
                continue

            line = self._readline()
            if not line:
                self._restart_process()
                return "Error: Shell process terminated unexpectedly and was restarted."

            if self.sentinel in line:
                prefix = line.split(self.sentinel)[0].strip()
                if prefix.isdigit():
                    exit_code = int(prefix)
                break

            output_lines.append(line)

        output = "".join(output_lines).strip()
        current_dir = self._raw_pwd()
        if not is_within_workspace(current_dir, self.workspace_root):
            self._raw_cd(self.workspace_root)
            return (
                f"Security Warning: Command attempted to navigate outside workspace "
                f"('{current_dir}'). Shell reset to '{self.workspace_root}'."
            )

        if exit_code != 0:
            return f"[Exit Code: {exit_code}]\n{output}".strip()

        return output if output else "(Command succeeded with no output)"

    def _raw_pwd(self) -> str:
        self._send(f"pwd\necho {shlex.quote(self.sentinel)}\n")
        lines = []
        while True:
            line = self._readline()
            if not line or self.sentinel in line:
                break
            lines.append(line.strip())
        return "".join(lines)

    def _raw_cd(self, target_dir: str):
        safe_dir = shlex.quote(target_dir)
        self._send(f"cd {safe_dir}\necho {shlex.quote(self.sentinel)}\n")
        while True:
            line = self._readline()
            if not line or self.sentinel in line:
                break

    def get_cwd(self) -> str:
        return self._raw_pwd()

    def close(self):
        if hasattr(self, "selector"):
            self.selector.unregister(self.process.stdout)
            self.selector.close()
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=2)
