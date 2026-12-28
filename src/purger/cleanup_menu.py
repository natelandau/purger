"""Turn the cleanups that can run into the rows a person chooses from."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from purger.details import largest_first
from purger.plugin import RiskLevel, SizeBreakdownRow
from purger.reports import ActionReport, PluginReport, size_text, sum_known


@dataclass(frozen=True, eq=False)
class Candidate:
    """One action that can run, with the plugin it belongs to."""

    plugin_report: PluginReport
    report: ActionReport


class RowGroup(StrEnum):
    """What a cleanup costs, in the order the groups are shown.

    From what costs least to lose, to what costs most.
    """

    SAFE = "Safe, rebuilt automatically"
    RECOVERABLE = "Downloads or rebuilds later"
    NOT_RECOVERABLE = "Cannot be recovered"
    DANGEROUS = "Dangerous"
    BUSY = "Skipped, the app is running"


_GROUP_ORDER = {group: place for place, group in enumerate(RowGroup)}


@dataclass(frozen=True)
class SelectionSize:
    """The space that some cleanups free, as far as it is known.

    Attributes:
        known_bytes: The sum of the known sizes, or None when no size is known.
        is_complete: Whether every size is known.
    """

    known_bytes: int | None
    is_complete: bool

    @property
    def text(self) -> str:
        """Format the size, with `+` when more space of unknown size comes on top."""
        text = size_text(self.known_bytes)
        return text if self.is_complete or self.known_bytes is None else f"{text}+"


@dataclass(frozen=True, eq=False)
class CleanupRow:
    """One line that a person selects: a risky action, or all SAFE actions of one tool."""

    group: RowGroup
    plugin_report: PluginReport
    reports: tuple[ActionReport, ...]

    @property
    def name(self) -> str:
        """Return the name of the tool."""
        return self.plugin_report.plugin.name

    @property
    def label(self) -> str:
        """Name what the row removes."""
        return ", ".join(report.action.label for report in self.reports)

    @property
    def needs_sudo(self) -> bool:
        """Report whether any cleanup of the row runs as root."""
        return any(report.action.runs_with_sudo for report in self.reports)

    @property
    def size(self) -> SelectionSize:
        """Return the space that the row frees."""
        return selection_size([self])

    @property
    def size_limit(self) -> int | None:
        """Return the most space the row can free, when its size is unknown but its tool's is not."""
        unknown = [report.action for report in self.reports if report.size_bytes is None]
        if not unknown or any(action.adds_to_plugin_total_size for action in unknown):
            return None
        return self.plugin_report.total_size_bytes or None


@dataclass(frozen=True, eq=False)
class BusyRow:
    """A tool that purger leaves out because it is running, which nobody can select.

    Attributes:
        name: The name of the tool.
        label: The apps that are running, or what the tool would clean.
        size: The space that the tool would free if it did not run.
        items: The size of each app.
    """

    name: str
    label: str
    size: SelectionSize = SelectionSize(known_bytes=None, is_complete=False)
    items: tuple[SizeBreakdownRow, ...] = ()
    group: ClassVar[RowGroup] = RowGroup.BUSY


@dataclass(frozen=True, eq=False)
class CleanupMenu:
    """The choices of one run.

    Attributes:
        rows: What a person can select, in display order.
        approved: SAFE rows that run without being selected, because of `--yes`.
    """

    rows: tuple[CleanupRow, ...]
    approved: tuple[CleanupRow, ...]


