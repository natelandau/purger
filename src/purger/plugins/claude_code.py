"""Plugin for the temp folders that Claude Code leaves behind for each session."""

import logging
import time
from collections.abc import Iterator
from pathlib import Path

from purger.plugin import (
    Action,
    DeletePaths,
    Plugin,
    PluginSettings,
    RiskLevel,
    Setting,
    at_least,
    folder_from_environment,
    once_per_run,
)
from purger.plugins._claude_sessions import keys_in_use, session_folder_key
from purger.safety import claude_temp_folder, deletable_temp_roots, expand_home

logger = logging.getLogger(__name__)

_SECONDS_PER_DAY = 86400


def claude_home() -> Path:
    """Return the folder where Claude Code keeps its sessions and transcripts."""
    return expand_home(folder_from_environment("CLAUDE_CONFIG_DIR", default="~/.claude"))


def _real_folders(parent: Path) -> Iterator[Path]:
    """Yield the folders inside a folder, leaving out symlinks."""
    return (entry for entry in parent.iterdir() if entry.is_dir(follow_symlinks=False))


def _subfolders(parent: Path) -> list[Path]:
    """List the folders inside a project folder, or none when it cannot be listed.

    Any program can leave a folder beside the session folders, so one that cannot
    be read must not hide the rest.
    """
    try:
        return list(_real_folders(parent))
    except OSError as exc:
        logger.debug("cannot list %s: %s", parent, exc)
        return []


def _is_idle(folder: Path, *, cutoff: float) -> bool:
    """Report whether a folder holds files and nothing in it changed after a time.

    An open session can own an empty folder that its transcript does not name
    yet, and removing one frees nothing. A folder that cannot be checked is not idle.
    """
    errors: list[OSError] = []
    holds_files = False
    try:
        if folder.lstat().st_mtime > cutoff:
            return False
        for parent, subfolders, files in folder.walk(on_error=errors.append):
            holds_files = holds_files or bool(files)
            if any((parent / name).lstat().st_mtime > cutoff for name in (*subfolders, *files)):
                return False
    except OSError:
        return False
    return holds_files and not errors


@once_per_run
def idle_session_folders(settings: PluginSettings) -> list[Path]:
    """List the temp folders of sessions that ended and have no recent activity.

    A deletion that fails part way makes a folder look active, so a second scan
    would leave it out and count it as freed.

    Args:
        settings: The plugin's settings for this run.

    Returns:
        list[Path]: Each session folder that no open session uses.

    Raises:
        SessionReadError: If purger cannot tell which folders are in use.
        OSError: If the temp folder cannot be listed.
    """
    # Read the clock first, so a file written during the scan counts as recent.
    cutoff = time.time() - settings.get_integer("idle_days") * _SECONDS_PER_DAY
    in_use = keys_in_use(claude_home())
    return [
        folder
        for parent in _real_folders(claude_temp_folder())
        for folder in _subfolders(parent)
        if (key := session_folder_key(folder)) is not None
        and key not in in_use
        and _is_idle(folder, cutoff=cutoff)
    ]


def claude_temp_folder_is_deletable() -> bool:
    """Report whether Claude Code has a temp folder here that purger may delete from."""
    return claude_temp_folder() in deletable_temp_roots()


PLUGIN = Plugin(
    name="claude-code",
    description="Claude Code temp folders of past sessions",
    skip_unless=claude_temp_folder_is_deletable,
    settings=(
        Setting(
            name="idle_days",
            value_type=int,
            default=2,
            description="Leave a session's temp folder alone when a file in it changed this many days ago or fewer.",
            validate=at_least(1),
        ),
    ),
    actions=(
        Action(
            name="temp",
            label="temp folders of idle sessions",
            risk_level=RiskLevel.CAUTION,
            is_recoverable=False,
            description=(
                "Remove temp folders of Claude Code sessions with no recent activity, such as "
                "scratch files and task output. They cannot be recovered."
            ),
            cleanup=DeletePaths(found_by=idle_session_folders),
        ),
    ),
)
