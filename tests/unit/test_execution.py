"""Tests for running approved actions and measuring freed space."""

from pathlib import Path

from pytest_mock import MockerFixture

from purger.execution import execute, mark_unfinished, record_freed
from purger.plugin import (
    DeletePaths,
    Plugin,
    PluginSettings,
    RunCommand,
)
from purger.reports import ActionReport, PluginReport, Status
from purger.sizing import measure_plugin
from tests.conftest import EMPTY_SETTINGS, make_action, make_plugin


def _plugin_report(name: str, *action_names: str, total_size: int | None = 100) -> PluginReport:
    actions = [
        ActionReport(action=make_action(name=action), size_bytes=10, resolved_paths=[])
        for action in action_names
    ]
    plugin = make_plugin(name=name, actions=tuple(r.action for r in actions))
    return PluginReport(
        settings=EMPTY_SETTINGS, plugin=plugin, total_size_bytes=total_size, actions=actions
    )


def _mark_done(report: ActionReport, *, home: Path, verbose: bool, interactive: bool) -> None:
    report.status = Status.DONE


def test_execute_runs_only_approved_in_plugin_order(mocker: MockerFixture) -> None:
    """Verify execute runs approved actions in plugin order and returns the plugins that ran."""
    # Given two plugins with one approved action each, approved out of order
    one = _plugin_report("one", "a", "b")
    two = _plugin_report("two", "c")
    run_action = mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)

    # When
    result = execute([one, two], [two.actions[0], one.actions[1]], verbose=True, interactive=False)

    # Then
    assert [c.args[0].action.name for c in run_action.call_args_list] == ["b", "c"]
    assert run_action.call_args.kwargs["verbose"] is True
    assert run_action.call_args.kwargs["interactive"] is False
    assert result.ran == [one, two]
    assert result.interrupted is False
    assert one.actions[0].status is None


def test_execute_interrupt_fails_current_and_skips_rest(mocker: MockerFixture) -> None:
    """Verify Ctrl-C marks the running action failed and the untouched ones skipped."""
    # Given
    report = _plugin_report("one", "a", "b")
    mocker.patch("purger.execution.run_action", autospec=True, side_effect=KeyboardInterrupt)

    # When
    result = execute([report], list(report.actions), verbose=False, interactive=False)

    # Then
    assert result.interrupted is True
    assert result.ran == [report]
    assert [(r.status, r.error) for r in report.actions] == [
        (Status.FAILED, "interrupted"),
        (Status.SKIPPED, "interrupted"),
    ]


def test_execute_announces_sudo(mocker: MockerFixture) -> None:
    """Verify a sudo action is announced as a warning before it runs."""
    # Given
    action = make_action(name="rooty", cleanup=RunCommand("tool", with_sudo=True))
    report = PluginReport(
        settings=EMPTY_SETTINGS,
        plugin=make_plugin(name="one", actions=(action,)),
        total_size_bytes=1,
        actions=[ActionReport(action=action, size_bytes=1, resolved_paths=[])],
    )
    mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)
    warning = mocker.patch("purger.execution.pp.warning", autospec=True)

    # When
    execute([report], list(report.actions), verbose=False, interactive=True)

    # Then
    warning.assert_called_once_with("Running one/rooty with sudo")


def test_mark_unfinished_leaves_finished_actions() -> None:
    """Verify only actions without a status are marked skipped."""
    # Given
    report = _plugin_report("one", "a", "b")
    report.actions[0].status = Status.DONE

    # When
    mark_unfinished(report.actions)

    # Then
    assert [r.status for r in report.actions] == [Status.DONE, Status.SKIPPED]
    assert report.actions[0].error is None


def test_record_freed_sets_difference_and_clamps(mocker: MockerFixture) -> None:
    """Verify freed bytes are before minus after, never negative, and None when unknown."""
    # Given three plugins: shrank, grew, and unknown afterwards
    shrank = _plugin_report("shrank", "a", total_size=100)
    grew = _plugin_report("grew", "a", total_size=100)
    unknown = _plugin_report("unknown", "a", total_size=100)
    after = {"shrank": 40, "grew": 150, "unknown": None}
    mocker.patch(
        "purger.execution.measure_total_size",
        autospec=True,
        side_effect=lambda plugin, *, include_dangerous, settings, unchanged_sizes: after[
            plugin.name
        ],
    )

    # When
    interrupted = record_freed([shrank, grew, unknown], dangerous=False, show_progress=False)

    # Then
    assert interrupted is False
    assert [r.freed_bytes for r in (shrank, grew, unknown)] == [60, 0, None]
    assert [r.after_bytes for r in (shrank, grew, unknown)] == [40, 150, None]


def test_record_freed_interrupt_clears_freed(mocker: MockerFixture) -> None:
    """Verify Ctrl-C while re-measuring reports no freed space and returns True."""
    # Given
    report = _plugin_report("one", "a")
    mocker.patch(
        "purger.execution.measure_total_size", autospec=True, side_effect=KeyboardInterrupt
    )

    # When
    interrupted = record_freed([report], dangerous=True, show_progress=False)

    # Then
    assert interrupted is True
    assert report.freed_bytes is None
    assert report.after_bytes is None


