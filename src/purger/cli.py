"""Command line interface: the `info` and `clean` commands."""

import json
import os
import sys
from collections.abc import Callable, Collection, Iterable, Sequence
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from enum import IntEnum
from functools import partial
from typing import Annotated, Any

from cyclopts import App, CycloptsError, Parameter
from nclutils import pp
from nclutils.strings import strip_ansi
from rich.prompt import Confirm
from rich.text import Text

from purger import __version__
from purger.clean_flow import CleanOptions, find_candidates, offered_menu, plan_clean
from purger.cleanup_menu import BusyRow, Candidate, CleanupMenu, CleanupRow, busy_rows
from purger.concurrency import map_as_completed
from purger.config import FALSY_VALUES, Config, ConfigError, load_config
from purger.details import largest_first, printable
from purger.execution import execute, mark_unfinished, record_freed
from purger.help_text import (
    APP_HELP,
    CLEAN_EPILOGUE,
    CLEAN_HELP,
    INFO_EPILOGUE,
    INFO_HELP,
    build_epilogue,
)
from purger.measure_display import MeasureDisplay
from purger.output import (
    action_summary,
    clean_document,
    error_document,
    info_document,
    render_plugin_details,
    render_results,
    render_table,
    render_total,
)
from purger.plugin import Plugin, RiskLevel, reset_run_caches
from purger.registry import (
    UnknownPluginError,
    busy_warning,
    check_plugins,
    discover_plugins,
    select_plugins,
)
from purger.reports import (
    ActionReport,
    PluginReport,
    SkippedPlugin,
    SkipReason,
    Status,
)
from purger.runner import sudo_ready
from purger.selection_state import SelectionState
from purger.sizing import measure_plugin
from purger.styles import styled_tier
from purger.terminal_screen import (
    ScreenOutcome,
    discard_typed_ahead,
    run_screen,
    terminal_can_show_screen,
)


class ExitCode(IntEnum):
    """Process exit codes, part of the CLI's public contract."""

    OK = 0
    ACTION_FAILED = 1
    USAGE = 2
    INTERRUPTED = 130


_ROOT_MESSAGE = (
    "purger must not run as root. Run it as your normal user: "
    "it asks for sudo only for the actions that need it."
)

NOTHING_TO_CLEAN = "Nothing to clean."
TERMINAL_LOST = "Lost the terminal."
ALL_CLEANUPS = "all cleanups"
# One cleanup is one yes/no question, which needs no list
_MIN_ROWS_FOR_SCREEN = 2
NOTHING_ELSE_TO_CLEAN = "Nothing else to clean."

# Verbosity given before the command name (`purger -v clean`), added to the command's own.
_GLOBAL_VERBOSITY: ContextVar[int] = ContextVar("purger_global_verbosity", default=0)

app = App(
    name="purger",
    version=__version__,
    help=APP_HELP,
    help_format="markdown",
    default_parameter=Parameter(negative=(), show_default=False),
)

PluginNames = Annotated[
    str,
    Parameter(help="Plugin names to include, such as `uv brew`. Omit to include every plugin."),
]
DangerousFlag = Annotated[
    bool,
    Parameter(help="Include `dangerous` actions, which can delete data for good."),
]
JsonFlag = Annotated[
    bool,
    Parameter(
        name="--json",
        help="Print exactly one JSON document on stdout instead of tables and messages.",
    ),
]
VerboseFlag = Annotated[
    int,
    Parameter(
        name=["-v", "--verbose"],
        count=True,
        help="Show more detail, such as tool output. Repeat for more (`-vv`).",
    ),
]


@dataclass
class _Scan:
    """Measured plugins plus the plugins left out of the run."""

    reports: list[PluginReport]
    skipped: list[SkippedPlugin]


def attach_plugin_catalog() -> None:
    """Add the plugin list generated from the registry to every help page.

    Discovery runs here rather than at import, so importing the CLI and the
    root refusal never depend on plugin modules loading.
    """
    plugins = list(discover_plugins().values())
    catalog = build_epilogue(static="", plugins=plugins)
    app.help_epilogue = catalog
    app.meta.help_epilogue = catalog
    app["info"].help_epilogue = build_epilogue(static=INFO_EPILOGUE, plugins=plugins)
    app["clean"].help_epilogue = build_epilogue(static=CLEAN_EPILOGUE, plugins=plugins)


