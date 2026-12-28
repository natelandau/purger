"""Tests for reading keys and drawing on a full screen."""

import os
import shutil
import signal
import sys
from collections.abc import Callable
from typing import Never

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from pytest_mock import MockerFixture
from rich.console import RenderableType
from rich.panel import Panel
from rich.text import Text

from purger.terminal_screen import ScreenOutcome, run_screen, terminal_can_show_screen
from tests.conftest import RecordingOutput

CLOSING_KEYS = {
    "enter": ScreenOutcome.APPLY,
    "escape": ScreenOutcome.CLOSE,
    "interrupt": ScreenOutcome.INTERRUPT,
}


class RecordingModel:
    """Record keys and sizes, and close on Enter, Esc, or Ctrl-C."""

    def __init__(
        self,
        *,
        on_press: Callable[[], object] | None = None,
        on_render: Callable[[list[tuple[int, int]]], object] | None = None,
        drawing: RenderableType = "",
        takes_text: bool = True,
    ) -> None:
        self.keys: list[str] = []
        self.takes_text = takes_text
        self.sizes: list[tuple[int, int]] = []
        self._on_press = on_press
        self._on_render = on_render
        self._drawing = drawing

    def press(self, key: str) -> ScreenOutcome | None:
        """Record a key."""
        self.keys.append(key)
        if self._on_press:
            self._on_press()
        return CLOSING_KEYS.get(key)

    def render(self, *, width: int, height: int) -> RenderableType:
        """Record the size and return the drawing the test gave."""
        self.sizes.append((width, height))
        if self._on_render:
            self._on_render(self.sizes)
        return self._drawing


def run_with_keys(
    model: RecordingModel, typed: str, *, output: RecordingOutput | None = None
) -> ScreenOutcome:
    """Run a screen that reads the typed characters."""
    with create_pipe_input() as keyboard:
        keyboard.send_text(typed)
        return run_screen(model, input=keyboard, output=output or RecordingOutput())


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("j\r", ["j", "enter"]),
        ("\x1b[A\x1b[B\x1b[5~\x1b[6~\r", ["up", "down", "pageup", "pagedown", "enter"]),
        ("\x1b[H\x1b[F\x7f\r", ["home", "end", "backspace", "enter"]),
        ("\x1b", ["escape"]),
        (" \r", ["space", "enter"]),
        ("\x03", ["interrupt"]),
        ("報\r", ["報", "enter"]),
        ("\x1b[200~a \nb\x1b[201~\r", ["a", "space", "b", "enter"]),
        # Keys after the one that closes the screen
        ("\rj", ["enter"]),
        ("\x1b[200~ab\x1b[201~\x03\r", ["a", "b", "interrupt"]),
    ],
)
def test_keys_reach_the_model(typed: str, expected: list[str]) -> None:
    """Verify typed, special, and pasted keys arrive by name, up to the one that closes."""
    model = RecordingModel()

    outcome = run_with_keys(model, typed)

    assert model.keys == expected
    assert outcome is CLOSING_KEYS[expected[-1]]


