"""Report types describing what purger measured and did."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from nclutils.strings import human_size

from purger.plugin import Action, Plugin, PluginSettings, SizeBreakdownRow


class Status(StrEnum):
    """Outcome of one action."""

    DONE = "done"
    FAILED = "failed"
    DECLINED = "declined"
    SKIPPED = "skipped"
    NOTHING_TO_CLEAN = "nothing_to_clean"
    PLANNED = "planned"


class SkipReason(StrEnum):
    """Why a plugin was left out of a run."""

    PLATFORM = "platform"
    MISSING_BINARY = "missing_binary"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"
    NOT_CONFIGURED = "not_configured"


@dataclass
class ActionReport:
    """Measured size and outcome of one action.

    `unsafe_reason` says why the action must not run, such as a tool that names
    the home folder as its cache, or is None when nothing blocks it.
    `found_arguments` holds what the command's `arguments_from` returned.
    """

    action: Action
    size_bytes: int | None
    resolved_paths: list[Path]
    status: Status | None = None
    error: str | None = None
    details: list[SizeBreakdownRow] = field(default_factory=list)
    unsafe_reason: str | None = None
    found_arguments: tuple[str, ...] = ()

    def skip_as_busy(self) -> None:
        """Record that the action does not run because its tool could be using the files."""
        self.status = Status.SKIPPED
        self.error = "busy"

    @property
    def command_argv(self) -> tuple[str, ...] | None:
        """Return the whole command to run, or None when there is none to run.

        A command that needs found arguments and has none must not run, since
        without them it could act on more than was measured.
        """
        command = self.action.cleanup_command
        if command is None or (command.arguments_from is not None and not self.found_arguments):
            return None
        return (*command.argv, *self.found_arguments)


@dataclass(kw_only=True)
class PluginReport:
    """Measured total size of one plugin and the reports of its actions.

    `settings` holds the plugin's settings for this run, so re-measuring after
    a cleanup sizes the plugin the same way.
    """

    plugin: Plugin
    total_size_bytes: int | None
    actions: list[ActionReport]
    settings: PluginSettings
    freed_bytes: int | None = None
    after_bytes: int | None = None


@dataclass(frozen=True)
class SkippedPlugin:
    """A plugin that was not run, with the reason.

    `is_busy` says that its tool was running, one of the causes that share `UNAVAILABLE`.
    """

    name: str
    reason: SkipReason
    is_busy: bool = False


def size_text(size: int | None) -> str:
    """Format a size the same way in every table, prompt, and screen.

    Args:
        size: The size in bytes, or None when unknown.

    Returns:
        str: The readable size, or `?` when unknown.
    """
    return "?" if size is None else human_size(size)


def sum_known(values: Iterable[int | None]) -> int | None:
    """Sum the known sizes so a report can show a total despite unmeasured parts.

    Args:
        values: Sizes in bytes, with None for unknown.

    Returns:
        int | None: The sum of known sizes, or None when none is known.
    """
    known = [value for value in values if value is not None]
    return sum(known) if known else None