def confirm(message: str) -> bool:
    """Ask a yes/no question so a person approves each risky step.

    The question has no default, so pressing Enter alone never approves a
    cleanup. Closing input with Ctrl-D is raised as an interrupt so it stops the
    run the same way Ctrl-C does. Keys typed before the question shows are
    dropped, so they never answer it.

    Args:
        message: The question to show.

    Returns:
        bool: True only when the user answered yes.

    Raises:
        KeyboardInterrupt: If the user closed input instead of answering, or the terminal went away.
    """
    console = pp.console()
    # A question on a redirected stdout lands in the file and leaves the user waiting blind.
    if not console.is_terminal:
        console = pp.err_console()
    if sys.stdin.isatty():
        try:
            discard_typed_ahead()
        except OSError as exc:
            pp.error(TERMINAL_LOST)
            raise KeyboardInterrupt from exc
    # Consecutive questions wrap across several lines, so a blank line keeps each one distinct.
    console.print()
    try:
        # Text, not a str, so square brackets in plugin descriptions are never read as markup.
        return Confirm.ask(Text(message), console=console)
    except EOFError as exc:
        raise KeyboardInterrupt from exc


def choose_on_screen(
    menu: CleanupMenu, *, busy: Sequence[BusyRow] = ()
) -> Collection[CleanupRow] | None:
    """Let a person select every cleanup of the run on one screen.

    Args:
        menu: The choices of this run.
        busy: The tools to list as skipped.

    Returns:
        Collection[CleanupRow] | None: The selected rows, or None when the person quit.

    Raises:
        KeyboardInterrupt: If the person pressed Ctrl-C, or the terminal went away.
    """
    state = SelectionState(menu, busy=busy)
    try:
        outcome = run_screen(state)
    except (EOFError, OSError) as exc:
        pp.error(TERMINAL_LOST)
        raise KeyboardInterrupt from exc
    if outcome is ScreenOutcome.INTERRUPT:
        raise KeyboardInterrupt
    return state.selected_rows if outcome is ScreenOutcome.APPLY else None


def _reason_text(reason: SkipReason) -> str:
    match reason:
        case SkipReason.PLATFORM:
            return f"not supported on {sys.platform}"
        case SkipReason.MISSING_BINARY:
            return "its tool is not installed"
        case SkipReason.UNAVAILABLE:
            return "its tool is not available or is busy (for example, not running, or running now)"
        case SkipReason.DISABLED:
            return "turned off by the skip setting in the config file"
        case SkipReason.NOT_CONFIGURED:
            return "it needs settings in the config file, such as search paths"


def _emit_json(document: dict[str, Any]) -> None:
    """Write a JSON document to stdout without rich, so it is never wrapped or styled."""
    sys.stdout.write(json.dumps(document, indent=2) + "\n")


def _error(code: str, message: str, *, exit_code: ExitCode, json_output: bool) -> int:
    if json_output:
        _emit_json(error_document(code=code, message=message))
    else:
        pp.error(message)
    return exit_code


def _measure(
    plugins: Sequence[Plugin],
    *,
    dangerous: bool,
    display: MeasureDisplay | None,
    config: Config,
    with_details: bool = False,
) -> list[PluginReport]:
    """Measure plugins concurrently, keeping results in plugin order.

    Plugins spend most of their time waiting on tool commands, so measuring
    them side by side shortens the wait.
    """
    results: dict[int, PluginReport] = {}
    for index, report in map_as_completed(
        lambda plugin: measure_plugin(
            plugin,
            include_dangerous=dangerous,
            settings=config.settings_for(plugin),
            with_details=with_details,
        ),
        items=plugins,
    ):
        results[index] = report
        if display is not None:
            display.finish(name=plugins[index].name, result=report)
    return [report for _, report in sorted(results.items())]


def _scan(
    names: Sequence[str],
    *,
    dangerous: bool,
    config: Config,
    show_progress: bool,
    with_details: bool,
) -> _Scan:
    """Select and check plugins, then measure those that can run here.

    With progress shown, a spinner runs while plugins are checked, and only
    plugins that can run get a live measuring row.

    Raises:
        UnknownPluginError: If a requested plugin name is not registered.
    """
    selection = select_plugins(
        registry=discover_plugins(), names=names, skip=frozenset(config.skip)
    )
    checking = (
        pp.step("Checking which plugins can run", ephemeral=True)
        if show_progress
        else nullcontext()
    )
    with checking:
        usable, skipped = check_plugins(selection.plugins, settings_for=config.settings_for)
    skipped.extend(selection.disabled)
    display = MeasureDisplay([p.name for p in usable]) if show_progress else nullcontext()
    with display as live:
        reports = _measure(
            usable, dangerous=dangerous, display=live, config=config, with_details=with_details
        )
    return _Scan(reports=reports, skipped=skipped)


