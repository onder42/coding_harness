# src/agent/graph.py
import os
import time
from typing import Dict, List
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import ToolMessage

from app_logging.logger import app_logger, error_logger
from src.agent.agent_state import AgentState
from src.agent.context_compiler import ContextCompiler
from src.guardrails.security import collect_protected_secrets, redact_secrets
from src.tools.base import BaseTool

RETRY_CODES = ("503", "504", "429", "UNAVAILABLE", "DEADLINE_EXCEEDED")


class AgentHarness:
    def __init__(
        self,
        llm: BaseChatModel,
        tools: List[BaseTool],
        system_prompt: str,
        max_turns: int = 15,
        max_tool_output_chars: int = 50000,
        keep_recent_bash: int = 2,
        workspace_root: str | None = None,
    ):
        self.tools_registry: Dict[str, BaseTool] = {tool.name: tool for tool in tools}
        tools_schema = [tool.to_json_schema() for tool in tools]

        self.llm = llm.bind_tools(tools_schema)
        self.system_prompt = system_prompt
        self.max_turns = max_turns
        self.max_tool_output_chars = max_tool_output_chars
        self.compiler = ContextCompiler(
            system_prompt=system_prompt,
            keep_recent_bash=keep_recent_bash,
        )

        env_candidates = [".env"]
        if workspace_root:
            env_candidates.append(os.path.join(workspace_root, ".env"))
        self.protected_secrets = collect_protected_secrets(env_candidates)

    @staticmethod
    def _format_log_args(arguments: dict, max_val_len: int = 120) -> dict:
        """Truncates oversized string arguments so telemetry logs stay compact."""
        sanitized = {}
        for k, v in arguments.items():
            if isinstance(v, str) and len(v) > max_val_len:
                sanitized[k] = f"{v[:max_val_len]}... [+{len(v) - max_val_len} chars]"
            else:
                sanitized[k] = v
        return sanitized

    @staticmethod
    def _extract_context_metadata(
        turn: int, function_name: str, arguments: dict, result_str: str, status: str
    ) -> dict:
        """Builds structured metadata for file superseding, semantic receipts, and task archiving."""
        target_paths: List[str] = []
        if "file_path" in arguments and isinstance(arguments["file_path"], str):
            target_paths.append(arguments["file_path"])
        elif "file_paths" in arguments and isinstance(arguments["file_paths"], list):
            target_paths.extend(str(p) for p in arguments["file_paths"])

        command = arguments.get("command", "") if function_name == "run_bash" else ""

        if function_name == "run_bash":
            lines = result_str.splitlines()
            tail = "\n".join(lines[-8:]) if lines else "(no output)"
            first_line = lines[0] if lines else ""
            exit_tag = f" ({first_line})" if first_line.startswith("[Exit Code:") else ""
            receipt = (
                f"[Turn {turn} Receipt: run_bash({command!r}) -> {status}{exit_tag}, {len(result_str)} chars]\n"
                f"Tail output:\n{tail}"
            )
        elif function_name == "list_files":
            file_count = len(result_str.splitlines()) if result_str != "(empty workspace)" else 0
            receipt = (
                f"[Turn {turn} Receipt: list_files({arguments.get('sub_dir', '.')!r}) -> "
                f"{file_count} files listed]"
            )
        elif target_paths:
            receipt = f"[Turn {turn} Receipt: {function_name}({target_paths}) -> {status}]"
        else:
            receipt = f"[Turn {turn} Receipt: {function_name} -> {status} ({len(result_str)} chars)]"

        return {
            "target_paths": target_paths,
            "command": command,
            "semantic_receipt": receipt,
        }

    def agent_think_node(self, state: AgentState) -> AgentState:
        print(f"\n--- [NODE] Agent Thinking (Turn {state.turns + 1}) ---")

        compiled_messages = self.compiler.compile(state)
        raw_chars = sum(len(str(m.content)) for m in state.messages)
        compiled_chars = sum(len(str(m.content)) for m in compiled_messages)
        app_logger.info(
            f"Turn {state.turns + 1} | ContextCompiled | "
            f"Messages: {len(compiled_messages)} | RawChars: {raw_chars} -> CompiledChars: {compiled_chars}"
        )

        for attempt in range(5):
            try:
                response = self.llm.invoke(compiled_messages)
                state.add_message(response)
                state.turns += 1
                return state
            except Exception as e:
                if any(code in str(e) for code in RETRY_CODES):
                    wait = 3 * (attempt + 1)
                    print(
                        f"[Harness] Transient API error (attempt {attempt + 1}/5). Retrying in {wait}s..."
                    )
                    time.sleep(wait)
                else:
                    raise

        raise RuntimeError("LLM API remained unavailable after 5 retries.")

    def execute_tools_node(self, state: AgentState) -> AgentState:
        """Node: Executes requested tools, logs telemetry, redacts secrets, and appends ToolMessage observations."""
        print("--- [NODE] Harness Executing Tools ---")

        last_message = state.messages[-1]
        tool_calls = getattr(last_message, "tool_calls", [])

        for tool_call in tool_calls:
            function_name = tool_call["name"]
            arguments = tool_call["args"]
            tool_call_id = tool_call["id"]

            safe_args = self._format_log_args(arguments)
            print(f"[Harness Intercept] Invoking '{function_name}' with: {safe_args}")
            start_time = time.perf_counter()

            if function_name in self.tools_registry:
                try:
                    result = self.tools_registry[function_name].validate_and_execute(
                        **arguments
                    )
                except Exception as e:
                    result = f"Error: Unexpected exception in '{function_name}': {e}"
                    error_logger.exception(
                        f"Tool '{function_name}' crashed with args={safe_args}"
                    )
            else:
                result = f"Error: Tool '{function_name}' is not registered."

            elapsed_ms = (time.perf_counter() - start_time) * 1000
            result_str = redact_secrets(str(result), self.protected_secrets)

            is_error = result_str.startswith(
                ("Error:", "Security Error:", "Argument Validation Error", "[Exit Code:")
            )
            status = "ERROR" if is_error else "OK"

            log_entry = (
                f"Turn {state.turns} | Tool: {function_name} | Status: {status} | "
                f"Duration: {elapsed_ms:.1f}ms | Args: {safe_args} | OutputChars: {len(result_str)}"
            )
            app_logger.info(log_entry)

            if is_error:
                first_line = result_str.splitlines()[0] if result_str else "Unknown error"
                error_logger.error(f"{log_entry} | Detail: {first_line}")

            if len(result_str) > self.max_tool_output_chars:
                result_str = (
                    result_str[:16000] + "\n... [TRUNCATED BY HARNESS SAFETY LAYER]"
                )

            context_meta = self._extract_context_metadata(
                turn=state.turns,
                function_name=function_name,
                arguments=arguments,
                result_str=result_str,
                status=status,
            )

            observation_msg = ToolMessage(
                name=function_name,
                content=result_str,
                tool_call_id=tool_call_id,
                additional_kwargs=context_meta,
            )
            state.add_message(observation_msg)

        return state

    def conditional_router(self, state: AgentState) -> str:
        """Router: Evaluates message objects to route execution paths dynamically."""
        last_message = state.messages[-1]

        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            print("-> Router Decision: Tool calls detected. Routing to ACT.")
            return "call_tools"

        print("-> Router Decision: Final execution target achieved. Routing to END.")
        return "end"

    def run(self, state: AgentState) -> AgentState:
        """Orchestrates structural ReAct sequences using the injected state."""
        for _ in range(self.max_turns):
            state = self.agent_think_node(state)
            print(state.messages[-1])

            compiled = self.compiler.compile(state)
            with open("state.txt", "a", encoding="utf-8") as f:
                f.write(f"=== Turn {state.turns} (raw: {len(state.messages)} -> compiled: {len(compiled)}) ===\n")
                for m in compiled:
                    f.write(f"{m}\n")

                completed = f"\ncompleted task : {state.completed_tasks}\n"
                print(completed)
                f.write(f"{completed}\n")

            next_step = self.conditional_router(state)


            if next_step == "call_tools":
                state = self.execute_tools_node(state)
            elif next_step == "end":
                print("\n=================== FINAL HARNESS RESPONSE ===================")
                print(state.messages[-1].content)
                print("==============================================================")
                break
        else:
            print(
                f"\n[Harness Warning] Loop interrupted automatically. Safe turn cap limit reached ({self.max_turns})."
            )

        return state
