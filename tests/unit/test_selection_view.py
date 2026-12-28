"""Tests for drawing the clean screen."""

import io
import re
from typing import Any

import pytest
from nclutils.strings import human_size
from rich.cells import cell_len
from rich.console import Console

from purger.cleanup_menu import BusyRow, Candidate, RowGroup, busy_rows
from purger.plugin import MAX_LABEL_LENGTH, RiskLevel, RunCommand, SizeBreakdownRow
from purger.reports import PluginReport
from purger.selection_state import SelectionState
from purger.selection_view import BUSY_EXPLANATION, CANNOT_BE_RECOVERED, RUNS_WITH_SUDO
from tests.conftest import make_menu, measured_plugin


def _draw(
    state: SelectionState, *, width: int = 80, height: int = 24, encoding: str = "utf-8"
) -> list[str]:
    """Draw the screen on a terminal of this size and return its lines without styles."""
    raw = io.BytesIO()
    file = io.TextIOWrapper(raw, encoding=encoding, errors="replace", newline="")
    console = Console(file=file, width=width, height=height, color_system=None, force_terminal=True)
    console.print(state.render(width=width, height=height))
    file.flush()
    return raw.getvalue().decode(encoding).removesuffix("\n").split("\n")


def _caution(name: str = "tool", size: int | None = 1, **overrides: Any) -> PluginReport:
    return measured_plugin(name, None, (RiskLevel.CAUTION, size, overrides))


def _with_items(*labels: str) -> SelectionState:
    """Highlight a cleanup that holds one item for each label."""
    plugin_report = _caution()
    plugin_report.actions[0].details = [
        SizeBreakdownRow(label=label, size_bytes=1) for label in labels
    ]
    return SelectionState(make_menu(plugin_report))


@pytest.mark.parametrize(
    ("width", "height"),
    [(60, 16), (80, 24), (109, 30), (110, 30), (200, 60), (20, 5), (1, 1)],
)
def test_drawing_fits_the_terminal(width: int, height: int) -> None:
    """Verify nothing wraps or scrolls, also after a terminal shrinks below the minimum."""
    # Given
    plugins = [_caution(f"tool-{number}", label="x" * MAX_LABEL_LENGTH) for number in range(30)]
    state = SelectionState(make_menu(*plugins))

    # When
    lines = _draw(state, width=width, height=height)

    # Then
    assert len(lines) <= height
    assert all(cell_len(line) <= width for line in lines)


@pytest.mark.parametrize("steps", [0, 20, 39])
def test_highlighted_row_and_its_heading_stay_in_view(steps: int) -> None:
    """Verify a long list scrolls, and always says what the rows in view cost."""
    # Given
    state = SelectionState(
        make_menu(*(_caution(f"tool-{number:02}", size=100 - number) for number in range(40)))
    )

    # When
    for _ in range(steps):
        state.press("down")
    drawn = "\n".join(_draw(state, height=16))

    # Then
    assert f"tool-{steps:02}" in drawn
    assert RowGroup.RECOVERABLE in drawn


@pytest.mark.parametrize("steps", [0, 20, 39])
@pytest.mark.parametrize("width", [60, 120])
def test_borders_count_the_rows_out_of_view(steps: int, width: int) -> None:
    """Verify a person knows how much of the list is above and below."""
    # Given
    state = SelectionState(
        make_menu(*(_caution(f"tool-{number:02}", size=100 - number) for number in range(40)))
    )
    for _ in range(steps):
        state.press("down")

    # When
    lines = _draw(state, width=width)

    # Then
    shown = [index for index, line in enumerate(lines) if "tool-" in line]
    first, last = (int(lines[index].split("tool-")[1][:2]) for index in (shown[0], shown[-1]))
    above = re.search(r"(\d+) more", lines[0])
    below = next(
        (m for line in lines[shown[-1] + 1 :] if (m := re.search(r"(\d+) more", line))), None
    )
    assert int(above[1] if above else 0) == first
    assert int(below[1] if below else 0) == 39 - last


def test_page_keys_move_by_the_rows_in_view() -> None:
    """Verify Page Down skips no row that a person has not seen."""
    # Given
    state = SelectionState(
        make_menu(*(_caution(f"tool-{number:02}", size=100 - number) for number in range(40)))
    )
    shown = [name for line in _draw(state) for name in re.findall(r"tool-\d\d", line)]

    # When
    state.press("pagedown")

    # Then
    assert state.highlighted is not None
    assert state.highlighted.name in {*shown, f"tool-{len(shown):02}"}
    assert state.highlighted is not state.menu.rows[0]


def test_name_and_size_survive_a_narrow_terminal() -> None:
    """Verify the label gives way, since the name and the size decide the choice."""
    # Given
    plugin_report = _caution(
        "a-long-tool-name",
        size=7_300_000_000,
        label="x" * MAX_LABEL_LENGTH,
        cleanup=RunCommand("tool", with_sudo=True),
    )

    # When
    lines = _draw(SelectionState(make_menu(plugin_report)), width=60, height=16)

    # Then
    row = next(line for line in lines if "a-long-tool-name" in line)
    assert human_size(7_300_000_000) in row
    assert "sudo" in row


@pytest.mark.parametrize("yes", [True, False])
def test_key_line_counts_every_cleanup_that_will_run(yes: bool) -> None:
    """Verify hidden rows and rows that --yes approved are in the total."""
    # Given a selected risky row that the filter then hides
    state = SelectionState(
        make_menu(
            _caution("risky", size=20),
            _caution("other", size=1),
            measured_plugin("cheap", None, (RiskLevel.SAFE, 10, {})),
            safe_is_approved=yes,
        )
    )
    for key in ("/", *"risky", "enter", "space", "escape", "/", *"other", "enter"):
        state.press(key)

    # When
    lines = _draw(state)

    # Then
    assert not any("risky" in line for line in lines)
    assert human_size(30) in lines[-1]


