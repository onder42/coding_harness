import ast
import os
from pydantic import BaseModel, Field
from src.guardrails.security import is_within_workspace, request_human_approval
from src.tools.base import BaseTool
from src.tools.terminal import PersistentBashSandbox


class ReadFileArgs(BaseModel):
    file_path: str = Field(..., description="Relative or absolute path to the file.")


class ReadFileTool(BaseTool):
    name = "read_file"
    description = "Read the text contents of a file inside the workspace."
    args_schema = ReadFileArgs

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def execute(self, file_path: str) -> str:
        current_dir = self.sandbox.get_cwd()
        resolved_path = os.path.normpath(os.path.join(current_dir, file_path))

        if not is_within_workspace(resolved_path, self.workspace_root):
            return f"Security Error: '{file_path}' is outside the allowed workspace."

        if not os.path.exists(resolved_path):
            return f"Error: File '{file_path}' does not exist."

        with open(resolved_path, "r", encoding="utf-8") as f:
            return f.read()


class WriteFileArgs(BaseModel):
    file_path: str = Field(..., description="Path where the file should be written.")
    content: str = Field(..., description="Full text content to write into the file.")


class WriteFileTool(BaseTool):
    name = "write_file"
    description = "Create or overwrite a file with new content inside the workspace."
    args_schema = WriteFileArgs

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def execute(self, file_path: str, content: str) -> str:
        current_dir = self.sandbox.get_cwd()
        resolved_path = os.path.normpath(os.path.join(current_dir, file_path))

        if not is_within_workspace(resolved_path, self.workspace_root):
            return f"Security Error: '{file_path}' is outside the allowed workspace."

        approved, approval_msg = request_human_approval(
            "File Write", f"Write {len(content)} chars to {resolved_path}"
        )
        if not approved:
            return approval_msg

        os.makedirs(os.path.dirname(resolved_path), exist_ok=True)
        with open(resolved_path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Successfully wrote to {resolved_path}"


# Add to src/tools/file_system.py

class ListFilesArgs(BaseModel):
    sub_dir: str = Field(
        default=".", 
        description="Relative directory path inside the workspace to list (defaults to '.')."
    )

class ListFilesTool(BaseTool):
    name = "list_files"
    description = (
        "Recursively list ALL files across the entire workspace in one call. "
        "You only need to call this once per task."
    )

    args_schema = ListFilesArgs

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def execute(self, sub_dir: str = ".") -> str:
        current_dir = self.sandbox.get_cwd()
        target_dir = os.path.normpath(os.path.join(current_dir, sub_dir))

        if not is_within_workspace(target_dir, self.workspace_root):
            return f"Security Error: '{sub_dir}' is outside the allowed workspace."
        if not os.path.isdir(target_dir):
            return f"Error: Directory '{sub_dir}' does not exist."

        paths = []
        ignore = {".git", ".venv", "venv", "__pycache__", "node_modules"}
        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in sorted(dirs) if d not in ignore]
            for f in sorted(files):
                rel = os.path.relpath(os.path.join(root, f), current_dir)
                paths.append(rel)

        return "\n".join(paths) if paths else "(empty workspace)"


class EditFileArgs(BaseModel):
    file_path: str = Field(..., description="Relative or absolute path to the file.")
    old_text: str = Field(
        ...,
        description="Exact existing text block to replace. Must match uniquely once in the file.",
    )
    new_text: str = Field(
        ...,
        description="New text block that will replace old_text.",
    )


class EditFileTool(BaseTool):
    name = "edit_file"
    description = (
        "Replace an exact block of text inside an existing file in the workspace. "
        "Include enough surrounding context in old_text so it matches only once."
    )
    args_schema = EditFileArgs

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def execute(self, file_path: str, old_text: str, new_text: str) -> str:
        current_dir = self.sandbox.get_cwd()
        resolved_path = os.path.normpath(os.path.join(current_dir, file_path))

        if not is_within_workspace(resolved_path, self.workspace_root):
            return f"Security Error: '{file_path}' is outside the allowed workspace."

        if not os.path.exists(resolved_path):
            return f"Error: File '{file_path}' does not exist."

        with open(resolved_path, "r", encoding="utf-8") as f:
            content = f.read()

        count = content.count(old_text)
        if count == 0:
            return (
                f"Error: old_text not found in '{file_path}'. "
                "Read the file again to verify exact whitespace and indentation."
            )
        if count > 1:
            return (
                f"Error: old_text matched {count} times in '{file_path}'. "
                "Include more surrounding lines so it matches uniquely once."
            )

        updated = content.replace(old_text, new_text, 1)

        if resolved_path.endswith(".py"):
            try:
                ast.parse(updated)
            except SyntaxError as e:
                return f"Error: Edit rejected because it introduces a Python syntax error: {e}"

        approved, approval_msg = request_human_approval(
            "File Edit", f"Edit {resolved_path} (replace {len(old_text)} chars with {len(new_text)} chars)"
        )
        if not approved:
            return approval_msg

        with open(resolved_path, "w", encoding="utf-8") as f:
            f.write(updated)

        return f"Successfully edited {resolved_path}"

# Add to src/tools/file_system.py

class ReadFilesArgs(BaseModel):
    file_paths: list[str] = Field(
        ...,
        description="List of relative file paths inside the workspace to read in a single batch.",
    )


class ReadFilesTool(BaseTool):
    name = "read_files"
    description = (
        "Read the text contents of multiple files inside the workspace in a single call. "
        "Prefer this over reading files one by one."
    )
    args_schema = ReadFilesArgs

    def __init__(self, sandbox: PersistentBashSandbox, workspace_root: str):
        self.sandbox = sandbox
        self.workspace_root = workspace_root

    def execute(self, file_paths: list[str]) -> str:
        if not file_paths:
            return "Error: file_paths list cannot be empty."

        current_dir = self.sandbox.get_cwd()
        outputs = []

        for file_path in file_paths:
            resolved_path = os.path.normpath(os.path.join(current_dir, file_path))

            if not is_within_workspace(resolved_path, self.workspace_root):
                outputs.append(f"=== {file_path} ===\nSecurity Error: '{file_path}' is outside the allowed workspace.")
                continue

            if not os.path.exists(resolved_path):
                outputs.append(f"=== {file_path} ===\nError: File '{file_path}' does not exist.")
                continue

            if os.path.isdir(resolved_path):
                outputs.append(f"=== {file_path} ===\nError: '{file_path}' is a directory, not a file.")
                continue

            try:
                with open(resolved_path, "r", encoding="utf-8") as f:
                    content = f.read()
                outputs.append(f"=== {file_path} ===\n{content}")
            except Exception as e:
                outputs.append(f"=== {file_path} ===\nError reading '{file_path}': {e}")

        return "\n\n".join(outputs)
