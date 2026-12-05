"""Caller-owned allocation must contain runner attempts without owning caller cleanup."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import hermes_constants
from scripts import run_tests_parallel as runner
from tests import conftest as suite_conftest


def test_explicit_root_wins_without_creating_a_global_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path))

    def no_makedirs(*args, **kwargs):
        pytest.fail(f"explicit existing root must not allocate another root: {args}")

    monkeypatch.setattr(runner.os, "makedirs", no_makedirs)
    assert Path(runner._runner_scratch_root()) == tmp_path.resolve()


@pytest.mark.parametrize("value", ["relative", "missing", "file"])
def test_explicit_root_is_absolute_and_already_a_directory(tmp_path, monkeypatch, value):
    path = Path("relative") if value == "relative" else tmp_path / value
    if value == "file":
        path.write_text("not a directory")
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(path))
    with pytest.raises((ValueError, OSError)):
        runner._runner_scratch_root()
    assert not (tmp_path / "missing").exists()


@pytest.mark.platforms("posix")
def test_explicit_root_must_belong_to_the_current_user(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path))
    monkeypatch.setattr(runner.os, "getuid", lambda: tmp_path.stat().st_uid + 1)
    with pytest.raises(ValueError, match="owned"):
        runner._runner_scratch_root()


@pytest.mark.platforms("posix")
def test_explicit_root_cannot_be_writable_by_other_users(tmp_path, monkeypatch):
    tmp_path.chmod(0o777)
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path))
    try:
        with pytest.raises(ValueError, match="writable"):
            runner._runner_scratch_root()
    finally:
        tmp_path.chmod(0o700)


@pytest.mark.parametrize("value", [None, ""])
def test_unset_or_empty_input_preserves_disk_default(tmp_path, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
    else:
        monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", value)
    allocations = []
    monkeypatch.setattr(runner.os, "makedirs", lambda root, **kw: allocations.append(root))
    real_isdir = os.path.isdir
    monkeypatch.setattr(runner.os.path, "isdir", lambda p: True if p == "/var/tmp" else real_isdir(p))
    if os.name == "nt":
        monkeypatch.setattr(runner.tempfile, "gettempdir", lambda: str(tmp_path))
    root = runner._runner_scratch_root()
    expected = "hermes-pytest" + (f"-{os.getuid()}" if hasattr(os, "getuid") else "")
    assert Path(root).name == expected
    assert Path(root).parent == (tmp_path if os.name == "nt" else Path("/var/tmp"))
    assert allocations == [root]


def test_caller_entries_are_not_swept_even_when_old(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path))
    live = tmp_path / "caller-owned"
    live.mkdir()
    os.utime(live, (1, 1))
    runner._sweep_killed_run_roots(str(tmp_path))
    assert live.is_dir()
    assert suite_conftest._pytest_disk_temp_root(tmp_path / "native") == tmp_path
    assert live.is_dir()


def test_relocation_stays_in_explicit_allocation(tmp_path, monkeypatch):
    root = tmp_path / "owned"
    root.mkdir()
    native = tmp_path / "native"
    native.mkdir()
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(root))
    monkeypatch.setattr(hermes_constants, "_get_platform_default_hermes_home", lambda: native)
    config = SimpleNamespace(
        _tmp_path_factory=SimpleNamespace(_given_basetemp=native / "unsafe"),
        option=SimpleNamespace(basetemp=None),
    )
    suite_conftest._relocate_basetemp_outside_operator_home(config)
    safe = config._tmp_path_factory._given_basetemp
    assert safe.parent == root
    suite_conftest._remove_relocated_basetemp(config)
    assert not safe.exists() and root.is_dir()


def test_explicit_allocation_inside_native_home_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path))
    with pytest.raises(AssertionError, match="Hermes home"):
        suite_conftest._pytest_disk_temp_root(tmp_path)


@pytest.mark.parametrize("source", [
    "equals", "separated", "ini-short", "ini-long", "discovered", "config", "argfile",
    "terminator", "argfile-terminator", "config-terminator",
    "disable-direct", "disable-ini", "disable-config", "disable-argfile",
    "disable-terminator", "disable-argfile-terminator", "disable-config-terminator",
])
@pytest.mark.parametrize("inside", [True, False], ids=["shared-inside", "escape-outside"])
def test_real_runner_confines_effective_basetemp(tmp_path, source, inside):
    root = tmp_path / "owned"
    root.mkdir()
    override = (root if inside else tmp_path) / "shared"
    override.mkdir()
    sentinel = override / "caller-data"
    sentinel.write_text("must survive")
    reached = [tmp_path / f"pytest-reached-{i}" for i in range(2)]
    probes = []
    for i, marker in enumerate(reached):
        probe = tmp_path / f"test_basetemp_probe_{i}.py"
        probe.write_text(
            "import json, os, tempfile\nfrom pathlib import Path\n"
            "def test_probe(tmp_path):\n"
            f"    Path({str(marker)!r}).write_text(json.dumps([str(tmp_path), "
            "os.environ['PYTEST_DEBUG_TEMPROOT'], tempfile.gettempdir()]))\n"
        )
        probes.append(str(probe))
    env = os.environ.copy()
    env.update(PYTEST_DEBUG_TEMPROOT=str(root), TMPDIR=str(root), HERMES_PYTHON=sys.executable)
    repo = Path(runner.__file__).resolve().parents[1]
    option = f"--basetemp={override}"
    disable = []
    if source.startswith("disable-"):
        # Pytest, not the runner, resolves the disable from every supported source.
        disable = ["-pno:scripts.run_tests_launch"]
        source = source.removeprefix("disable-")
        if source == "ini":
            source = "ini-short"
    addopts = " ".join([*disable, option])

    def config_arguments():
        config = tmp_path / "pytest.ini"
        config.write_text("[pytest]\naddopts = " + addopts + (
            " --\n" if source == "config-terminator" else "\n"
        ))
        return ["-c", str(config)] if source == "config" else []

    def argfile_arguments():
        argfile = tmp_path / "pytest-args.txt"
        argfile.write_text("\n".join([*disable, option]) + ("\n--\n" if source == "argfile-terminator" else "\n"))
        return [f"@{argfile}"]

    argument_builders = {
        "equals": lambda: [*disable, option],
        "direct": lambda: [*disable, option],
        "separated": lambda: ["--basetemp", str(override)],
        "ini-short": lambda: ["-o", f"addopts={addopts}"],
        "ini-long": lambda: [f"--override-ini=addopts={addopts}"],
        "discovered": config_arguments,
        "config": config_arguments,
        "config-terminator": config_arguments,
        "argfile": argfile_arguments,
        "argfile-terminator": argfile_arguments,
        "terminator": lambda: [*disable, option, "--"],
    }
    basetemp = argument_builders[source]()
    result = subprocess.run(
        [str(repo / "scripts/run_tests.sh"), "-j", "2", "--file-retries", "0",
         *probes, "--", *([] if source == "config-terminator" else ["-q"]), *basetemp],
        cwd=repo, env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    output = result.stdout + result.stderr
    assert sentinel.exists(), output
    assert sentinel.read_text() == "must survive"
    assert result.returncode == 0, output
    facts = [json.loads(marker.read_text()) for marker in reached]
    assert len({attempt for _, attempt, _ in facts}) == 2
    for fixture, attempt, actual in facts:
        assert Path(attempt).parent == root
        assert Path(fixture).is_relative_to(attempt)
        assert actual == attempt
        assert not Path(attempt).exists()
    assert sorted(p.name for p in root.iterdir()) == (["shared"] if inside else [])


@pytest.mark.parametrize("value", [None, ""])
def test_real_basetemp_passthrough_without_explicit_allocation(tmp_path, monkeypatch, value):
    root = tmp_path / "attempts"
    root.mkdir()
    monkeypatch.setattr(runner, "_runner_scratch_root", lambda: str(root))
    if value is None:
        monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
    else:
        monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", value)
    override = tmp_path / "explicit-basetemp"
    out = tmp_path / "fixture-path"
    probe = tmp_path / "test_basetemp_control.py"
    probe.write_text(
        "from pathlib import Path\n"
        "def test_probe(tmp_path):\n"
        f"    Path({str(out)!r}).write_text(str(tmp_path))\n"
    )
    result = runner._run_one_file_once(probe, ["-q", f"--basetemp={override}"], tmp_path, 30)
    assert result[1] == 0, result[2]
    assert Path(out.read_text()).parent == override
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("retry", [False, True], ids=["root-alone", "retry-with-addopts"])
def test_real_attempts_have_distinct_owned_temp_roots(tmp_path, monkeypatch, retry):
    # A nested project temp directory must not discover its enclosing repository.
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, capture_output=True)
    root = tmp_path / "owned"
    root.mkdir()
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(root))
    probe = tmp_path / "test_allocation_probe.py"
    out = tmp_path / "facts.jsonl"
    probe.write_text(
        "import json, os, subprocess, tempfile\nfrom pathlib import Path\n"
        "def test_allocation(tmp_path):\n"
        "    result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=tmp_path, capture_output=True)\n"
        "    assert result.returncode != 0, 'test allocation discovered an enclosing repository'\n"
        "    local = tmp_path / 'local'\n"
        "    subprocess.run(['git', 'init', '--quiet', str(local)], check=True, capture_output=True)\n"
        "    result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=local, check=True, capture_output=True, text=True)\n"
        "    assert Path(result.stdout.strip()) == local.resolve()\n"
        f"    with Path({str(out)!r}).open('a') as f:\n"
        "        f.write(json.dumps([os.environ['PYTEST_DEBUG_TEMPROOT'], "
        "os.environ['TMPDIR'], tempfile.gettempdir(), str(tmp_path)]) + '\\n')\n"
        + (f"    assert len(Path({str(out)!r}).read_text().splitlines()) == 2\n" if retry else "")
    )
    # Canonical launches run from the checkout, even for outside-tree probes.
    repo = Path(runner.__file__).resolve().parents[1]
    if retry:
        shared = tmp_path / "shared"
        shared.mkdir()
        sentinel = shared / "caller-data"
        sentinel.write_text("must survive")
        result = runner._run_one_file(
            probe, ["-q", "-o", f"addopts=--basetemp={shared}"], repo, 30, retries=1,
        )
        assert result[1] == 0, result[2]
        assert "FLAKY" in result[2]
        assert sentinel.read_text() == "must survive"
    else:
        for _ in range(2):
            result = runner._run_one_file_once(probe, ["-q"], repo, 30)
            assert result[1] == 0, result[2]
    facts = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(facts) == 2 and facts[0][0] != facts[1][0]
    for temproot, tmpdir, actual, fixture in facts:
        assert temproot == tmpdir == actual
        assert Path(temproot).parent == root
        assert Path(fixture).is_relative_to(temproot)
        assert not Path(temproot).exists()
    assert root.is_dir()
