# src/agent/agent_state.py
from dataclasses import dataclass, field
from typing import List
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage


@dataclass
class TaskRecord:
    prompt: str
    summary: str
    files_touched: List[str] = field(default_factory=list)
    commands_run: List[str] = field(default_factory=list)


@dataclass
class AgentState:
    messages: List[BaseMessage] = field(default_factory=list)
    completed_tasks: List[TaskRecord] = field(default_factory=list)
    turns: int = 0

    def add_message(self, message: BaseMessage) -> None:
        self.messages.append(message)

    def archive_current_task(self) -> None:
        """Summarizes the active prompt's trajectory into completed_tasks and resets active turns."""
        if not self.messages:
            return

        user_prompt = ""
        final_summary = ""
        files_touched: List[str] = []
        commands_run: List[str] = []

        for msg in self.messages:
            if isinstance(msg, HumanMessage) and not user_prompt:
                user_prompt = str(msg.content)
            elif isinstance(msg, AIMessage) and not getattr(msg, "tool_calls", None):
                final_summary = str(msg.content)
            elif isinstance(msg, ToolMessage):
                meta = msg.additional_kwargs or {}
                for path in meta.get("target_paths", []):
                    if path not in files_touched:
                        files_touched.append(path)
                if meta.get("command"):
                    commands_run.append(meta["command"])

        if user_prompt:
            self.completed_tasks.append(
                TaskRecord(
                    prompt=user_prompt,
                    summary=final_summary or "(Task stopped before final summary)",
                    files_touched=files_touched,
                    commands_run=commands_run,
                )
            )

        self.messages.clear()
        self.turns = 0
