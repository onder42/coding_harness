# Local Coding Agent Harness

A modular, sandboxed ReAct execution framework built from scratch in Python using LangChain and `BaseChatModel` (supporting cloud models like Google Gemini and local models via `ChatOllama`). It gives an LLM controlled, workspace-locked access to a persistent bash shell and batch file system tools—protected by layered security guardrails, static AST syntax checks, human-in-the-loop approval gates, structured telemetry, and state-aware context compilation.

---

## Architecture Overview

The harness enforces a strict separation between **LLM-facing tool adapters** and **OS/subprocess infrastructure**:

```text
coding_harness/
├── main.py                              # CLI REPL entrypoint, session state loop, & system prompt
├── app_logging/
│   └── logger.py                        # Root-anchored WatchedFileHandler setup (app.log & errors.log)
├── src/
│   ├── agent/
│   │   ├── agent_state.py               # Active message state & cross-task handover archiving (TaskRecord)
│   │   ├── context_compiler.py          # State-aware context pruning, superseding, & semantic receipts
│   │   └── graph.py                     # Explicit think -> route -> act loop, retries, & telemetry
│   ├── guardrails/
│   │   └── security.py                  # Symlink-safe workspace bounds, token blocks, & HITL prompts
│   ├── infrastructure/
│   │   ├── file_handler.py              # Sandboxed disk I/O and deterministic directory traversal
│   │   └── terminal_sandbox.py          # Persistent unbuffered bash subprocess & sentinel parser
│   └── tools/
│       ├── base.py                      # Abstract BaseTool with Pydantic validation & JSON Schema export
│       ├── file_system.py               # list_files, read_file, read_files, write_file, edit_file
│       └── terminal.py                  # BashTool adapter wrapping PersistentBashSandbox
└── test/                                # Automated pytest suite for security, sandbox, & file I/O
```

### Core Design Principles

* **Tools vs. Infrastructure Separation:** `src/infrastructure/` (`FileHandler`, `PersistentBashSandbox`) manages raw file descriptors, binary pipes, `selectors`, and working directory state. `src/tools/` (`BaseTool` subclasses) handles Pydantic schema validation, domain checks (such as `ast.parse` on `.py` edits), and terminal approval prompts via composition.
* **Model-Agnostic Execution:** Tools export standard JSON Schema dictionaries via `BaseTool.to_json_schema()` bound against LangChain's `BaseChatModel`, allowing seamless switching between cloud APIs and local Ollama models without modifying tool logic.
* **Layered Defense-in-Depth:** Every file operation is verified with `os.path.realpath` + `os.path.commonpath`, shell commands are screened against `FORBIDDEN_TOKENS`, Python edits undergo `ast.parse()` before touching disk, and mutating actions require explicit `(y/N)` terminal confirmation with rejection feedback routed back to the model.

---

## Recent Engineering Improvements

### 1. Security & Sandbox Hardening

* **Symlink-Safe Workspace Lockdown (`src/guardrails/security.py`):** Switched `is_within_workspace()` from `os.path.abspath` to `os.path.realpath` so symbolic links inside the workspace pointing to external paths cannot bypass `os.path.commonpath`.
* **Shell Quoting Hardening (`src/infrastructure/terminal_sandbox.py`):** Wrapped directory and sentinel arguments in `_raw_cd()` with `shlex.quote()` to prevent path-splitting or quoting edge cases.
* **Unbuffered Subprocess I/O (`src/infrastructure/terminal_sandbox.py`):** Configured `PersistentBashSandbox` with `bufsize=0` binary pipes and explicit UTF-8 helpers (`_send`, `_readline`) alongside `selectors` to prevent buffering deadlocks.

### 2. State-Aware Context Compilation & Token Optimization

Rather than using a naive "keep last N messages" reducer—which drops active files mid-task and causes duplicate read loops—the harness compiles a high-signal prompt on every turn while keeping `state.messages` intact as an audit log:

