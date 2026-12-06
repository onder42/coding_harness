# src/agent/graph.py
from typing import Dict, List
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import SystemMessage, ToolMessage
import time

from app_logging.logger import app_logger, error_logger
from src.agent.agent_state import AgentState
from src.tools.base import BaseTool

RETRY_CODES = ("503", "504", "429", "UNAVAILABLE", "DEADLINE_EXCEEDED")


class AgentHarness:
    def __init__(
        self,
        llm: BaseChatModel,
        tools: List[BaseTool],
        system_prompt: str,
        max_turns: int = 15,
    ):
        self.tools_registry: Dict[str, BaseTool] = {tool.name: tool for tool in tools}
        tools_schema = [tool.to_json_schema() for tool in tools]

        # Bind schemas to the injected model instance
        self.llm = llm.bind_tools(tools_schema)
        self.system_prompt = system_prompt
        self.max_turns = max_turns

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

    def agent_think_node(self, state: AgentState) -> AgentState:
        print(f"\n--- [NODE] Agent Thinking (Turn {state.turns + 1}) ---")

        if not any(isinstance(m, SystemMessage) for m in state.messages):
            state.messages.insert(0, SystemMessage(content=self.system_prompt))

        for attempt in range(5):
            try:
                response = self.llm.invoke(state.messages)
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
        """Node: Executes requested tools, logs telemetry, and appends ToolMessage observations."""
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
            result_str = str(result)

            # Detect tool-level or shell-level failures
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

            # Context Pruning Guardrail (prevents context overflow on small local models)
            if len(result_str) > 25000:
                result_str = result_str[:8000] + "\n... [TRUNCATED BY HARNESS SAFETY LAYER]"

            observation_msg = ToolMessage(
                name=function_name,
                content=result_str,
                tool_call_id=tool_call_id,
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
            # Step A: Think (Agent Node)
            state = self.agent_think_node(state)
            print(f"\n{state.messages[-1]}")

            # Step B: Decide Route (Conditional Router)
            next_step = self.conditional_router(state)

            if next_step == "call_tools":
                # Step C: Act & Observe (Tool Execution Node)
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
