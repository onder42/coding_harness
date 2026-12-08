import ast
from pydantic import BaseModel, Field
from src.guardrails.security import request_human_approval
from src.infrastructure.file_handler import FileHandler
from src.tools.base import BaseTool


class ReadFileArgs(BaseModel):
    file_path: str = Field(..., description="Relative or absolute path to the file.")


class ReadFileTool(BaseTool):
    name = "read_file"
    description = "Read the text contents of a file inside the workspace."
    args_schema = ReadFileArgs

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, file_path: str) -> str:
        try:
            return self.file_handler.read_file(file_path)
        except (PermissionError, FileNotFoundError, IsADirectoryError) as e:
            return str(e)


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
    MAX_BATCH_FILE_CHARS = 8000

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, file_paths: list[str]) -> str:
        if not file_paths:
            return "Error: file_paths list cannot be empty."

        outputs = []
        for file_path in file_paths:
            try:
                content = self.file_handler.read_file(file_path)
                if len(content) > self.MAX_BATCH_FILE_CHARS:
                    omitted = len(content) - self.MAX_BATCH_FILE_CHARS
                    content = (
                        f"{content[:self.MAX_BATCH_FILE_CHARS]}\n"
                        f"... [TRUNCATED IN BATCH: {omitted} chars omitted. "
                        f"Call read_file('{file_path}') if you need the full file]"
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

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

    def execute(self, file_path: str, content: str) -> str:
        try:
            resolved_path = self.file_handler.resolve_path(file_path)
        except PermissionError as e:
            return str(e)

        approved, approval_msg = request_human_approval(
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

    def __init__(self, file_handler: FileHandler):
        self.file_handler = file_handler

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

        approved, approval_msg = request_human_approval(
            "File Edit",
            f"Edit {resolved_path} (replace {len(old_text)} chars with {len(new_text)} chars)",
        )
        if not approved:
            return approval_msg

        written_path = self.file_handler.write_file(file_path, updated)
        return f"Successfully edited {written_path}"
