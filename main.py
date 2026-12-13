# main.py
import os
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from src.agent.agent_state import AgentState
from src.agent.graph import AgentHarness
from src.tools.base import BaseTool
from src.tools.file_system import (
    ListFilesTool,
    ReadFileTool,
    ReadFilesTool,
    WriteFileTool,
    EditFileTool,
)
from src.infrastructure.terminal_sandbox import PersistentBashSandbox
from src.tools.terminal import BashTool
from src.infrastructure.file_handler import FileHandler

load_dotenv()

workspace_root = "/home/chris/Desktop/project_scanner_v01"

SYSTEM_PROMPT = (
    f"You are a focused local coding worker. Your tools are ALREADY rooted inside `{workspace_root}`—do not run `pwd` or `cd` into `{workspace_root}`. "
    "Use ONLY relative paths from your current directory (e.g., `src/app.py`). "
    "When modifying existing code: (1) call `list_files` once first, (2) call `read_files` once with ALL relevant file paths at the same time instead of reading one by one, and (3) edit the target files using `edit_file`. "
    "Directory changes (`cd`) persist across turns. "
    "Use `venv/bin/python -m pytest` to run tests and `venv/bin/python` if a virtual environment is needed. "
    "When finished, stop calling tools and write a brief 2-sentence summary of what you built or verified."
)

if __name__ == "__main__":
    # 1. Scope Lockdown: Enforce a dedicated sandbox folder
    os.makedirs(workspace_root, exist_ok=True)

    # 2. Initialize Shared Sandbox & Tools
    sandbox = PersistentBashSandbox(initial_dir=workspace_root)
    file_handler = FileHandler(sandbox, workspace_root)

    active_tools: list[BaseTool] = [
        BashTool(sandbox),
        ListFilesTool(file_handler),
        ReadFileTool(file_handler),
        ReadFilesTool(file_handler),
        WriteFileTool(file_handler),
        EditFileTool(file_handler),
    ]

    base_llm = ChatGoogleGenerativeAI(
        model="gemini-3.5-flash-lite",
        temperature=0,
        timeout=120,
        max_retries=2,
    )

    harness = AgentHarness(
        llm=base_llm,
        tools=active_tools,
        system_prompt=SYSTEM_PROMPT,
        max_turns=25,
    )

    session_state = AgentState()

    try:
        while True:
            user_prompt = input(
                "\nEnter Prompt (or 'q' to quit, 'reset' to clear task history): "
            ).strip()
            if not user_prompt:
                continue
            if user_prompt.lower() in {"q", "quit", "end"}:
                break
            if user_prompt.lower() == "reset":
                session_state = AgentState()
                print("[Harness] Session task history cleared.")
                continue

            session_state.add_message(HumanMessage(content=user_prompt))
            harness.run(session_state)
            session_state.archive_current_task()
    except KeyboardInterrupt:
        print("\n[Harness] Interrupted by user.")
    finally:
        sandbox.close()
        print("\n[Harness] Background shell terminated cleanly.")