def _begin(
    names: Sequence[str],
    *,
    dangerous: bool,
    json_output: bool,
    verbose: int,
    needs_details: bool = False,
) -> _Scan | int:
    """Configure output and measure the selected plugins.

    Returns:
        _Scan | int: The measurements, or an exit code when the run cannot continue.
    """
    pp.configure(verbosity=verbose, quiet=json_output)
    try:
        config = load_config(discover_plugins())
    except ConfigError as exc:
        return _error(
            code="config_error",
            message=str(exc),
            exit_code=ExitCode.USAGE,
            json_output=json_output,
        )
    for warning in config.warnings:
        pp.warning(warning)
    try:
        return _scan(
            names,
            dangerous=dangerous,
            config=config,
            show_progress=not json_output,
            with_details=verbose > 0 or json_output or needs_details,
        )
    except UnknownPluginError as exc:
        return _error(
            code="unknown_plugin",
            message=str(exc),
            exit_code=ExitCode.USAGE,
            json_output=json_output,
        )
    except KeyboardInterrupt:
        return _error(
            code="interrupted",
            message="Interrupted while measuring caches. Nothing was cleaned.",
            exit_code=ExitCode.INTERRUPTED,
            json_output=json_output,
        )


def _report_skipped(
    skipped: list[SkippedPlugin], *, names: Sequence[str], list_unnamed: bool
) -> None:
    """Warn about named plugins that cannot run here, and optionally list the rest.

    A named plugin was asked for, so its absence is always worth a warning. The
    others are routine on any machine and are listed only on request.
    """
    requested = set(names)
    unnamed: list[str] = []
    for item in skipped:
        if item.name in requested:
            pp.warning(f"{item.name} is not available on this machine: {_reason_text(item.reason)}")
        else:
            unnamed.append(f"{item.name}: {_reason_text(item.reason)}")
    if list_unnamed and unnamed:
        pp.info("Skipped plugins:", details=unnamed)


def _print_table(reports: list[PluginReport]) -> None:
    if reports:
        pp.console().print(render_table(reports))
    else:
        pp.info("No supported caches found on this machine.")


def _labeled(
    reports: list[PluginReport], *, separator: str = "/"
) -> Iterable[tuple[str, ActionReport]]:
    for plugin_report in reports:
        for action_report in plugin_report.actions:
            yield (
                f"{plugin_report.plugin.name}{separator}{action_report.action.name}",
                action_report,
            )


def _warn_unsafe(reports: list[PluginReport]) -> None:
    """Name each action that will not run because its cache folder is not safe to clean."""
    for label, report in _labeled(reports):
        if report.unsafe_reason is not None:
            pp.warning(f"Skipped {label}: {report.unsafe_reason}")


def _warn_not_run(reports: list[PluginReport]) -> None:
    """Explain which actions a non-interactive run left alone, and why."""
    safe: list[str] = []
    risky: list[str] = []
    sudo: list[str] = []
    for label, report in _labeled(reports):
        # Every other skip records its reason in `error` and is reported on its own.
        if report.status is Status.SKIPPED and report.error is None:
            sudo.append(label)
        elif report.status is Status.DECLINED:
            (safe if report.action.risk_level is RiskLevel.SAFE else risky).append(label)
    if safe:
        pp.warning(f"Not run because purger cannot prompt here (pass --yes): {', '.join(safe)}")
    if risky:
        pp.warning(f"Not run because they need an interactive confirmation: {', '.join(risky)}")
    if sudo:
        pp.warning(f"Not run because sudo needs a password: {', '.join(sudo)}")


def _print_plan(reports: list[PluginReport]) -> None:
    planned = [(label, r) for label, r in _labeled(reports) if r.status is Status.PLANNED]
    if not planned:
        skipped = any(r.status is Status.SKIPPED for _, r in _labeled(reports))
        pp.info(NOTHING_ELSE_TO_CLEAN if skipped else NOTHING_TO_CLEAN)
        return
    for label, report in planned:
        pp.dryrun(
            Text.assemble(
                label, " (", styled_tier(report.action.risk_level), f"): {action_summary(report)}"
            )
        )


