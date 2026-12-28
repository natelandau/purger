"""Tests for grouping and sizing the cleanups that a person can choose from."""

from dataclasses import replace

import pytest

from purger.cleanup_menu import (
    Candidate,
    RowGroup,
    SelectionSize,
    busy_rows,
    selection_size,
)
from purger.plugin import RiskLevel, RunCommand
from tests.conftest import make_menu, measured_plugin


def test_build_menu_groups_rows_by_cost() -> None:
    """Verify risky cleanups get a row each, safe ones share a row, and safe comes last."""
    # Given
    tool = measured_plugin(
        "tool",
        None,
        (RiskLevel.SAFE, 1, {}),
        (RiskLevel.SAFE, 1, {}),
        (RiskLevel.CAUTION, 1, {}),
        (RiskLevel.CAUTION, 1, {"is_recoverable": False}),
        (RiskLevel.DANGEROUS, 1, {}),
    )

    # When
    menu = make_menu(tool)

    # Then
    assert [(row.group, [r.action.name for r in row.reports]) for row in menu.rows] == [
        (RowGroup.SAFE, ["a", "b"]),
        (RowGroup.RECOVERABLE, ["c"]),
        (RowGroup.NOT_RECOVERABLE, ["d"]),
        (RowGroup.DANGEROUS, ["e"]),
    ]


def test_build_menu_sorts_each_group_largest_first() -> None:
    """Verify the cleanups that free the most come first and unknown sizes come last."""
    # Given
    tools = [
        measured_plugin(name, None, (RiskLevel.CAUTION, size, {}))
        for name, size in (("small", 1), ("unknown", None), ("large", 9))
    ]

    # When
    menu = make_menu(*tools)

    # Then
    assert [row.name for row in menu.rows] == ["large", "small", "unknown"]


def test_build_menu_sets_approved_safe_rows_apart() -> None:
    """Verify cleanups that --yes approved are not offered again."""
    # Given
    tool = measured_plugin("tool", None, (RiskLevel.SAFE, 1, {}), (RiskLevel.CAUTION, 1, {}))

    # When
    menu = make_menu(tool, safe_is_approved=True)

    # Then
    assert [row.group for row in menu.rows] == [RowGroup.RECOVERABLE]
    assert [row.group for row in menu.approved] == [RowGroup.SAFE]


@pytest.mark.parametrize(
    ("total", "sizes", "expected"),
    [
        (100, (10, 20), SelectionSize(known_bytes=30, is_complete=True)),
        # Two cleanups of one tool can remove the same data
        (100, (80, 100), SelectionSize(known_bytes=100, is_complete=True)),
        (None, (80, 100), SelectionSize(known_bytes=180, is_complete=True)),
        (100, (10, None), SelectionSize(known_bytes=10, is_complete=False)),
        (100, (None,), SelectionSize(known_bytes=None, is_complete=False)),
        (100, (), SelectionSize(known_bytes=0, is_complete=True)),
    ],
)
def test_selection_size(
    total: int | None, sizes: tuple[int | None, ...], expected: SelectionSize
) -> None:
    """Verify a total never counts more than the tool holds and says when a size is missing."""
    # Given
    menu = make_menu(measured_plugin("tool", total, *((RiskLevel.CAUTION, s, {}) for s in sizes)))

    # When / Then
    assert selection_size(menu.rows) == expected


def test_selection_size_limits_each_tool_on_its_own() -> None:
    """Verify one tool's limit does not hide or add space of another."""
    # Given
    menu = make_menu(
        measured_plugin("x", 10, (RiskLevel.CAUTION, 10, {}), (RiskLevel.CAUTION, 10, {})),
        measured_plugin("y", 50, (RiskLevel.CAUTION, 5, {})),
    )

    # When / Then
    assert selection_size(menu.rows).known_bytes == 15


def test_selection_size_counts_shared_data_once_beside_data_of_its_own() -> None:
    """Verify space that only one cleanup holds never hides that two others overlap."""
    # Given 30 of shared data that both cleanups remove a part of, and 40 of its own
    tool = measured_plugin("tool", 70, *((RiskLevel.CAUTION, size, {}) for size in (20, 30, 40)))
    own = tool.actions[2]
    own.action = replace(own.action, adds_to_plugin_total_size=True)
    rows = {row.reports[0].size_bytes: row for row in make_menu(tool).rows}

    # When / Then
    assert selection_size([rows[20], rows[30]]).known_bytes == 30
    assert selection_size([rows[20], rows[40]]).known_bytes == 60
    assert selection_size(rows.values()).known_bytes == 70


def test_row_needs_sudo_when_any_of_its_cleanups_does() -> None:
    """Verify a shared safe row says so when only one of its cleanups runs as root."""
    # Given
    sudo = {"cleanup": RunCommand("tool", with_sudo=True)}

    # When
    menu = make_menu(measured_plugin("t", None, (RiskLevel.SAFE, 1, {}), (RiskLevel.SAFE, 1, sudo)))

    # Then
    assert [row.needs_sudo for row in menu.rows] == [True]


@pytest.mark.parametrize(
    ("sizes", "total", "adds_to_total", "expected"),
    [
        ((None,), 50, False, 50),
        ((None, 10), 50, False, 50),
        ((10,), 50, False, None),
        ((None,), None, False, None),
        ((None,), 0, False, None),
        ((None,), 50, True, None),
    ],
    ids=["unknown", "partly-unknown", "known", "no-total", "empty", "not-in-total"],
)
def test_size_limit_is_known_only_for_a_measured_tool(
    sizes: tuple[int | None, ...], total: int | None, adds_to_total: bool, expected: int | None
) -> None:
    """Verify a person gets a limit only where the tool's own size really is one."""
    # Given
    tool = measured_plugin("tool", total, *((RiskLevel.SAFE, size, {}) for size in sizes))
    first = tool.actions[0]
    first.action = replace(first.action, adds_to_plugin_total_size=adds_to_total)

    # When / Then
    assert make_menu(tool).rows[0].size_limit == expected


def test_busy_rows_join_the_cleanups_of_one_tool() -> None:
    """Verify a tool shows once, with every app that must quit."""
    # Given
    browsers = measured_plugin(
        "browsers",
        None,
        (RiskLevel.SAFE, 1, {"label": "Chrome"}),
        (RiskLevel.SAFE, 1, {"label": "Dia"}),
    )
    other = measured_plugin("other", None, (RiskLevel.SAFE, 1, {"label": "logs"}))
    busy = [
        Candidate(plugin_report=plugin_report, report=report)
        for plugin_report in (browsers, other)
        for report in plugin_report.actions
    ]

    # When
    rows = busy_rows(busy)

    # Then
    assert [(row.name, row.label) for row in rows] == [
        ("browsers", "Chrome, Dia"),
        ("other", "logs"),
    ]