def test_keys_typed_before_the_screen_opens_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify text typed while purger measures cannot select or clean anything."""
    keyboard, terminal = os.openpty()
    try:
        with os.fdopen(terminal) as stdin:
            monkeypatch.setattr(sys, "stdin", stdin)
            os.write(keyboard, b"ls -la\n")
            model = RecordingModel(on_render=lambda _sizes: os.write(keyboard, b"\r"))

            run_screen(model, output=RecordingOutput())
    finally:
        os.close(keyboard)

    assert model.keys == ["enter"]


def test_pasted_text_reaches_only_a_text_field() -> None:
    """Verify text pasted into a list presses none of its keys."""
    model = RecordingModel(takes_text=False)

    run_with_keys(model, "\x1b[200~a q\x1b[201~j\r")

    assert model.keys == ["j", "enter"]


@pytest.mark.parametrize(
    ("typed", "takes_text", "expected"),
    [
        ("xyz banana\r", False, ["enter"]),
        ("ab\r", True, ["a", "b", "enter"]),
        ("\x1b[B \r", False, ["down", "space", "enter"]),
    ],
    ids=["list", "text-field", "one-key-after-arrow"],
)
def test_text_that_arrives_at_once_reaches_only_a_text_field(
    typed: str, takes_text: bool, expected: list[str]
) -> None:
    """Verify a paste presses no key of a list on a terminal that does not mark pastes."""
    model = RecordingModel(takes_text=takes_text)

    run_with_keys(model, typed)

    assert model.keys == expected


def test_paste_that_leaves_a_text_field_presses_no_key_of_the_list() -> None:
    """Verify the lines after the first of an unmarked paste cannot select or clean."""

    def leave_text_field() -> None:
        model.takes_text = model.keys[-1] == "x"

    model = RecordingModel(on_press=leave_text_field)

    run_with_keys(model, "x\x1b[B a\r")

    assert model.keys == ["x", "down", "enter"]


def test_terminate_signal_restores_the_terminal() -> None:
    """Verify a stopped run closes the screen the way Ctrl-C does."""
    output = RecordingOutput()

    with create_pipe_input() as keyboard:
        model = RecordingModel(on_render=lambda _sizes: os.kill(os.getpid(), signal.SIGTERM))
        previous = signal.signal(signal.SIGTERM, lambda *_args: keyboard.send_text("\r"))
        try:
            outcome = run_screen(model, input=keyboard, output=output)
        finally:
            signal.signal(signal.SIGTERM, previous)

    assert outcome is ScreenOutcome.INTERRUPT
    assert output.was_alternate
    assert not output.is_alternate


def test_name_the_encoding_cannot_hold_keeps_its_width(mocker: MockerFixture) -> None:
    """Verify a replaced character takes the same cells, so the border beside it stays in line."""
    output = RecordingOutput()
    mocker.patch.object(output, "encoding", return_value="latin-1")

    with create_pipe_input() as keyboard:
        model = RecordingModel(
            on_render=lambda _sizes: keyboard.send_text("\r"), drawing=Text("報報|")
        )
        run_screen(model, input=keyboard, output=output)

    assert "? ? |" in output.written


@pytest.mark.parametrize(
    "unknown",
    ["\x1bj", "\x1b[99~", "\x1b[57;200u", "\x1bOz", "\x1b\x1b[B", "\x1bOP", "\x01", "\x18", "\t"],
    ids=[
        "alt-letter",
        "number",
        "extended",
        "keypad",
        "alt-arrow",
        "f1",
        "ctrl-a",
        "ctrl-x",
        "tab",
    ],
)
def test_unknown_keys_are_ignored(unknown: str) -> None:
    """Verify a key the screen has no name for does nothing, even when it starts like Esc."""
    model = RecordingModel()

    run_with_keys(model, f"{unknown}\r")

    assert model.keys == ["enter"]


def test_escape_before_interrupt_still_closes() -> None:
    """Verify Ctrl-C is never dropped as part of another key."""
    model = RecordingModel()

    assert run_with_keys(model, "\x1b\x03") is ScreenOutcome.CLOSE


def test_resize_redraws_at_the_new_size() -> None:
    """Verify the screen draws again at the new size without a key."""
    output = RecordingOutput()

    with create_pipe_input() as keyboard:

        def resize_then_close(sizes: list[tuple[int, int]]) -> None:
            if len(sizes) == 1:
                output.size = Size(rows=30, columns=120)
                os.kill(os.getpid(), signal.SIGWINCH)
            elif sizes[-1] == (120, 30):
                keyboard.send_text("\r")

        model = RecordingModel(on_render=resize_then_close)
        run_screen(model, input=keyboard, output=output)

    assert model.sizes[0] == (80, 24)
    assert model.sizes[-1] == (120, 30)


@pytest.mark.parametrize(
    "emoji",
    ["🇺🇸", "👩\u200d👩\u200d👧", "👍🏽", "❤\ufe0f", "1\ufe0f\u20e3", "e\u0301", "報"],
    ids=["flag", "family", "skin-tone", "heart", "keycap", "accent", "wide"],
)
@pytest.mark.parametrize("count", [1, 12])
def test_right_border_shows_beside_any_name(emoji: str, count: int) -> None:
    """Verify a name that takes an unclear number of cells never pushes the border off the screen."""
    output = RecordingOutput()

    with create_pipe_input() as keyboard:
        model = RecordingModel(
            on_render=lambda _sizes: keyboard.send_text("\r"),
            drawing=Panel(Text(emoji * count, no_wrap=True), width=output.size.columns),
        )
        run_screen(model, input=keyboard, output=output)

    assert output.written.count("│") == 2


@pytest.mark.parametrize("failing_draw", [1, 2])
def test_error_while_drawing_is_raised_after_the_screen_closes(failing_draw: int) -> None:
    """Verify a drawing error reaches the caller with the terminal restored."""
    output = RecordingOutput()

    with create_pipe_input() as keyboard:

        def fail_or_ask_for_another(sizes: list[tuple[int, int]]) -> None:
            if len(sizes) == failing_draw:
                msg = "cannot draw"
                raise ValueError(msg)
            keyboard.send_text("j")

        model = RecordingModel(on_render=fail_or_ask_for_another)
        with pytest.raises(ValueError, match="cannot draw"):
            run_screen(model, input=keyboard, output=output)

    assert len(model.sizes) == failing_draw
    assert output.was_alternate
    assert not output.is_alternate
    assert not output.is_cursor_hidden


def test_error_while_handling_a_key_is_raised_after_the_screen_closes() -> None:
    """Verify an error from a key press reaches the caller with the terminal restored."""
    output = RecordingOutput()

    def fail() -> Never:
        msg = "cannot press"
        raise ValueError(msg)

    with pytest.raises(ValueError, match="cannot press"):
        run_with_keys(RecordingModel(on_press=fail), "j", output=output)

    assert output.was_alternate
    assert not output.is_alternate


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty", "term", "size", "expected"),
    [
        (True, True, "xterm-256color", (60, 16), True),
        (False, True, "xterm-256color", (60, 16), False),
        (True, False, "xterm-256color", (60, 16), False),
        (True, True, "dumb", (60, 16), False),
        (True, True, "", (60, 16), False),
        (True, True, "xterm-256color", (59, 16), False),
        (True, True, "xterm-256color", (60, 15), False),
    ],
)
def test_terminal_can_show_screen(
    stdin_tty: bool,
    stdout_tty: bool,
    term: str,
    size: tuple[int, int],
    expected: bool,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the screen is offered only where a person can see it and answer."""
    mocker.patch.object(sys.stdin, "isatty", return_value=stdin_tty)
    mocker.patch.object(sys.stdout, "isatty", return_value=stdout_tty)
    mocker.patch.object(shutil, "get_terminal_size", return_value=os.terminal_size(size))
    monkeypatch.setenv("TERM", term)

    assert terminal_can_show_screen() is expected