* **Per-File Batch Budgeting (`src/tools/file_system.py`):** Added `MAX_BATCH_FILE_CHARS = 8000` inside `ReadFilesTool` (paired with a `50,000`-character global output ceiling in `graph.py`) so large files in a multi-file `read_files` call never truncate trailing files in the batch.
* **Per-File Superseding (`src/agent/context_compiler.py`):** Tracks `target_paths` per `ToolMessage` (including individual `=== path ===` blocks inside `read_files`). Full file contents stay pinned in context throughout the task unless superseded by a newer `read_file`, `read_files`, or `write_file` on that exact path, while `edit_file` diffs layer cleanly on top.
* **Rolling `run_bash` & Script Compaction (`src/agent/context_compiler.py`):** Retains only the most recent `2` `run_bash` outputs in full, collapsing older test/shell outputs into concise semantic receipts (`[Turn N Receipt: run_bash(...) -> OK/ERROR]`) and compacting oversized inline scripts (`>300` chars) on stale `AIMessage` turns.
* **Cross-Task Session Handover (`src/agent/agent_state.py` & `main.py`):** Added `TaskRecord` and `session_state.archive_current_task()` so completed prompts roll up into a structured `[COMPLETED PREVIOUS TASKS]` summary block in the system prompt without carrying raw tool logs across tasks (with a `reset` REPL command to clear history).

### 3. Structured Telemetry & Resilient Logging

* **Root-Anchored `WatchedFileHandler` (`app_logging/logger.py`):** Anchored `data/logs/` to the project root via `Path(__file__).resolve().parents[1]` and upgraded file handlers to `WatchedFileHandler` so logs are automatically recreated if deleted or rotated during testing.
* **Compact Log Formatting (`src/agent/graph.py`):** Added `_format_log_args()` to truncate oversized `write_file` and `edit_file` string payloads in `app.log` and `errors.log`, and logged per-turn `ContextCompiled` metrics (`RawChars -> CompiledChars`).
* **Model-Agnostic Retry Handling (`src/agent/graph.py`):** Generalized transient backoff (`429`, `503`, `504`, `UNAVAILABLE`, `DEADLINE_EXCEEDED`) and error messages across cloud and local backends.

---

## Verified Benchmark Results

Validated against an external multi-module RAG and memory codebase (`agent_workspace`):

* **Multi-File Refactoring + Test Generation:** Executed a 7-turn `SQLiteConnectionManager` extraction across `vector_store.py` and `memory_store.py` followed by a 5-turn `pytest` unit test suite creation (`test_sqlite_connection.py`) in **12 total tool turns** with zero duplicate file reads.
* **Token Reduction:** Reduced input token consumption from **~115,000 tokens for a single task** down to **72,919 input tokens across two complete multi-file tasks combined** (~36%+ per-task reduction).

---

## Quick Start

1. **Activate virtual environment & install dependencies:**
   ```bash
   source venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Configure environment variables:**
   Create a `.env` file in the harness root with your model credentials (e.g., `GOOGLE_API_KEY`).
3. **Run the interactive coding harness:**
   ```bash
   python main.py
   ```
   * Enter a coding task at the prompt (`q` to quit, `reset` to clear cross-task session memory).
   * Inspect live execution telemetry in `data/logs/app.log` and `data/logs/errors.log`.
4. **Run the harness unit test suite:**
   ```bash
   python -m pytest -v
   ```

---

## Roadmap

* **Phase 2 — Secret & `.env` Isolation (Next):** Infrastructure-level blocklist for `.env` / key files in `FileHandler`, scrubbed subprocess environment allowlisting in `PersistentBashSandbox`, and runtime secret redaction (`[REDACTED_SECRET]`) in `execute_tools_node`.
* **Complete Tool & Loop Test Coverage:** Add `test/test_file_tools.py` and `test/test_agent_harness.py` with mocked `BaseChatModel` and approval gates.
* **Read-Only `SearchTextTool`:** Add workspace-wide text/symbol search in `FileHandler` (skipping `.git`, `venv`, and `__pycache__`) to avoid `run_bash` `grep` prompts.
* **CLI Provider Toggle:** Add flags in `main.py` to switch cleanly between cloud Gemini models and local `ChatOllama` (`num_ctx=32768`) with tuned truncation thresholds.
