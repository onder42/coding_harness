import shutil
import ast, subprocess
from pydantic import BaseModel, Field
from src.guardrails.security import ApprovalHandler, request_human_approval
from src.infrastructure.file_handler import FileHandler
from src.tools.base import BaseTool


class ReadFilesArgs(BaseModel):
    file_paths: list[str] = Field(
        ...,
        description="List of relative file paths inside the workspace to read (pass 1 or more paths).",
    )


class ReadFilesTool(BaseTool):
    name = "read_files"
    description = (
        "Read the text contents of one or more files inside the workspace in a single call."
    )
    args_schema = ReadFilesArgs
    MAX_BATCH_FILE_CHARS = 8000

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, file_paths: list[str]) -> str:
        if not file_paths:
            return "Error: file_paths list cannot be empty."

        single_file = len(file_paths) == 1
        outputs = []
        for file_path in file_paths:
            try:
                content = self.file_handler.read_file(file_path)
                if not single_file and len(content) > self.MAX_BATCH_FILE_CHARS:
                    omitted = len(content) - self.MAX_BATCH_FILE_CHARS
                    content = (
                        f"{content[:self.MAX_BATCH_FILE_CHARS]}\n"
                        f"... [TRUNCATED IN BATCH: {omitted} chars omitted. "
                        f"Call read_files(['{file_path}']) if you need the full file]"
                    )
                outputs.append(f"=== {file_path} ===\n{content}")
            except Exception as e:
                outputs.append(f"=== {file_path} ===\n{e}")
        return "\n\n".join(outputs)


class WriteFileArgs(BaseModel):
    file_path: str = Field(..., description="Path where the file should be written.")
    content: str = Field(..., description="Full text content to write into the file.")


class WriteFileTool(BaseTool):
    name = "write_file"
    description = "Create or overwrite a file with new content inside the workspace."
    args_schema = WriteFileArgs

    def __init__(
        self,
        file_handler: FileHandler,
        approval_handler: ApprovalHandler = request_human_approval,
    ):
        self.file_handler = file_handler
        self.approval_handler = approval_handler

    def execute(self, file_path: str, content: str) -> str:
        try:
            resolved_path = self.file_handler.resolve_path(file_path)
        except PermissionError as e:
            return str(e)

        approved, approval_msg = self.approval_handler(
            "File Write", f"Write {len(content)} chars to {resolved_path}"
        )
        if not approved:
            return approval_msg

        written_path = self.file_handler.write_file(file_path, content)
        return f"Successfully wrote to {written_path}"


class ListFilesArgs(BaseModel):
    sub_dir: str = Field(
        default=".",
        description="Relative directory path inside the workspace to list (defaults to '.').",
    )


class ListFilesTool(BaseTool):
    name = "list_files"
    description = (
        "Recursively list ALL files across the entire workspace in one call. "
        "You only need to call this once per task."
    )
    args_schema = ListFilesArgs

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, sub_dir: str = ".") -> str:
        try:
            paths = self.file_handler.list_files(sub_dir)
            return "\n".join(paths) if paths else "(empty workspace)"
        except (PermissionError, NotADirectoryError) as e:
            return str(e)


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

    def __init__(
        self,
        file_handler: FileHandler,
        approval_handler: ApprovalHandler = request_human_approval,
    ):
        self.file_handler = file_handler
        self.approval_handler = approval_handler

    def execute(self, file_path: str, old_text: str, new_text: str) -> str:
        try:
            resolved_path = self.file_handler.resolve_path(file_path)
            content = self.file_handler.read_file(file_path)
        except (PermissionError, FileNotFoundError, IsADirectoryError) as e:
            return str(e)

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

        approved, approval_msg = self.approval_handler(
            "File Edit",
            f"Edit {resolved_path} (replace {len(old_text)} chars with {len(new_text)} chars)",
        )
        if not approved:
            return approval_msg

        written_path = self.file_handler.write_file(file_path, updated)
        return f"Successfully edited {written_path}"


class SearchFilesArgs(BaseModel):
    query: str = Field(..., description="Exact text or regex pattern to search for across workspace files.")
    sub_dir: str = Field(default=".", description="Optional subdirectory inside the workspace to search.")

class SearchFilesTool(BaseTool):
    name = "search_files"
    description = "Search for a text or regex pattern across files in the workspace and return matching file paths and line numbers."
    args_schema = SearchFilesArgs
    MAX_MATCHES = 50

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, query: str, sub_dir: str = ".") -> str:
        if not query.strip():
            return "Error: Search query cannot be empty."
        try:
            target_dir = self.file_handler.resolve_path(sub_dir)
        except PermissionError as e:
            return str(e)

        if shutil.which("rg"):
            cmd = [
                "rg", "--line-number", "--no-heading", "--smart-case",
                "--max-count", "10",
                "--glob", "!.git/*", "--glob", "!venv/*", "--glob", "!.venv/*",
                "--glob", "!__pycache__/*", "--glob", "!node_modules/*",
                query, target_dir,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            lines = res.stdout.strip().splitlines()
        else:
            lines = []
            for rel_path in self.file_handler.list_files(sub_dir):
                content = self.file_handler.read_file(rel_path)
                for idx, line in enumerate(content.splitlines(), 1):
                    if query in line:
                        lines.append(f"{rel_path}:{idx}:{line.strip()}")

        if not lines:
            return f"No matches found for '{query}'."
        if len(lines) > self.MAX_MATCHES:
            return "\n".join(lines[:self.MAX_MATCHES]) + f"\n... ({len(lines) - self.MAX_MATCHES} more matches omitted)"
        return "\n".join(lines)
