"""Tests for the claude-code plugin."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import psutil
import pytest

from purger.plugin import PluginSettings
from purger.plugins import claude_code
from purger.reports import ActionReport
from purger.safety import claude_temp_folder, delete_path
from purger.sizing import measure_action, measure_total_size

LIVE_PID = 4242
SESSION_ID = "1e85a891-db34-4862-8929-2b85c1996558"
FORMER_ID = "932a21d6-3ac9-45ab-9fc2-01e014345c9e"
OTHER_ID = "0b0b0b0b-3ac9-45ab-9fc2-01e014345c9e"
PROJECT = "-Users-me-repo"


@pytest.fixture(name="claude_home")
def claude_home_fixture(sandbox_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a Claude Code home where only LIVE_PID runs."""
    home = sandbox_home / ".claude"
    (home / "sessions").mkdir(parents=True)
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: pid == LIVE_PID)
    return home


def _folder(path: Path, *, days: float, file_days: float | None = None) -> Path:
    """Create a folder holding one file, each last changed the given number of days ago."""
    path.mkdir(parents=True)
    file = path / "deep" / "file"
    file.parent.mkdir()
    file.write_bytes(b"x" * 10_000)
    for item, age in (
        (file, days if file_days is None else file_days),
        (file.parent, days),
        (path, days),
    ):
        changed = time.time() - age * 86400
        os.utime(item, (changed, changed))
    return path


def _open_session(claude_home: Path, **fields: object) -> Path:
    """Write the session file and the transcript of a running session, and return the transcript."""
    session = {"pid": LIVE_PID, "sessionId": SESSION_ID, **fields}
    (claude_home / "sessions" / f"{LIVE_PID}.json").write_text(json.dumps(session))
    path = claude_home / "projects" / PROJECT / f"{SESSION_ID}.jsonl"
    path.parent.mkdir(parents=True)
    path.touch()
    return path


def _measure(idle_days: int = 2) -> ActionReport:
    settings = PluginSettings(plugin="claude-code", values={"idle_days": idle_days})
    return measure_action(claude_code.PLUGIN.actions[0], settings=settings)


@pytest.mark.parametrize(
    ("name", "days", "file_days", "offered"),
    [
        ("s/123", 3, None, True),
        ("s/123", 1, None, False),
        ("s/123", 3, 0, False),
        (f"{PROJECT}/{OTHER_ID}", 3, None, True),
        (f"{PROJECT}/{OTHER_ID}", 1, None, False),
        (f"{PROJECT}/notes", 30, None, False),
        ("s/notes", 30, None, False),
        ("uv-cache", 30, None, False),
        ("bundled-skills/2.1.0", 30, None, False),
        ("tmp.abc", 30, None, False),
    ],
)
@pytest.mark.usefixtures("claude_home")
def test_removes_only_idle_session_folders(
    claude_temp: Path, name: str, days: float, file_days: float | None, offered: bool
) -> None:
    """Verify only a session folder whose newest file is old enough is offered."""
    # Given
    folder = _folder(claude_temp / name, days=days, file_days=file_days)

    # When
    report = _measure()

    # Then
    assert report.resolved_paths == ([folder] if offered else [])


def test_idle_days_sets_the_age(claude_temp: Path, claude_home: Path) -> None:
    """Verify a longer `idle_days` keeps a folder that the default would offer."""
    # Given
    _folder(claude_temp / "s" / "123", days=3)

    # When / Then
    assert _measure(idle_days=5).resolved_paths == []


def _names_in_transcript(claude_home: Path, text: str) -> None:
    _open_session(claude_home).write_text(text)


def _names_in_subagent_transcript(claude_home: Path, text: str) -> None:
    transcript = _open_session(claude_home).with_suffix("") / "subagents" / "agent-1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(text)


def _names_in_former_transcript(claude_home: Path, text: str) -> None:
    transcript = _open_session(claude_home, formerNames=[{"sessionId": FORMER_ID}])
    transcript.with_name(f"{FORMER_ID}.jsonl").write_text(text)


@pytest.mark.parametrize("name", ["s/123", f"{PROJECT}/{OTHER_ID}"])
@pytest.mark.parametrize(
    "write_name",
    [_names_in_transcript, _names_in_subagent_transcript, _names_in_former_transcript],
)
def test_keeps_folders_that_an_open_session_names(
    claude_temp: Path, claude_home: Path, name: str, write_name: Callable[[Path, str], None]
) -> None:
    """Verify an old folder stays while any transcript of an open session names it."""
    # Given
    _folder(claude_temp / name, days=30)
    idle = _folder(claude_temp / "s" / "456", days=30)
    write_name(claude_home, f'{{"a":1}}\n{{"text":"see {claude_temp}/{name}/scratchpad"}}\n')

    # When / Then
    assert _measure().resolved_paths == [idle]


@pytest.mark.parametrize("folder_id", [SESSION_ID, FORMER_ID])
def test_keeps_the_folder_of_an_open_session(
    claude_temp: Path, claude_home: Path, folder_id: str
) -> None:
    """Verify a folder named after an open session stays, also by the ID it had before /clear."""
    # Given
    _folder(claude_temp / PROJECT / folder_id, days=30)
    _open_session(claude_home, formerNames=[{"name": "x", "sessionId": FORMER_ID}])

    # When / Then
    assert _measure().resolved_paths == []


