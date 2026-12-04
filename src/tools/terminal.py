from pydantic import BaseModel, Field
from src.guardrails.security import check_command_safety, request_human_approval
from src.infrastructure.terminal_sandbox import PersistentBashSandbox
from src.tools.base import BaseTool


class BashArgs(BaseModel):
    command: str = Field(..., description="The bash shell command to execute.")


class BashTool(BaseTool):
    name = "run_bash"
    description = "Run a bash command in the persistent background shell."
    args_schema = BashArgs

    def __init__(self, sandbox: PersistentBashSandbox):
        self.sandbox = sandbox

    def execute(self, command: str) -> str:
        is_safe, safety_msg = check_command_safety(command)
        if not is_safe:
            print(f"\n[SECURITY BLOCK] {safety_msg}")
            return safety_msg

        approved, approval_msg = request_human_approval("Terminal Access", command)
        if not approved:
            return approval_msg

        print("🚀 Executing command...")
        return self.sandbox.execute_command(command)
