# src/agent/context_compiler.py
import copy
import re
from typing import Dict, List, Set
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from src.agent.agent_state import AgentState


class ContextCompiler:
    """Compiles raw AgentState into a high-signal, token-efficient message list for the LLM."""

    def __init__(
        self,
        system_prompt: str,
        keep_recent_bash: int = 2,
        stale_turn_window: int = 3,
        max_old_bash_cmd_chars: int = 300,
    ):
        self.system_prompt = system_prompt
        self.keep_recent_bash = keep_recent_bash
        self.stale_turn_window = stale_turn_window
        self.max_old_bash_cmd_chars = max_old_bash_cmd_chars

    def _build_system_message(self, state: AgentState) -> SystemMessage:
        if not state.completed_tasks:
            return SystemMessage(content=self.system_prompt)

        history_lines = [
            self.system_prompt,
            "\n\n=== COMPLETED PREVIOUS TASKS IN THIS SESSION ===",
            "Use this context so you do not redo completed work. Focus on the active user request below.",
        ]
        for idx, task in enumerate(state.completed_tasks, start=1):
            files_str = ", ".join(task.files_touched) if task.files_touched else "none"
            cmds_str = "; ".join(task.commands_run[-3:]) if task.commands_run else "none"
            history_lines.append(
                f"\n[Past Task {idx}] Request: {task.prompt}\n"
                f"  - Files touched: {files_str}\n"
                f"  - Recent commands: {cmds_str}\n"
                f"  - Outcome: {task.summary}"
            )
        return SystemMessage(content="\n".join(history_lines))

    @staticmethod
    def _strip_superseded_batch_sections(content: str, superseded_paths: Set[str]) -> str:
        """Removes superseded '=== path ===' blocks from a read_files batch while keeping active files."""
        parts = re.split(r"(?=^=== .+ ===\n)", content, flags=re.MULTILINE)
        kept_parts: List[str] = []

        for part in parts:
            if not part.strip():
                continue
            header_match = re.match(r"^=== (.+?) ===\n", part)
            if header_match:
                path = header_match.group(1)
                if path in superseded_paths:
                    kept_parts.append(
                        f"=== {path} ===\n[Context Note: Superseded by a newer read/write of '{path}']"
                    )
                    continue
            kept_parts.append(part.rstrip("\n"))

        return "\n\n".join(kept_parts)

    def _compact_ai_message(
        self,
        msg: AIMessage,
        idx: int,
        is_stale: bool,
        latest_write_by_path: Dict[str, int],
    ) -> AIMessage:
        """Compacts superseded write_file payloads and oversized stale run_bash scripts without mutating state."""
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls:
            return msg

        needs_copy = False
        for tc in tool_calls:
            name = tc.get("name")
            args = tc.get("args", {})
            if name == "write_file":
                path = args.get("file_path", "")
                content = args.get("content", "")
                if (
                    isinstance(path, str)
                    and isinstance(content, str)
                    and latest_write_by_path.get(path, idx) > idx
                ):
                    needs_copy = True
                    break
            elif is_stale and name == "run_bash":
                cmd = args.get("command", "")
                if isinstance(cmd, str) and len(cmd) > self.max_old_bash_cmd_chars:
                    needs_copy = True
                    break

        if not needs_copy:
            return msg

        cloned = copy.deepcopy(msg)
        for tc in cloned.tool_calls:
            name = tc.get("name")
            args = tc.get("args", {})
            if name == "write_file":
                path = args.get("file_path", "")
                content = args.get("content", "")
                if (
                    isinstance(path, str)
                    and isinstance(content, str)
                    and latest_write_by_path.get(path, idx) > idx
                ):
                    args["content"] = (
                        f"[Superseded by newer write_file to '{path}' ({len(content)} chars omitted)]"
                    )
            elif is_stale and name == "run_bash":
                cmd = args.get("command", "")
                if isinstance(cmd, str) and len(cmd) > self.max_old_bash_cmd_chars:
                    omitted = len(cmd) - self.max_old_bash_cmd_chars
                    args["command"] = (
                        f"{cmd[:self.max_old_bash_cmd_chars]}... [{omitted} chars compacted]"
                    )
        return cloned

    def compile(self, state: AgentState) -> List[BaseMessage]:
        compiled: List[BaseMessage] = [self._build_system_message(state)]
        active_messages = [m for m in state.messages if not isinstance(m, SystemMessage)]

        # Pass 1: Track latest full-content read/write per file path and latest write_file AIMessage index
        latest_full_read_by_path: Dict[str, int] = {}
        latest_write_by_path: Dict[str, int] = {}
        bash_indices: List[int] = []
        ai_indices: List[int] = []

        for idx, msg in enumerate(active_messages):
            if isinstance(msg, AIMessage):
                ai_indices.append(idx)
                for tc in getattr(msg, "tool_calls", None) or []:
                    if tc.get("name") == "write_file":
                        path = tc.get("args", {}).get("file_path")
                        if isinstance(path, str) and path:
                            latest_write_by_path[path] = idx
            elif isinstance(msg, ToolMessage):
                meta = msg.additional_kwargs or {}
                if msg.name in {"read_files", "write_file"}:
                    for path in meta.get("target_paths", []):
                        latest_full_read_by_path[path] = idx
                elif msg.name == "run_bash":
                    bash_indices.append(idx)

        recent_bash_cutoff = (
            bash_indices[-self.keep_recent_bash]
            if len(bash_indices) > self.keep_recent_bash
            else 0
        )
        stale_ai_cutoff = (
            ai_indices[-self.stale_turn_window]
            if len(ai_indices) > self.stale_turn_window
            else 0
        )

        # Pass 2: Assemble high-signal message list
        for idx, msg in enumerate(active_messages):
            if isinstance(msg, AIMessage):
                compiled.append(
                    self._compact_ai_message(
                        msg=msg,
                        idx=idx,
                        is_stale=idx < stale_ai_cutoff,
                        latest_write_by_path=latest_write_by_path,
                    )
                )
                continue

            if not isinstance(msg, ToolMessage):
                compiled.append(msg)
                continue

            meta = msg.additional_kwargs or {}
            paths: List[str] = meta.get("target_paths", [])
            receipt: str = meta.get("semantic_receipt", "")

            # 1. File reads/writes: Keep full content unless superseded by a newer read/write
            if msg.name in {"read_files", "write_file"} and paths:  # <--- Removed "read_file" here
                superseded = {
                    p for p in paths if latest_full_read_by_path.get(p, idx) > idx
                }
                if not superseded:
                    compiled.append(msg)
                elif msg.name == "read_files":
                    stripped = self._strip_superseded_batch_sections(
                        str(msg.content), superseded
                    )
                    compiled.append(
                        ToolMessage(
                            name=msg.name,
                            tool_call_id=msg.tool_call_id,
                            content=stripped,
                        )
                    )
                else:
                    target = paths[0]
                    compiled.append(
                        ToolMessage(
                            name=msg.name,
                            tool_call_id=msg.tool_call_id,
                            content=f"[Context Note: Superseded by a newer read/write of '{target}']",
                        )
                    )
                continue

            # 2. edit_file confirmations: Always keep (already tiny, ~80-190 chars)
            if msg.name == "edit_file":
                compiled.append(msg)
                continue

            # 3. run_bash: Keep last N full outputs; collapse older ones into semantic receipts
            if msg.name == "run_bash":
                if idx >= recent_bash_cutoff:
                    compiled.append(msg)
                else:
                    compiled.append(
                        ToolMessage(
                            name=msg.name,
                            tool_call_id=msg.tool_call_id,
                            content=receipt if receipt else str(msg.content)[:300],
                        )
                    )
                continue

            # 4. list_files (and any other tools): Compact once outside stale_turn_window
            if idx < stale_ai_cutoff and receipt:
                compiled.append(
                    ToolMessage(
                        name=msg.name,
                        tool_call_id=msg.tool_call_id,
                        content=receipt,
                    )
                )
            else:
                compiled.append(msg)

        return compiled