def test_ignores_session_file_of_a_dead_process(claude_temp: Path, claude_home: Path) -> None:
    """Verify a file left by a crashed session does not keep its folder forever."""
    # Given
    folder = _folder(claude_temp / PROJECT / SESSION_ID, days=30)
    _open_session(claude_home, pid=LIVE_PID + 1)

    # When / Then
    assert _measure().resolved_paths == [folder]


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps({"sessionId": SESSION_ID}),
        json.dumps({"pid": "4242", "sessionId": SESSION_ID}),
        json.dumps({"pid": LIVE_PID}),
        json.dumps({"pid": LIVE_PID, "sessionId": "../*"}),
        json.dumps({"pid": LIVE_PID, "sessionId": SESSION_ID, "formerNames": "x"}),
        json.dumps({"pid": LIVE_PID, "sessionId": OTHER_ID}),
    ],
    ids=[
        "invalid-json",
        "not-an-object",
        "no-pid",
        "text-pid",
        "no-session-id",
        "bad-session-id",
        "bad-former-names",
        "no-transcript",
    ],
)
def test_offers_nothing_when_open_sessions_are_unknown(
    claude_temp: Path, claude_home: Path, content: str
) -> None:
    """Verify purger offers nothing when it cannot tell which folders are in use."""
    # Given
    _folder(claude_temp / "s" / "123", days=30)
    _open_session(claude_home)
    (claude_home / "sessions" / f"{LIVE_PID}.json").write_text(content)

    # When
    report = _measure()

    # Then
    assert report.resolved_paths == []
    assert report.size_bytes == 0


def test_offers_nothing_when_the_session_list_is_unreadable(
    claude_temp: Path, claude_home: Path
) -> None:
    """Verify a session list that purger may not open does not count as an empty one."""
    # Given
    _folder(claude_temp / "s" / "123", days=30)
    sessions = claude_home / "sessions"
    sessions.chmod(0)

    # When / Then
    try:
        assert _measure().resolved_paths == []
    finally:
        sessions.chmod(0o700)


def test_offers_nothing_when_the_claude_folder_cannot_be_found(
    claude_temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a config folder of an unknown user does not count as having no open session."""
    # Given
    _folder(claude_temp / "s" / "123", days=30)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "~no-such-purger-user/.claude")

    # When / Then
    assert _measure().resolved_paths == []


def test_offers_nothing_when_there_is_no_session_list(claude_temp: Path) -> None:
    """Verify a missing session list counts as unknown, not as no open session."""
    # Given
    _folder(claude_temp / "s" / "123", days=30)

    # When / Then
    assert _measure().resolved_paths == []


@pytest.mark.usefixtures("claude_home")
def test_never_offers_a_folder_without_files(claude_temp: Path) -> None:
    """Verify an empty folder stays, since an open session can own one that it never named."""
    # Given
    folder = _folder(claude_temp / "s" / "123", days=30)
    file = folder / "deep" / "file"
    file.unlink()
    changed = time.time() - 30 * 86400
    os.utime(file.parent, (changed, changed))

    # When / Then
    assert _measure().resolved_paths == []


@pytest.mark.usefixtures("claude_home")
def test_never_offers_a_symlink(claude_temp: Path, tmp_path: Path) -> None:
    """Verify a link in place of a session or project folder is left alone."""
    # Given
    target = _folder(tmp_path / "project", days=30)
    _folder(target / OTHER_ID, days=30)
    (claude_temp / "s").mkdir()
    (claude_temp / "s" / "123").symlink_to(target)
    (claude_temp / PROJECT).symlink_to(target)

    # When / Then
    assert _measure().resolved_paths == []


@pytest.mark.usefixtures("claude_home")
def test_partly_removed_folder_does_not_count_as_freed(
    claude_temp: Path, sandbox_home: Path
) -> None:
    """Verify what a failed deletion leaves behind is still measured after the cleanup."""
    # Given a folder where one file cannot be removed
    folder = _folder(claude_temp / "s" / "123", days=30)
    (folder / "removable").write_bytes(b"x" * 10_000)
    changed = time.time() - 30 * 86400
    for item in (folder / "removable", folder):
        os.utime(item, (changed, changed))
    settings = PluginSettings(plugin="claude-code", values={"idle_days": 2})
    before = _measure().size_bytes
    (folder / "deep").chmod(0o500)

    # When
    try:
        with pytest.raises(PermissionError):
            delete_path(folder, sandbox_home)
        after = measure_total_size(
            claude_code.PLUGIN, include_dangerous=False, settings=settings, unchanged_sizes={}
        )
    finally:
        (folder / "deep").chmod(0o700)

    # Then
    assert before
    assert after
    assert (folder / "deep" / "file").exists()


@pytest.mark.usefixtures("claude_home")
def test_unreadable_folder_does_not_hide_the_others(claude_temp: Path) -> None:
    """Verify a folder that purger may not list leaves the idle folders on offer."""
    # Given
    idle = _folder(claude_temp / "s" / "123", days=30)
    unreadable = claude_temp / "unrelated"
    unreadable.mkdir(mode=0)

    # When / Then
    try:
        assert _measure().resolved_paths == [idle]
    finally:
        unreadable.chmod(0o700)


def test_plugin_skips_a_symlinked_temp_folder(tmp_path: Path) -> None:
    """Verify the plugin offers nothing in a temp folder where every deletion is refused."""
    # Given
    claude_temp_folder().symlink_to(tmp_path)

    # When / Then
    assert claude_code.PLUGIN.skip_unless is not None
    assert not claude_code.PLUGIN.skip_unless()


def test_plugin_needs_the_temp_folder() -> None:
    """Verify the plugin is skipped on a machine where Claude Code left no temp folder."""
    # Given / When / Then
    assert claude_code.PLUGIN.skip_unless is not None
    assert not claude_code.PLUGIN.skip_unless()
    claude_temp_folder().mkdir()
    assert claude_code.PLUGIN.skip_unless()