def _print_overview(reports: list[PluginReport], *, verbosity: int, by_action: bool) -> None:
    """Print the table, or at `-v` a section per plugin, largest first, then the total."""
    if verbosity == 0 or not reports:
        _print_table(reports)
        return
    console = pp.console()
    for report in sorted(
        reports, key=lambda r: largest_first(size=r.total_size_bytes, name=r.plugin.name)
    ):
        console.print(render_plugin_details(report, verbosity=verbosity, by_action=by_action))
        console.print()
    console.print(render_total(reports))


def _printable_error(error: str) -> str:
    """Make a failure safe to print, since it can hold names from the disk and tool output."""
    lines = strip_ansi(error).expandtabs().replace("\r\n", "\n").split("\n")
    return "\n".join(printable(line) for line in lines)


def _print_results(reports: list[PluginReport], ran: list[PluginReport]) -> None:
    if not ran:
        pp.info("Nothing was cleaned.")
        return
    pp.console().print(render_results(ran))
    for label, report in _labeled(reports, separator=": "):
        if report.status is Status.FAILED:
            pp.error(f"{label} failed: {_printable_error(report.error or 'unknown error')}")


def _show_clean(scan: _Scan, *, json_output: bool, show: Callable[[], None]) -> None:
    """Emit the clean document for agents, or call show to tell a person the outcome."""
    if json_output:
        _emit_json(clean_document(reports=scan.reports, skipped=scan.skipped))
    else:
        show()


def _decide(
    scan: _Scan,
    opts: CleanOptions,
    *,
    names: Sequence[str],
    json_output: bool,
    verbosity: int,
    may_open_screen: bool,
) -> list[ActionReport]:
    """Show what was measured, then let a person or the flags decide which actions run.

    Everything prints before the screen opens, so nothing draws over it. The screen
    itself lists the tools that are running, because it covers earlier output.

    Raises:
        KeyboardInterrupt: If the person stopped the run.
    """
    busy: list[Candidate] = []
    candidates = find_candidates(scan.reports, opts=opts, on_busy=busy.append)
    row_count = len(offered_menu(candidates, opts=opts).rows)
    opens_screen = may_open_screen and row_count >= _MIN_ROWS_FOR_SCREEN

    # The screen lists every size itself, so only the longer `-v` sections come before it.
    if not json_output and (verbosity > 0 or not opens_screen):
        _print_overview(scan.reports, verbosity=verbosity, by_action=True)
    _report_skipped(scan.skipped, names=names, list_unnamed=verbosity > 0 and not json_output)
    _warn_unsafe(scan.reports)
    if opens_screen:
        skipped = [
            BusyRow(name=item.name, label=ALL_CLEANUPS) for item in scan.skipped if item.is_busy
        ]
        choose = partial(choose_on_screen, busy=(*busy_rows(busy), *skipped))
    else:
        choose = None
        for entry in busy:
            pp.warning(
                busy_warning(f"{entry.plugin_report.plugin.name}/{entry.report.action.name}")
            )

    return plan_clean(
        candidates,
        opts=opts,
        confirm=confirm,
        sudo_ready=sudo_ready,
        choose=choose,
    )


def _run_approved(
    scan: _Scan,
    approved: list[ActionReport],
    *,
    dangerous: bool,
    json_output: bool,
    verbose: bool,
    interactive: bool,
) -> int:
    """Run approved actions, report the outcome, and choose the exit code."""
    execution = execute(
        reports=scan.reports,
        approved=approved,
        verbose=verbose and not json_output,
        interactive=interactive,
    )
    interrupted = execution.interrupted or record_freed(
        execution.ran, dangerous=dangerous, show_progress=not json_output
    )
    _show_clean(
        scan,
        json_output=json_output,
        show=lambda: _print_results(reports=scan.reports, ran=execution.ran),
    )

    if interrupted:
        pp.warning("Interrupted. The remaining work was skipped.")
        return ExitCode.INTERRUPTED
    if any(report.status is Status.FAILED for report in approved):
        return ExitCode.ACTION_FAILED
    return ExitCode.OK


@app.meta.default
def _launcher(
    *tokens: Annotated[str, Parameter(show=False, allow_leading_hyphen=True)],
    verbose: VerboseFlag = 0,
) -> int:
    """Accept -v/--verbose before the command name, then run the command."""
    token = _GLOBAL_VERBOSITY.set(verbose)
    try:
        return app(tokens)
    finally:
        _GLOBAL_VERBOSITY.reset(token)


