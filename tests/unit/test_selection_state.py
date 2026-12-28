"""Tests for choosing cleanups with the keyboard."""

import pytest

from purger.cleanup_menu import BusyRow
from purger.plugin import RiskLevel
from purger.selection_state import (
    CANNOT_SELECT_BUSY,
    NOTHING_SELECTED,
    PRESS_TO_CLEAN,
    PRESS_TO_QUIT,
    SelectionState,
)
from purger.terminal_screen import ScreenOutcome
from tests.conftest import make_menu, measured_plugin


def _state(*, yes: bool = False) -> SelectionState:
    """Offer the safe cleanup of gamma, and then two risky ones, alpha and beta."""
    return SelectionState(
        make_menu(
            measured_plugin("alpha", None, (RiskLevel.CAUTION, 3, {"label": "first"})),
            measured_plugin("beta", None, (RiskLevel.CAUTION, 2, {"label": "second"})),
            measured_plugin("gamma", None, (RiskLevel.SAFE, 1, {})),
            safe_is_approved=yes,
        )
    )


def _press(state: SelectionState, *keys: str) -> ScreenOutcome | None:
    """Press keys in order and return what the last one did."""
    outcome = None
    for key in keys:
        outcome = state.press(key)
    return outcome


def _selected(state: SelectionState) -> list[str]:
    return [row.name for row in state.selected_rows]


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        ([], ["gamma"]),
        (["down", "space"], ["gamma", "alpha"]),
        (["down", "space", "space"], ["gamma"]),
        (["end", "space"], ["gamma", "beta"]),
        (["space"], []),
        (["end", "home", "space"], []),
        (["up", "space"], []),
        (["/", "s", "e", "c", "enter", "space"], ["gamma", "beta"]),
        (["/", "z", "enter", "space"], ["gamma"]),
    ],
    ids=[
        "only-safe-at-start",
        "select",
        "take-back",
        "last-row",
        "leave-out-safe",
        "home",
        "stop-at-top",
        "filter-by-label",
        "no-match",
    ],
)
def test_space_selects_the_highlighted_row(keys: list[str], expected: list[str]) -> None:
    """Verify only the row under the highlight changes, and risky rows need a key to start."""
    # Given
    state = _state()

    # When
    _press(state, *keys)

    # Then
    assert _selected(state) == expected


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        (["a"], ScreenOutcome.APPLY),
        (["q"], ScreenOutcome.CLOSE),
        (["space", "q"], ScreenOutcome.CLOSE),
        (["interrupt"], ScreenOutcome.INTERRUPT),
        (["/", "interrupt"], ScreenOutcome.INTERRUPT),
        (["enter"], None),
        (["escape"], None),
        (["/", "a"], None),
        (["/", "q"], None),
        (["space", "a"], None),
    ],
)
def test_keys_that_close_the_screen(keys: list[str], expected: ScreenOutcome | None) -> None:
    """Verify no stray or typed key starts a clean."""
    # Given
    state = _state()

    # When / Then
    assert _press(state, *keys) is expected


def test_yes_can_clean_with_no_row_selected() -> None:
    """Verify a person can start only the cleanups that --yes approved."""
    # Given
    state = _state(yes=True)

    # When / Then
    assert _selected(state) == []
    assert _press(state, "a") is ScreenOutcome.APPLY


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        (["enter"], PRESS_TO_CLEAN),
        (["escape"], PRESS_TO_QUIT),
        (["space", "a"], NOTHING_SELECTED),
        (["enter", "down"], None),
    ],
)
def test_a_key_that_does_nothing_says_what_to_press(keys: list[str], expected: str | None) -> None:
    """Verify a person who guesses a key learns the right one, until the next key."""
    # Given
    state = _state()

    # When
    _press(state, *keys)

    # Then
    assert state.message == expected


def test_escape_clears_the_filter_first() -> None:
    """Verify Esc brings back every row, with the highlight where it was."""
    # Given
    state = _state()
    _press(state, "down", "/", "z", "enter")
    assert state.highlighted is None

    # When
    _press(state, "escape")

    # Then
    assert (state.filter_text, state.message) == ("", None)
    assert state.highlighted is state.menu.rows[1]


def test_filter_ignores_letter_case_and_edits_with_backspace() -> None:
    """Verify a typing error in the filter can be corrected."""
    # Given
    state = _state()

    # When
    _press(state, "/", "B", "E", "x", "backspace")

    # Then
    assert [row.name for row in state.visible_rows] == ["beta"]


def test_a_busy_tool_can_be_highlighted_but_never_selected() -> None:
    """Verify Space on a skipped tool selects nothing and says why."""
    # Given
    menu = make_menu(measured_plugin("alpha", None, (RiskLevel.CAUTION, 3, {})))
    state = SelectionState(menu, busy=(BusyRow(name="browsers", label="Chrome"),))

    # When
    _press(state, "end", "space")

    # Then
    assert state.highlighted is state.busy[0]
    assert _selected(state) == []
    assert state.message == CANNOT_SELECT_BUSY


def test_filter_finds_a_busy_tool() -> None:
    """Verify a person who looks for a skipped tool finds it."""
    # Given
    menu = make_menu(measured_plugin("alpha", None, (RiskLevel.CAUTION, 3, {})))
    state = SelectionState(menu, busy=(BusyRow(name="browsers", label="Chrome"),))

    # When
    _press(state, "/", *"chrome")

    # Then
    assert [row.name for row in state.visible_rows] == ["browsers"]
