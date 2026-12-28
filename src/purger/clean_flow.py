"""Decide which cleanup actions run, based on risk tier and user flags."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from nclutils.strings import human_size

from purger.cleanup_menu import Candidate, CleanupMenu, CleanupRow, RowGroup, build_menu
from purger.details import printable
from purger.plugin import RiskLevel
from purger.registry import ProcessTable, is_busy
from purger.reports import ActionReport, PluginReport, Status, sum_known


@dataclass(frozen=True, kw_only=True)
class CleanOptions:
    """User flags that shape a clean run.

    Attributes:
        dangerous: Allow DANGEROUS actions to be offered.
        dry_run: Plan only; never approve or run anything.
        yes: Approve every SAFE action. Never affects CAUTION or DANGEROUS.
        interactive: Whether a human can answer prompts. Defaults to False so a
            caller that forgets to set it never gets prompts it cannot answer.
    """

    dangerous: bool = False
    dry_run: bool = False
    yes: bool = False
    interactive: bool = False


# Let a person pick rows from a menu. None means that they left without a choice.
type ChooseRows = Callable[[CleanupMenu], Collection[CleanupRow] | None]


def safe_prompt(items: list[tuple[str, ActionReport]]) -> str:
    """Build the single confirmation text for all SAFE actions.

    The prompt names tools rather than actions, so users never need to know
    which commands purger runs. A tool is marked `(sudo)` when any of its
    actions runs with sudo, so the user knows before agreeing to the batch.
    """
    sudo_tools: dict[str, bool] = {}
    for plugin, report in items:
        sudo_tools[plugin] = sudo_tools.get(plugin, False) or report.action.runs_with_sudo
    names = ", ".join(
        f"{plugin} (sudo)" if needs_sudo else plugin for plugin, needs_sudo in sudo_tools.items()
    )
    text = f"Run safe cleanups for {names}"
    sizes = [report.size_bytes for _, report in items]
    total = sum_known(sizes) if None not in sizes else None
    if total is not None:
        text += f" (about {human_size(total)})"
    return f"{text}?"


def _action_text(plugin_name: str, report: ActionReport) -> str:
    """Say what an action removes, how much, and at what cost, without a final period.

    The help sentence explains the cost in plain words, so it stands in for the
    action name.
    """
    action = report.action
    text = plugin_name
    if report.size_bytes is not None:
        # Before the help, which can hold several sentences the size must not attach to.
        text += f" (about {human_size(report.size_bytes)})"
    text += f": {action.description.strip().rstrip('.')}"
    if report.found_arguments and report.details:
        # The person must see which items the command names before agreeing to it.
        text += f". It covers: {', '.join(printable(row.label) for row in report.details)}"
    return text


def risky_prompt(plugin_name: str, report: ActionReport) -> str:
    """Build the per-action confirmation text for a CAUTION or DANGEROUS action."""
    text = _action_text(plugin_name, report=report)
    if report.action.risk_level is RiskLevel.DANGEROUS:
        text += ". This may permanently delete data"
    if report.action.runs_with_sudo:
        text += ". Requires sudo"
    return f"{text}. Continue?"


def dangerous_prompt(rows: Sequence[CleanupRow]) -> str:
    """Build the last question about every DANGEROUS row that a person selected."""
    lines = [
        f"  {_action_text(row.name, report=report)}."
        f"{' Requires sudo.' if report.action.runs_with_sudo else ''}"
        for row in rows
        for report in row.reports
    ]
    return "\n\n".join(["These cleanups can permanently delete data:", *lines, "Continue?"])


def offered_menu(candidates: Sequence[Candidate], opts: CleanOptions) -> CleanupMenu:
    """Build the choices a person gets, leaving out what the flags already approved.

    Args:
        candidates: The actions that can run, from `find_candidates`.
        opts: User flags.

    Returns:
        CleanupMenu: The rows to choose from, and the rows that `--yes` approved.
    """
    return build_menu(candidates, safe_is_approved=opts.yes)


def plan_clean(
    candidates: Sequence[Candidate],
    opts: CleanOptions,
    *,
    confirm: Callable[[str], bool],
    sudo_ready: Callable[[], bool],
    choose: ChooseRows | None = None,
) -> list[ActionReport]:
    """Decide which actions run and set a status on every other action.

    Centralizing the decision enforces one safety rule: `--yes` or a
    non-interactive run can never approve a CAUTION or DANGEROUS action.

    Args:
        candidates: The actions that can run, from `find_candidates`.
        opts: User flags.
        confirm: Ask a yes/no question. It may raise KeyboardInterrupt to stop the run.
        sudo_ready: Report whether sudo can run without a prompt.
        choose: Let a person pick every action at once, in place of the questions.
            It is called only in an interactive run that is not a dry run. It may
            raise KeyboardInterrupt to stop the run.

    Returns:
        list[ActionReport]: Approved actions in plugin order; their status stays None.
    """
    if opts.dry_run:
        for entry in candidates:
            entry.report.status = Status.PLANNED
        return []

    if choose is not None and opts.interactive:
        approved = _decide_by_choice(candidates, opts=opts, confirm=confirm, choose=choose)
    else:
        approved = _decide_by_questions(
            candidates, opts=opts, confirm=confirm, sudo_ready=sudo_ready
        )
    approved_ids = {id(report) for report in approved}
    for entry in candidates:
        if id(entry.report) not in approved_ids and entry.report.status is None:
            entry.report.status = Status.DECLINED
    return [entry.report for entry in candidates if id(entry.report) in approved_ids]


def _decide_by_choice(
    candidates: Sequence[Candidate],
    opts: CleanOptions,
    *,
    confirm: Callable[[str], bool],
    choose: ChooseRows,
) -> list[ActionReport]:
    """Resolve every action from one selection, asking again only about DANGEROUS ones."""
    menu = offered_menu(candidates, opts=opts)
    choice = choose(menu)
    if choice is None:
        return []
    # Only rows that were offered count, whatever the caller returns.
    chosen = [row for row in menu.rows if row in choice]
    dangerous = [row for row in chosen if row.group is RowGroup.DANGEROUS]
    if dangerous and not confirm(dangerous_prompt(dangerous)):
        chosen = [row for row in chosen if row.group is not RowGroup.DANGEROUS]
    return [report for row in (*menu.approved, *chosen) for report in row.reports]


def _decide_by_questions(
    candidates: Sequence[Candidate],
    opts: CleanOptions,
    *,
    confirm: Callable[[str], bool],
    sudo_ready: Callable[[], bool],
) -> list[ActionReport]:
    """Resolve the SAFE group with one question and every other action with its own."""
    approved: list[Candidate] = []
    safe = [e for e in candidates if e.report.action.risk_level is RiskLevel.SAFE]
    if safe:
        approved.extend(_decide_safe(safe=safe, opts=opts, confirm=confirm, sudo_ready=sudo_ready))

    for risk_level in (RiskLevel.CAUTION, RiskLevel.DANGEROUS):
        for entry in (e for e in candidates if e.report.action.risk_level is risk_level):
            if opts.interactive and confirm(
                risky_prompt(entry.plugin_report.plugin.name, report=entry.report)
            ):
                approved.append(entry)
            else:
                entry.report.status = Status.DECLINED

    return [entry.report for entry in approved]


def _decide_safe(
    safe: list[Candidate],
    opts: CleanOptions,
    *,
    confirm: Callable[[str], bool],
    sudo_ready: Callable[[], bool],
) -> list[Candidate]:
    """Resolve the SAFE group and return the approved entries."""
    if opts.yes:
        granted = True
    elif opts.interactive:
        granted = confirm(safe_prompt([(e.plugin_report.plugin.name, e.report) for e in safe]))
    else:
        granted = False

    if not granted:
        for entry in safe:
            entry.report.status = Status.DECLINED
        return []

    if opts.interactive:
        return safe

    approved: list[Candidate] = []
    sudo_ok: bool | None = None
    for entry in safe:
        if entry.report.action.runs_with_sudo:
            if sudo_ok is None:
                sudo_ok = sudo_ready()
            if not sudo_ok:
                entry.report.status = Status.SKIPPED
                continue
        approved.append(entry)
    return approved


def _nothing_to_clean(action_report: ActionReport, plugin_report: PluginReport) -> bool:
    """Judge emptiness by the action's own size, falling back to the plugin total size."""
    if action_report.size_bytes is not None:
        return action_report.size_bytes == 0
    return plugin_report.total_size_bytes == 0


def find_candidates(
    reports: list[PluginReport], opts: CleanOptions, *, on_busy: Callable[[Candidate], None]
) -> list[Candidate]:
    """Set a status on every action that cannot run and return the ones up for approval.

    Args:
        reports: Measured plugin reports.
        opts: User flags.
        on_busy: Receives each action that is skipped because its tool is running.

    Returns:
        list[Candidate]: The actions that can run, in plugin order.
    """
    candidates: list[Candidate] = []
    processes = ProcessTable()
    for plugin_report in reports:
        for action_report in plugin_report.actions:
            if action_report.action.risk_level is RiskLevel.DANGEROUS and not opts.dangerous:
                action_report.status = Status.DECLINED
            elif action_report.unsafe_reason is not None:
                action_report.status = Status.SKIPPED
                action_report.error = action_report.unsafe_reason
            elif _nothing_to_clean(action_report=action_report, plugin_report=plugin_report):
                action_report.status = Status.NOTHING_TO_CLEAN
            elif is_busy(action_report.action, processes=processes):
                action_report.skip_as_busy()
                on_busy(Candidate(plugin_report=plugin_report, report=action_report))
            else:
                candidates.append(Candidate(plugin_report=plugin_report, report=action_report))
    return candidates