@app.command(help=INFO_HELP)
def info(
    *plugins: PluginNames,
    dangerous: DangerousFlag = False,
    json_output: JsonFlag = False,
    verbose: VerboseFlag = 0,
) -> int:
    """Show cached data per plugin so users can decide what to clean.

    Args:
        plugins: Plugin names to include; empty means all.
        dangerous: Include DANGEROUS actions.
        json_output: Print one JSON document instead of human output.
        verbose: Verbosity level.

    Returns:
        int: The process exit code.
    """
    reset_run_caches()
    verbosity = verbose + _GLOBAL_VERBOSITY.get()
    scan = _begin(plugins, dangerous=dangerous, json_output=json_output, verbose=verbosity)
    if isinstance(scan, int):
        return scan

    if json_output:
        _emit_json(info_document(reports=scan.reports, skipped=scan.skipped))
    else:
        _print_overview(scan.reports, verbosity=verbosity, by_action=False)
    _report_skipped(scan.skipped, names=plugins, list_unnamed=verbosity > 0 and not json_output)
    return ExitCode.OK


@app.command(help=CLEAN_HELP)
def clean(
    *plugins: PluginNames,
    dangerous: DangerousFlag = False,
    dry_run: Annotated[
        bool,
        Parameter(
            name=["--dry-run", "-n"],
            help="List what would be cleaned. Asks nothing and changes nothing.",
        ),
    ] = False,
    yes: Annotated[
        bool,
        Parameter(
            name=["--yes", "-y"],
            help="Approve all `safe` actions. Never approves `caution` or `dangerous` actions.",
        ),
    ] = False,
    json_output: JsonFlag = False,
    verbose: VerboseFlag = 0,
) -> int:
    """Remove the caches that a person or `--yes` approved, so risky deletions always need a person.

    Args:
        plugins: Plugin names to include; empty means all.
        dangerous: Offer DANGEROUS actions.
        dry_run: Plan only.
        yes: Approve SAFE actions.
        json_output: Print one JSON document instead of human output.
        verbose: Verbosity level.

    Returns:
        int: The process exit code.
    """
    reset_run_caches()
    verbosity = verbose + _GLOBAL_VERBOSITY.get()
    interactive = sys.stdin.isatty() and not json_output
    may_open_screen = interactive and not dry_run and terminal_can_show_screen()
    scan = _begin(
        plugins,
        dangerous=dangerous,
        json_output=json_output,
        verbose=verbosity,
        needs_details=may_open_screen,
    )
    if isinstance(scan, int):
        return scan

    opts = CleanOptions(dangerous=dangerous, dry_run=dry_run, yes=yes, interactive=interactive)
    try:
        approved = _decide(
            scan,
            opts=opts,
            names=plugins,
            json_output=json_output,
            verbosity=verbosity,
            may_open_screen=may_open_screen,
        )
    except KeyboardInterrupt:
        mark_unfinished(report for _, report in _labeled(scan.reports))
        _show_clean(
            scan,
            json_output=json_output,
            show=lambda: pp.warning("Interrupted. Nothing was cleaned."),
        )
        return ExitCode.INTERRUPTED

    if not interactive:
        _warn_not_run(scan.reports)

    if dry_run:
        _show_clean(
            scan,
            json_output=json_output,
            show=lambda: _print_plan(scan.reports),
        )
        return ExitCode.OK

    return _run_approved(
        scan,
        approved,
        dangerous=dangerous,
        json_output=json_output,
        verbose=verbosity > 0,
        interactive=interactive,
    )


def _wants_json(tokens: Sequence[str]) -> bool:
    """Report whether the command line asks for JSON output, as `--json` or `--json=<truthy>`."""
    for arg in tokens:
        if arg == "--json":
            return True
        if arg.startswith("--json=") and arg.partition("=")[2].lower() not in FALSY_VALUES:
            return True
    return False


def main() -> None:
    """Run the CLI, refusing to start as root so caches are cleaned for the real user.

    With `--json`, argument errors are printed as the JSON error document on
    stdout, so agents get a parseable answer even when the command line is wrong.
    """
    tokens = sys.argv[1:]
    json_output = _wants_json(tokens)
    if os.geteuid() == 0:
        _error(
            code="running_as_root",
            message=_ROOT_MESSAGE,
            exit_code=ExitCode.USAGE,
            json_output=json_output,
        )
        sys.exit(ExitCode.USAGE)
    attach_plugin_catalog()
    if not json_output:
        app.meta(tokens)
        return
    try:
        app.meta(tokens, exit_on_error=False, print_error=False)
    except CycloptsError as exc:
        _emit_json(error_document(code="usage", message=str(exc)))
        sys.exit(ExitCode.USAGE)
