import pytest


def test_resolve_path_tracks_sandbox_cwd(sandbox, file_handler, tmp_path):
    sub = tmp_path / "pkg"
    sub.mkdir()
    sandbox.execute_command("cd pkg")

    resolved = file_handler.resolve_path("module.py")
    assert resolved == str(sub / "module.py")


def test_resolve_path_blocks_escape(file_handler):
    with pytest.raises(PermissionError, match="outside the allowed workspace"):
        file_handler.resolve_path("../outside.txt")


def test_write_and_read_file_creates_nested_dirs(file_handler, tmp_path):
    written_path = file_handler.write_file("src/utils/helper.py", "def add(a, b):\n    return a + b\n")
    assert written_path == str(tmp_path / "src" / "utils" / "helper.py")

    content = file_handler.read_file("src/utils/helper.py")
    assert content == "def add(a, b):\n    return a + b\n"


def test_read_file_missing_raises_file_not_found(file_handler):
    with pytest.raises(FileNotFoundError, match="does not exist"):
        file_handler.read_file("missing.py")


def test_read_file_directory_raises_is_a_directory(file_handler, tmp_path):
    (tmp_path / "folder").mkdir()
    with pytest.raises(IsADirectoryError, match="is a directory"):
        file_handler.read_file("folder")


def test_list_files_returns_sorted_paths_and_ignores_cache_dirs(file_handler, tmp_path):
    file_handler.write_file("b.py", "print('b')")
    file_handler.write_file("a/one.py", "print('one')")

    # Create ignored directories that should not appear
    for ignored in [".git", "venv", ".venv", "__pycache__"]:
        ignored_dir = tmp_path / ignored
        ignored_dir.mkdir()
        (ignored_dir / "junk.py").write_text("ignored")

    files = file_handler.list_files()
    assert files == ["a/one.py", "b.py"]


def test_list_files_empty_workspace(file_handler):
    assert file_handler.list_files() == []
