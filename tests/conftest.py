"""Shared test factories."""

import fcntl
import os
import shutil
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from nclutils.sh import CompletedCommand
from prompt_toolkit.data_structures import Size
from prompt_toolkit.output import DummyOutput
from rich.table import Table
from rich.text import Text

from purger.cleanup_menu import Candidate, CleanupMenu, build_menu
from purger.plugin import (
    Action,
    DeletePaths,
    Plugin,
    PluginSettings,
    RiskLevel,
    RunCommand,
    SizeUnknown,
    reset_run_caches,
)
from purger.reports import ActionReport, PluginReport
from purger.safety import claude_temp_folder

# Settings for a report built by hand, where no setting is read.
EMPTY_SETTINGS = PluginSettings(plugin="p", values={})
# Programs that cannot change anything, so tests can exercise the real spawn path.
_HARMLESS = frozenset({"echo", "true", "false"})


@pytest.fixture
def sandbox_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return the empty home folder that purger sees during the test.

    It is apart from `tmp_path`, so a test that lists its own folder does not find it.
    """
    return tmp_path_factory.mktemp("home")


def _folder_of(descriptor: int) -> Path:
    """Return the path of an open folder."""
    if sys.platform == "darwin":
        return Path(
            os.fsdecode(fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0"))
        )
    return Path(f"/proc/self/fd/{descriptor}").readlink()


@pytest.fixture
def claude_temp(_sandbox_machine: None) -> Path:
    """Create the sandboxed temp folder of Claude Code, which purger may clean."""
    folder = claude_temp_folder()
    folder.mkdir()
    return folder


class _SandboxGuard:
    """Fail a file change outside the sandbox, and any real program, while a test runs.

    An audit hook sees every call that Python makes, whichever function a test
    or purger uses. Python cannot remove a hook, so `sandbox` turns it on for
    each test only.
    """

    sandbox: Path | None = None

    def __call__(self, event: str, args: tuple[object, ...]) -> None:
        """Receive every audit event of the process and check the ones that change something."""
        if self.sandbox is None:
            return
        match event, args:
            case (("os.remove" | "os.rmdir" | "shutil.rmtree"), (path, folder, *_)):
                self._check_path(path, folder=folder)
            case "os.rename", (source, target, source_folder, target_folder):
                self._check_path(source, folder=source_folder)
                self._check_path(target, folder=target_folder)
            case "os.truncate", (path, *_):
                self._check_path(path)
            case "open", (path, _, int(flags)) if flags & (
                os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
            ):
                self._check_path(path)
            case (("subprocess.Popen" | "os.posix_spawn"), (program, argv, *_)):
                self._check_program(program, argv=argv)
            case "os.system", _:
                self._refuse_program(args)

    def _check_path(self, path: object, *, folder: object = None) -> None:
        """Refuse a change to a path outside the sandbox."""
        # An open file is named by its descriptor, and was checked when it was opened.
        if not isinstance(path, str | bytes | os.PathLike):
            return
        base = _folder_of(folder) if isinstance(folder, int) and folder >= 0 else Path.cwd()
        target = base / os.fsdecode(path)
        # Resolves the parent only, since a change to a link leaves its target alone.
        location = target.parent.resolve() / target.name
        # Python writes bytecode when a test is the first to import a module.
        if location.is_relative_to("/dev") or "__pycache__" in location.parts:
            return
        if self.sandbox is None or not location.is_relative_to(self.sandbox):
            msg = f"test tried to change {target}, outside the test sandbox {self.sandbox}"
            raise AssertionError(msg)

    def _check_program(self, program: object, *, argv: object) -> None:
        """Refuse a program unless it is harmless or does not exist."""
        name = os.fsdecode(program) if isinstance(program, str | bytes | os.PathLike) else ""
        if Path(name).name not in _HARMLESS and (not name or shutil.which(name) is not None):
            self._refuse_program(argv)

    @staticmethod
    def _refuse_program(argv: object) -> None:
        msg = f"test ran a real command without mocking it: {argv!r}"
        raise AssertionError(msg)


_sandbox_guard = _SandboxGuard()
sys.addaudithook(_sandbox_guard)


@pytest.fixture(autouse=True)
def _sandbox_machine(
    sandbox_home: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Keep every test away from the real home, processes, programs, and files.

    A test can patch the home and the processes again for its own case. Nothing
    may turn the guard off: a cleanup that escapes a test would remove real files.
    """
    machine = tmp_path_factory.mktemp("machine").resolve()
    user_folders = {name: machine / name for name in ("user-temp", "user-cache")}
    for folder in user_folders.values():
        folder.mkdir()
    # Its own context, since a test that undoes the shared `monkeypatch` must stay sandboxed.
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(sandbox_home))
        patch.setattr("purger.safety.find_user_home_dir", lambda: sandbox_home)
        patch.setattr("purger.safety._SYSTEM_TEMP_FOLDER", machine)
        patch.setattr("purger.safety._macos_user_folder", lambda name: user_folders[name])
        patch.setattr("psutil.process_iter", lambda _attrs=None: iter(()))
        patch.setattr("psutil.pid_exists", lambda _pid: False)
        patch.setattr(_sandbox_guard, "sandbox", tmp_path_factory.getbasetemp().resolve())
        yield


