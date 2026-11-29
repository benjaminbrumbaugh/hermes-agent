"""Post-update bytecode cleanup stays inside the checkout's application directories."""

from hermes_cli.update_cmd_maint import _clear_bytecode_cache


def test_cleanup_preserves_environment_dependency_and_git_caches(tmp_path):
    application = tmp_path / "hermes_cli" / "__pycache__"
    protected = [tmp_path / name / "__pycache__" for name in
                 ("venv", ".venv", "node_modules", ".git", ".worktrees")]
    for directory in [application, *protected]:
        directory.mkdir(parents=True)
        (directory / "stale.pyc").write_bytes(b"stale")
    assert _clear_bytecode_cache(tmp_path) == 1
    assert not application.exists()
    assert all((directory / "stale.pyc").read_bytes() == b"stale" for directory in protected)
    assert _clear_bytecode_cache(tmp_path) == 0


def test_cleanup_counts_only_successful_removals(tmp_path, monkeypatch):
    cache = tmp_path / "__pycache__"
    cache.mkdir()

    def denied(_path):
        raise PermissionError("read-only checkout")

    monkeypatch.setattr("hermes_cli.update_cmd_maint.shutil.rmtree", denied)
    assert _clear_bytecode_cache(tmp_path) == 0
    assert cache.is_dir()