def selection_size(rows: Iterable[CleanupRow]) -> SelectionSize:
    """Add up the space that rows free together.

    Two actions of one tool can remove the same data, such as a prune and a
    full wipe, so together they never count for more than the tool's own total
    size. An action marked `adds_to_plugin_total_size` holds data of its own,
    so it counts in full and never raises the limit of the others.

    Args:
        rows: The rows to add up.

    Returns:
        SelectionSize: The known space, and whether it is all of it.
    """
    tools: dict[int, tuple[PluginReport, list[ActionReport]]] = {}
    for row in rows:
        _, selected = tools.setdefault(id(row.plugin_report), (row.plugin_report, []))
        selected.extend(row.reports)
    if not tools:
        return SelectionSize(known_bytes=0, is_complete=True)

    freed: list[int | None] = []
    for plugin_report, selected in tools.values():
        shared = sum_known(_sizes(selected, adds_to_total=False))
        total = plugin_report.total_size_bytes
        if shared is not None and total is not None:
            added = sum_known(_sizes(plugin_report.actions, adds_to_total=True)) or 0
            shared = min(shared, total - added)
        freed += [shared, *_sizes(selected, adds_to_total=True)]
    return SelectionSize(
        known_bytes=sum_known(freed),
        is_complete=all(
            report.size_bytes is not None for _, selected in tools.values() for report in selected
        ),
    )


def _sizes(reports: Iterable[ActionReport], *, adds_to_total: bool) -> list[int | None]:
    """Return the sizes of the actions that do, or do not, add to their tool's total size."""
    return [
        report.size_bytes
        for report in reports
        if report.action.adds_to_plugin_total_size is adds_to_total
    ]


def _risky_group(report: ActionReport) -> RowGroup:
    if report.action.risk_level is RiskLevel.DANGEROUS:
        return RowGroup.DANGEROUS
    return RowGroup.RECOVERABLE if report.action.is_recoverable else RowGroup.NOT_RECOVERABLE


def _display_order(row: CleanupRow) -> tuple[int, tuple[bool, int, str]]:
    return _GROUP_ORDER[row.group], largest_first(size=row.size.known_bytes, name=row.name)


def busy_rows(busy: Iterable[Candidate]) -> tuple[BusyRow, ...]:
    """Join the busy actions of each tool in one row.

    Args:
        busy: The actions that cannot run because their app is running.

    Returns:
        tuple[BusyRow, ...]: One row for each tool, in the order given.
    """
    tools: dict[int, list[Candidate]] = {}
    for entry in busy:
        tools.setdefault(id(entry.plugin_report), []).append(entry)
    rows: list[BusyRow] = []
    for entries in tools.values():
        row = CleanupRow(
            group=RowGroup.BUSY,
            plugin_report=entries[0].plugin_report,
            reports=tuple(entry.report for entry in entries),
        )
        items = tuple(
            SizeBreakdownRow(label=report.action.label, size_bytes=report.size_bytes)
            for report in row.reports
        )
        rows.append(BusyRow(name=row.name, label=row.label, size=row.size, items=items))
    return tuple(rows)


def build_menu(candidates: Sequence[Candidate], *, safe_is_approved: bool) -> CleanupMenu:
    """Build the rows that a person chooses from.

    Args:
        candidates: The actions that can run.
        safe_is_approved: Whether `--yes` already approved the SAFE actions.

    Returns:
        CleanupMenu: The rows, grouped by cost with the largest first.
    """
    risky: list[CleanupRow] = []
    safe_reports: dict[int, tuple[PluginReport, list[ActionReport]]] = {}
    for candidate in candidates:
        plugin_report, report = candidate.plugin_report, candidate.report
        if report.action.risk_level is RiskLevel.SAFE:
            safe_reports.setdefault(id(plugin_report), (plugin_report, []))[1].append(report)
        else:
            risky.append(
                CleanupRow(
                    group=_risky_group(report), plugin_report=plugin_report, reports=(report,)
                )
            )
    safe = [
        CleanupRow(group=RowGroup.SAFE, plugin_report=plugin_report, reports=tuple(reports))
        for plugin_report, reports in safe_reports.values()
    ]
    return CleanupMenu(
        rows=tuple(sorted(risky if safe_is_approved else risky + safe, key=_display_order)),
        approved=tuple(sorted(safe, key=_display_order)) if safe_is_approved else (),
    )