def test_record_freed_interrupt_clears_sizes_already_measured(mocker: MockerFixture) -> None:
    """Verify Ctrl-C clears after sizes recorded before the interrupt, so no half result shows."""
    # Given one plugin measured before the interrupt
    first = _plugin_report("first", "a", total_size=100)
    second = _plugin_report("second", "a", total_size=100)

    def measure(plugin: Plugin, **_kwargs: object) -> int:
        if plugin.name == "second":
            raise KeyboardInterrupt
        return 40

    mocker.patch("purger.execution.measure_total_size", autospec=True, side_effect=measure)

    # When
    interrupted = record_freed([first, second], dangerous=False, show_progress=False)

    # Then
    assert interrupted is True
    assert [r.after_bytes for r in (first, second)] == [None, None]
    assert [r.freed_bytes for r in (first, second)] == [None, None]


def test_record_freed_remeasures_with_each_plugins_settings(mocker: MockerFixture) -> None:
    """Verify re-measuring hands each plugin the settings from its first measurement."""
    # Given
    report = _plugin_report("one", "a", total_size=100)
    report.settings = PluginSettings(plugin="one", values={"depth": 3})
    measure = mocker.patch("purger.execution.measure_total_size", autospec=True, return_value=40)

    # When
    record_freed([report], dangerous=True, show_progress=False)

    # Then
    assert measure.call_args.args == (report.plugin,)
    assert measure.call_args.kwargs["settings"] is report.settings


def test_record_freed_nothing_ran_measures_nothing(mocker: MockerFixture) -> None:
    """Verify no measurement happens when no plugin ran."""
    # Given
    measure = mocker.patch("purger.execution.measure_total_size", autospec=True)

    # When
    interrupted = record_freed([], dangerous=False, show_progress=True)

    # Then
    assert interrupted is False
    measure.assert_not_called()


def test_execute_without_home_refuses_path_deletion(mocker: MockerFixture) -> None:
    """Verify execute still runs when no home is known, passing a home that delete_path refuses."""
    # Given no home directory can be determined
    mocker.patch("purger.execution.invoking_home", autospec=True, side_effect=RuntimeError)
    one = _plugin_report("one", "a")
    run_action = mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)

    # When
    execute([one], one.actions, verbose=False, interactive=False)

    # Then
    assert not run_action.call_args.kwargs["home"].is_absolute()


def test_execute_skips_plugin_whose_tool_started(mocker: MockerFixture) -> None:
    """Verify a plugin whose tool started after measuring is skipped, and the rest still run."""
    # Given a busy first plugin and an idle second one
    busy = _plugin_report("busy", "a", "b")
    idle = _plugin_report("idle", "c")
    mocker.patch("purger.execution.is_busy", side_effect=lambda plugin: plugin.name == "busy")
    run_action = mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)

    # When
    result = execute([busy, idle], [*busy.actions, *idle.actions], verbose=False, interactive=False)

    # Then
    assert [c.args[0].action.name for c in run_action.call_args_list] == ["c"]
    assert [(r.status, r.error) for r in busy.actions] == [
        (Status.SKIPPED, "busy"),
        (Status.SKIPPED, "busy"),
    ]
    assert result.ran == [idle]


def test_execute_skips_action_whose_app_started(mocker: MockerFixture) -> None:
    """Verify an app that started after measuring skips only its own action."""
    # Given
    one = _plugin_report("one", "a", "b")
    mocker.patch("purger.execution.is_busy", side_effect=lambda target: target.name == "a")
    mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)

    # When
    result = execute([one], list(one.actions), verbose=False, interactive=False)

    # Then
    assert [(r.status, r.error) for r in one.actions] == [
        (Status.SKIPPED, "busy"),
        (Status.DONE, None),
    ]
    assert result.ran == [one]


def test_execute_checks_busy_only_for_approved_work(mocker: MockerFixture) -> None:
    """Verify a plugin and an action that will not run are never checked."""
    # Given
    one = _plugin_report("one", "a", "b")
    two = _plugin_report("two", "c")
    checked: list[str] = []
    mocker.patch(
        "purger.execution.is_busy", side_effect=lambda target: bool(checked.append(target.name))
    )
    mocker.patch("purger.execution.run_action", autospec=True, side_effect=_mark_done)

    # When
    execute([one, two], [one.actions[0]], verbose=False, interactive=False)

    # Then
    assert checked == ["one", "a"]


def test_record_freed_ignores_growth_of_a_skipped_cleanup(tmp_path: Path) -> None:
    """Verify an open app that fills its cache during the run does not hide the space others freed."""
    # Given one cleanup that ran, and one skipped while its app kept writing
    ran, skipped = tmp_path / "ran", tmp_path / "skipped"
    for file in (ran, skipped):
        file.write_bytes(b"x" * 100_000)
    plugin = make_plugin(
        actions=tuple(
            make_action(name=file.name, cleanup=DeletePaths(str(file))) for file in (ran, skipped)
        )
    )
    report = measure_plugin(plugin, include_dangerous=False, settings=EMPTY_SETTINGS)
    freed = report.actions[0].size_bytes
    report.actions[0].status = Status.DONE
    report.actions[1].skip_as_busy()
    ran.unlink()
    skipped.write_bytes(b"x" * 500_000)

    # When
    record_freed([report], dangerous=False, show_progress=False)

    # Then
    assert report.freed_bytes == freed