def test_details_explain_the_highlighted_row() -> None:
    """Verify a person reads the whole cost, and never needs to know the command."""
    # Given
    state = SelectionState(
        make_menu(
            _caution(
                description="Remove debug symbols.",
                cleanup=RunCommand("secret-command", with_sudo=True),
                is_recoverable=False,
            )
        )
    )

    # When
    drawn = "\n".join(_draw(state))

    # Then
    assert "Remove debug symbols." in drawn
    # The group heading and the details both say it
    assert drawn.count(CANNOT_BE_RECOVERED) == 2
    assert RUNS_WITH_SUDO in drawn
    assert "secret-command" not in drawn


def test_warnings_show_when_the_explanation_does_not_fit() -> None:
    """Verify a long description never hides that a cleanup is final or runs as root."""
    # Given
    state = SelectionState(
        make_menu(
            _caution(
                description="Remove many old things. " * 40,
                cleanup=RunCommand("tool", with_sudo=True),
                is_recoverable=False,
            )
        )
    )

    # When
    drawn = "\n".join(_draw(state))

    # Then
    assert drawn.count(CANNOT_BE_RECOVERED) == 2
    assert RUNS_WITH_SUDO in drawn


def test_details_of_a_safe_row_explain_each_cleanup() -> None:
    """Verify a row that stands for several cleanups hides none of them."""
    # Given
    tool = measured_plugin(
        "tool",
        None,
        (RiskLevel.SAFE, 1, {"description": "Remove the index."}),
        (RiskLevel.SAFE, 1, {"description": "Remove the downloads."}),
    )

    # When
    drawn = "\n".join(_draw(SelectionState(make_menu(tool))))

    # Then
    assert "Remove the index." in drawn
    assert "Remove the downloads." in drawn


def test_details_name_what_a_command_covers() -> None:
    """Verify the devices that a command names show before a person selects it."""
    # Given
    state = _with_items("iPhone 17", "iPad")
    state.menu.rows[0].reports[0].found_arguments = ("id-1", "id-2")

    # When
    drawn = "\n".join(_draw(state))

    # Then
    assert "iPhone 17" in drawn
    assert "iPad" in drawn
    assert "id-1" not in drawn


def test_details_cut_a_long_list_with_a_count() -> None:
    """Verify a person learns how many items the panel leaves out."""
    # Given
    count = 4000
    state = _with_items(*(f"item-{number}" for number in range(count)))

    # When
    drawn = "\n".join(_draw(state))

    # Then
    shown = drawn.count("item-")
    assert shown > 0
    assert f"and {count - shown} more" in drawn


@pytest.mark.parametrize("label", ["[bold]x[/bold]", "a\x1b[31mb", "a\nb", "報" * 60])
def test_item_names_never_break_the_panel(label: str) -> None:
    """Verify a name from the disk is text, whatever characters it holds."""
    # Given
    state = _with_items(label)

    # When
    lines = _draw(state)

    # Then
    assert all(cell_len(line) == 80 for line in lines[:-1])
    assert not any("\x1b" in line for line in lines)
    if label.startswith("[bold]"):
        assert any(label in line for line in lines)


def test_drawing_works_without_unicode() -> None:
    """Verify a selected row is recognizable on a terminal without Unicode or color."""
    # Given
    state = SelectionState(make_menu(_caution("one", size=2), _caution("two", size=1)))
    state.press("space")
    state.press("down")
    state.press("down")

    # When
    lines = _draw(state, encoding="ascii")

    # Then
    selected, unselected = (
        next(line for line in lines if name in line).split(name)[0] for name in ("one", "two")
    )
    # Without the highlight, only the selection mark is left to tell them apart
    assert selected.split()[-1] != unselected.split()[-1]
    assert "?" not in "".join(lines)


def test_busy_tool_says_what_to_do() -> None:
    """Verify a person sees which tools are left out, and how to get them back."""
    # Given
    state = SelectionState(
        make_menu(_caution("other")), busy=(BusyRow(name="browsers", label="Chrome"),)
    )

    # When
    state.press("end")
    lines = _draw(state)

    # Then
    assert any("browsers" in line and "Chrome" in line for line in lines)
    assert BUSY_EXPLANATION in " ".join(" ".join(line.strip("│").split()) for line in lines)


def test_busy_tool_shows_its_sizes() -> None:
    """Verify a person sees what quitting each app would make room for."""
    # Given
    browsers = measured_plugin(
        "browsers",
        None,
        (RiskLevel.SAFE, 1000, {"label": "Chrome"}),
        (RiskLevel.SAFE, 300, {"label": "Dia"}),
    )
    busy = busy_rows(Candidate(plugin_report=browsers, report=each) for each in browsers.actions)
    state = SelectionState(make_menu(_caution("other", size=5)), busy=busy)

    # When
    state.press("end")
    lines = _draw(state)

    # Then
    assert all(any(human_size(size) in line for line in lines) for size in (1300, 1000, 300))
    assert human_size(5) not in lines[-1]


def test_details_give_the_limit_of_an_unknown_size() -> None:
    """Verify an unknown size still tells how much it can be at most."""
    # Given
    state = SelectionState(make_menu(measured_plugin("uv", 5000, (RiskLevel.SAFE, None, {}))))

    # When
    drawn = "\n".join(_draw(state))

    # Then
    assert human_size(5000) in drawn
