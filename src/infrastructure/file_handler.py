# src/infrastructure/file_handler.py
import os
from src.guardrails.security import is_sensitive_path, is_within_workspace
from src.infrastructure.terminal_sandbox import PersistentBashSandbox


class FileHandler:
    """Infrastructure layer responsible for sandboxed disk I/O and path resolution."""

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def resolve_path(self, path: str) -> str:
        """Resolves a path relative to the sandbox's current directory and enforces workspace & secret bounds."""
        current_dir = self.sandbox.get_cwd()
        resolved = os.path.normpath(os.path.join(current_dir, path))
        if not is_within_workspace(resolved, self.workspace_root):
            raise PermissionError(f"Security Error: '{path}' is outside the allowed workspace.")
        if is_sensitive_path(resolved):
            raise PermissionError(
                f"Security Error: Access to sensitive file '{path}' is blocked by security policy."
            )
        return resolved

    def read_file(self, file_path: str) -> str:
        resolved = self.resolve_path(file_path)
        if not os.path.exists(resolved):
            raise FileNotFoundError(f"Error: File '{file_path}' does not exist.")
        if os.path.isdir(resolved):
            raise IsADirectoryError(f"Error: '{file_path}' is a directory, not a file.")
        with open(resolved, "r", encoding="utf-8") as f:
            return f.read()

    def write_file(self, file_path: str, content: str) -> str:
        resolved = self.resolve_path(file_path)
        os.makedirs(os.path.dirname(resolved), exist_ok=True)
        with open(resolved, "w", encoding="utf-8") as f:
            f.write(content)
        return resolved

    def list_files(self, sub_dir: str = ".") -> list[str]:
        target_dir = self.resolve_path(sub_dir)
        if not os.path.isdir(target_dir):
            raise NotADirectoryError(f"Error: Directory '{sub_dir}' does not exist.")

        current_dir = self.sandbox.get_cwd()
        paths = []
        ignore = {".git", ".venv", "venv", "__pycache__", "node_modules"}

        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in ignore]
            for f in sorted(files):
                full_path = os.path.join(root, f)
                if is_sensitive_path(full_path):
                    continue
                rel = os.path.relpath(full_path, current_dir)
                paths.append(rel)
        return sorted(paths)