@pytest.fixture(autouse=True)
def _isolate_config_file(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point config lookup at an empty directory, so a developer's real file never changes a result."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))


@pytest.fixture(autouse=True)
def _reset_run_caches() -> None:
    """Start each test with no `once_per_run` results, as each purger command does."""
    reset_run_caches()


def make_action(**overrides: Any) -> Action:
    """Build a valid Action, letting tests override only the fields they care about.

    The overrides are typed Any because they are forwarded to the dataclass, which
    validates each field itself.
    """
    fields: dict[str, Any] = {
        "name": "a",
        "label": "things",
        "risk_level": RiskLevel.SAFE,
        "description": "Remove things.",
        "cleanup": RunCommand("true"),
    }
    fields.update(overrides)
    # A path-deleting action takes its size from its paths, so only a command gets a default size.
    if not isinstance(fields["cleanup"], DeletePaths):
        fields.setdefault("size", SizeUnknown(reason="test action"))
    return Action(**fields)


def make_plugin(**overrides: Any) -> Plugin:
    """Build a valid Plugin, letting tests override only the fields they care about."""
    fields: dict[str, Any] = {"name": "p", "description": "d", "actions": (make_action(),)}
    fields.update(overrides)
    return Plugin(**fields)


type ActionSpec = tuple[RiskLevel, int | None, dict[str, Any]]


def measured_plugin(name: str, total: int | None, *actions: ActionSpec) -> PluginReport:
    """Build a measured plugin whose actions are named a, b, c, and so on."""
    reports = [
        ActionReport(
            action=make_action(**{"name": letter, "risk_level": risk_level, **overrides}),
            size_bytes=size,
            resolved_paths=[],
        )
        for letter, (risk_level, size, overrides) in zip("abcdefgh", actions, strict=False)
    ]
    plugin = make_plugin(name=name, actions=tuple(r.action for r in reports) or (make_action(),))
    return PluginReport(
        plugin=plugin, total_size_bytes=total, actions=reports, settings=EMPTY_SETTINGS
    )


def make_menu(*reports: PluginReport, safe_is_approved: bool = False) -> CleanupMenu:
    """Build the choices for every action of the plugins, as when all of them can run."""
    candidates = [
        Candidate(plugin_report=plugin_report, report=report)
        for plugin_report in reports
        for report in plugin_report.actions
    ]
    return build_menu(candidates, safe_is_approved=safe_is_approved)


def make_process(*, cmdline: list[str] | None, parent_pids: Sequence[int] = ()) -> Mock:
    """Build a fake psutil process with an argv and a chain of parent pids."""
    parents = [Mock(pid=pid) for pid in parent_pids]
    return Mock(info={"cmdline": cmdline}, pid=99999, parents=lambda: parents)


def table_row(table: Table, name: str) -> list[str]:
    """Return the plain cell text of the row whose first cell is name, or the footer for "Total".

    Reads the table's data rather than its rendering, so the tests survive style changes.
    """
    if name == "Total":
        cells = [column.footer for column in table.columns]
    else:
        rows = zip(*(list(column.cells) for column in table.columns), strict=True)
        cells = next(row for row in rows if Text.from_markup(str(row[0])).plain == name)
    return [Text.from_markup(str(cell)).plain for cell in cells]


def make_completed(*, returncode: int = 0, stdout: str = "") -> CompletedCommand:
    """Build a finished tool command, for tests that mock `run_command`."""
    return CompletedCommand(
        argv=("tool",), returncode=returncode, stdout=stdout, stderr="", duration=0.0, cwd=None
    )


class RecordingOutput(DummyOutput):
    """Record what a terminal would show and whether the full screen is open."""

    def __init__(self) -> None:
        self.size = Size(rows=24, columns=80)
        self.is_alternate = False
        self.was_alternate = False
        self.is_cursor_hidden = False
        self.written = ""

    def get_size(self) -> Size:
        """Return the size of the terminal."""
        return self.size

    def enter_alternate_screen(self) -> None:
        """Record that the full screen opened."""
        self.is_alternate = self.was_alternate = True

    def quit_alternate_screen(self) -> None:
        """Record that the full screen closed."""
        self.is_alternate = False

    def hide_cursor(self) -> None:
        """Record that the cursor is hidden."""
        self.is_cursor_hidden = True

    def show_cursor(self) -> None:
        """Record that the cursor is back."""
        self.is_cursor_hidden = False

    def write(self, data: str) -> None:
        """Record drawn text."""
        self.written += data
