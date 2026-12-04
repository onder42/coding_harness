# Local Coding Agent Harness

A modular, sandboxed ReAct coding agent harness built with LangChain and Google Gemini. It gives an LLM controlled access to a persistent bash session and workspace file tools, backed by path-containment guardrails, AST syntax verification, and human-in-the-loop approval gates.

## Features

- **Custom ReAct Execution Loop (`AgentHarness`):** Manages multi-turn reasoning (`think -> route -> act`), transient API error retries (`429`, `503`, `504`), turn caps, and tool output truncation to prevent context overflow.
- **model-agnostic—switching** between Gemini and local Qwen models is literally a two-line swap in main.py whenever you want to experiment or run offline. 
- **Persistent Bash Sandbox (`PersistentBashSandbox`):** Runs a stateful background shell locked to a designated `workspace_root` directory with command timeouts, exit-code capture, and automatic recovery if a command attempts to navigate outside the sandbox.
- **Token-Efficient File System Tools:**
  - `list_files`: Recursively maps the workspace in a single call while ignoring virtual environments and cache folders.
  - `read_files` / `read_file`: Supports batch reading multiple files in one turn to minimize discovery loops.
  - `edit_file`: Performs targeted block replacements with uniqueness checks and `ast.parse` validation on `.py` files before writing.
  - `write_file`: Creates or overwrites files inside the workspace.
- **Layered Security Guardrails:**
  - **Path Lockdown:** Verifies all file operations resolve inside `workspace_root` via `os.path.commonpath`.
  - **Command Filtering:** Blocks destructive shell patterns (`FORBIDDEN_TOKENS`) before execution.
  - **Human-in-the-Loop Gates:** Prompts for explicit terminal approval (`y/N`) before executing bash commands, file writes, or file edits, allowing rejection feedback to be passed back to the model.
- **Structured Logging:** Separates general activity logs (`data/logs/app.log`) and error logs (`data/logs/errors.log`) alongside console output.

## Project Structure

```text
coding_harness/
├── main.py                     # Entry point, system prompt, and interactive CLI loop
├── app_logging/
│   └── logger.py               # Application and error logging configuration
├── data/
│   └── logs/                   # Runtime log files (app.log, errors.log)
└── src/
    ├── agent/
    │   ├── agent_state.py      # Dataclass tracking message history and turn counts
    │   └── graph.py            # AgentHarness ReAct loop, routing, and retry logic
    ├── guardrails/
    │   └── security.py         # Workspace boundary checks, command blocklist, approval prompts
    └── tools/
        ├── base.py             # Abstract BaseTool with Pydantic schema validation
        ├── file_system.py      # list_files, read_file, read_files, write_file, edit_file
        └── terminal.py         # PersistentBashSandbox and run_bash tool
```




4. **Verify workspace path:**
   By default, `main.py` locks agent operations to:
   ```python
   workspace_root = "path/to/agent_workspace"
   ```
   Update `workspace_root` in `main.py` if you want the agent to operate in a different directory.

## Usage

Run the interactive harness from the repository root:

```bash
python main.py
```

Enter a coding task at the prompt (or `q` / `quit` / `end` to exit):

```text
Enter Prompt (or 'q' to quit): Add unit tests for the calculator module in tests/test_calc.py
```

Whenever the agent attempts to run a shell command, create a file, or edit existing code, the harness will pause and display the action details for your approval:

```text
==================================================
AGENT REQUESTING FILE EDIT
DETAILS: Edit /home/chris/Desktop/agent_workspace/src/calc.py (replace 42 chars with 68 chars)
==================================================
Approve execution? (y/N):
```

If you deny an action, you can optionally enter a reason that gets returned to the agent so it can adjust its approach.

## Planned Roadmap

- [ ] Extract file I/O into an injected `WorkspaceFileHandler` service for cleaner composition and testing
- [ ] Log tool executions and compact older tool outputs in `AgentState` using a sliding context window
- [ ] Add `pytest` unit and integration tests for `PersistentBashSandbox`, security guardrails, and file tools
