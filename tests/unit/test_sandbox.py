"""Tests that every test runs apart from the real machine."""

import os
import pwd
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import psutil
import pytest
from nclutils.sh import run_command

from purger.registry import ProcessTable
from purger.safety import claude_temp_folder, deletable_temp_roots, invoking_home


def test_home_is_sandboxed(sandbox_home: Path, tmp_path: Path) -> None:
    """Verify purger sees an empty home that a test's own folder does not hold."""
    # Given / When / Then
    assert invoking_home() == sandbox_home
    assert Path.home() == sandbox_home
    assert not sandbox_home.is_relative_to(tmp_path)


def test_tool_folder_variables_are_unset() -> None:
    """Verify no variable of the developer's shell can point a plugin at a real folder."""
    # Given / When
    real_home = pwd.getpwuid(os.getuid()).pw_dir
    allowed = {"PATH", "PWD", "OLDPWD", "VIRTUAL_ENV"}
    names = [name for name, value in os.environ.items() if real_home in value]

    # Then only variables that no plugin reads can name the real home
    assert [name for name in names if name not in allowed and not name.startswith("PY")] == []


def test_no_real_process_is_visible() -> None:
    """Verify a busy check never sees the programs that run on this machine."""
    # Given / When / Then
    assert not ProcessTable().running(lambda _cmdline: True)
    assert not psutil.pid_exists(os.getpid())


def test_temp_roots_are_sandboxed(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Verify the temp folders that purger can clean are never the real ones."""
    # Given
    claude_temp_folder().mkdir()

    # When
    roots = deletable_temp_roots()

    # Then a test's own folder counts as outside them, as the real temp folder would not
    base = tmp_path_factory.getbasetemp().resolve()
    assert len(roots) == 3
    assert all(root.is_relative_to(base) for root in roots)
    assert not any(tmp_path.resolve().is_relative_to(root) for root in roots)


@pytest.mark.parametrize(
    "remover",
    [
        lambda path: path.unlink(),
        lambda path: path.rmdir(),
        lambda path: shutil.rmtree(path),
        lambda path: os.remove(path),  # noqa: PTH107 - the guard must see this call too
    ],
    ids=["unlink", "rmdir", "rmtree", "os-remove"],
)
def test_deletion_outside_the_sandbox_raises(remover: Callable[[Path], None]) -> None:
    """Verify a deletion that escapes a test fails before it reaches the disk."""
    # Given a path that does not exist, so a broken guard removes nothing
    path = Path("/nonexistent-purger-sandbox-check/file")

    # When / Then
    with pytest.raises(AssertionError, match="outside the test sandbox"):
        remover(path)


def test_deletion_relative_to_an_open_folder_raises(tmp_path: Path) -> None:
    """Verify a deletion that names a folder by its descriptor is checked too."""
    # Given an open folder outside the sandbox, and a name that does not exist in it
    folder = os.open("/", os.O_RDONLY)

    # When / Then
    try:
        with pytest.raises(AssertionError, match="outside the test sandbox"):
            os.unlink("nonexistent-purger-sandbox-check", dir_fd=folder)
    finally:
        os.close(folder)


@pytest.mark.parametrize(
    "change",
    [
        lambda inside, outside: outside.rename(inside),
        lambda inside, outside: inside.rename(outside),
        lambda _inside, outside: outside.write_text(""),
    ],
    ids=["move-out", "move-in", "overwrite"],
)
def test_change_outside_the_sandbox_raises(
    change: Callable[[Path, Path], object], tmp_path: Path
) -> None:
    """Verify a file outside the sandbox cannot be moved, replaced, or written."""
    # Given a path in a folder that does not exist, so a broken guard changes nothing
    inside = tmp_path / "file"
    inside.write_text("x")
    outside = Path("/nonexistent-purger-sandbox-check/file")

    # When / Then
    with pytest.raises(AssertionError, match="outside the test sandbox"):
        change(inside, outside)


def test_real_program_never_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a program cannot start, however it is called and whatever a test undoes."""
    # Given
    monkeypatch.undo()

    # When / Then
    with pytest.raises(AssertionError, match="without mocking it"):
        subprocess.run(["/bin/ls", "/nonexistent-purger-sandbox-check"], check=False)
    with pytest.raises(AssertionError, match="without mocking it"):
        run_command(["ls", "/nonexistent-purger-sandbox-check"])
