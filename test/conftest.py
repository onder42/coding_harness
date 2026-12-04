import pytest
from src.infrastructure.file_handler import FileHandler
from src.infrastructure.terminal_sandbox import PersistentBashSandbox


@pytest.fixture
def sandbox(tmp_path):
    sb = PersistentBashSandbox(initial_dir=str(tmp_path), timeout_seconds=5.0)
    yield sb
    sb.close()


@pytest.fixture
def file_handler(sandbox, tmp_path):
    return FileHandler(sandbox=sandbox, workspace_root=str(tmp_path))
