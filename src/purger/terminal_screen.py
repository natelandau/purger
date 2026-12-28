"""Read keys and draw a model on the whole terminal."""

import asyncio
import io
import os
import selectors
import shutil
import signal
import string
import sys
import termios
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.input import Input, create_input
from prompt_toolkit.key_binding import KeyBindings, KeyPress, KeyPressEvent
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import FormattedTextControl, Layout, Window
from prompt_toolkit.output import Output, create_output
from prompt_toolkit.utils import get_cwidth, is_dumb_terminal
from rich.cells import split_graphemes
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.segment import Segment

# The smallest terminal with room for the list, the details, and the keys
MIN_SCREEN_COLUMNS = 60
MIN_SCREEN_ROWS = 16

# How long to wait for the rest of an arrow key before an escape character counts as Esc
_ESCAPE_DELAY_SECONDS = 0.05
# The pair of characters that makes a flag spells a country code
_FLAG_LETTERS = {0x1F1E6 + place: letter for place, letter in enumerate(string.ascii_uppercase)}
_UNCLEAR_WIDTH_REPLACEMENT = "\N{REPLACEMENT CHARACTER}"
_KEY_NAMES: dict[Keys, str] = {
    Keys.Up: "up",
    Keys.Down: "down",
    Keys.Enter: "enter",
    Keys.Escape: "escape",
    Keys.ControlC: "interrupt",
    Keys.SIGINT: "interrupt",
    Keys.Backspace: "backspace",
    Keys.Home: "home",
    Keys.End: "end",
    Keys.PageUp: "pageup",
    Keys.PageDown: "pagedown",
}


class ScreenOutcome(StrEnum):
    """Name how a person left the screen."""

    APPLY = "apply"
    CLOSE = "close"
    INTERRUPT = "interrupt"


class ScreenModel(Protocol):
    """Hold what a screen shows and decide what each key does, without touching a terminal."""

    @property
    def takes_text(self) -> bool:
        """Report whether typed characters go to a text field, rather than act as keys."""
        ...

    def press(self, key: str) -> ScreenOutcome | None:
        """Change the state for one key.

        Args:
            key: `up`, `down`, `pageup`, `pagedown`, `home`, `end`, `enter`, `escape`,
                `interrupt`, `backspace`, `space`, or the typed character itself.

        Returns:
            ScreenOutcome | None: How the screen closes, or None to stay open.
        """
        ...

    def render(self, *, width: int, height: int) -> RenderableType:
        """Draw the current state.

        Args:
            width: The columns of the screen.
            height: The rows of the screen.

        Returns:
            RenderableType: The whole screen, at most `width` by `height`.
        """
        ...


def terminal_can_show_screen() -> bool:
    """Report whether a person can see and answer a full screen here.

    Returns:
        bool: False when input or output is redirected, or when the terminal
            cannot redraw itself or is too small.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if not os.environ.get("TERM") or is_dumb_terminal():
        return False
    size = shutil.get_terminal_size()
    return size.columns >= MIN_SCREEN_COLUMNS and size.lines >= MIN_SCREEN_ROWS


def _with_agreed_widths(text: str, *, encoding: str) -> str:
    """Replace the characters that Rich and prompt_toolkit measure differently.

    Rich measures a joined sequence as one character and prompt_toolkit adds up its parts, so a
    line that fits for Rich can lose its end, border included. The replacement takes the cells Rich
    counted: a flag becomes its two letters, and any other sequence keeps only its first part.

    Args:
        text: The text to draw.
        encoding: What the terminal reads. A character that it cannot hold becomes `?`.

    Returns:
        str: Text of the same width by both measures.
    """
    if text.isascii():
        return text
    parts: list[str] = []
    for start, end, width in split_graphemes(text)[0]:
        part = text[start:end]
        if not _can_encode(part, encoding=encoding):
            part = "?"[:width] + " " * (width - 1)
        elif get_cwidth(part) != width:
            shown = part[0].translate(_FLAG_LETTERS)
            if get_cwidth(shown) > width:
                shown = _UNCLEAR_WIDTH_REPLACEMENT[:width]
            part = shown + " " * (width - get_cwidth(shown))
        parts.append(part)
    return "".join(parts)


def _can_encode(text: str, *, encoding: str) -> bool:
    try:
        text.encode(encoding)
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class _PlainCells:
    """Draw something with only what prompt_toolkit shows as Rich measured it, and without links."""

    drawing: RenderableType
    encoding: str

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        """Yield the drawing with links removed and every character's width agreed."""
        for segment in Segment.strip_links(console.render(self.drawing, options)):
            text = _with_agreed_widths(segment.text, encoding=self.encoding)
            yield Segment(text, segment.style, segment.control)


def _draw(model: ScreenModel, *, output: Output) -> ANSI:
    """Draw the model at the terminal's current size."""
    size = output.get_size()
    encoding = output.encoding()
    drawn = io.BytesIO()
    # Rich picks borders and symbols that the encoding of its file can hold
    file = io.TextIOWrapper(drawn, encoding=encoding, errors="replace", newline="")
    console = Console(
        file=file,
        width=size.columns,
        height=size.rows,
        force_terminal=True,
        color_system="standard",
        legacy_windows=False,
        highlight=False,
    )
    drawing = model.render(width=size.columns, height=size.rows)
    console.print(_PlainCells(drawing, encoding=encoding))
    file.flush()
    return ANSI(drawn.getvalue().decode(encoding).removesuffix("\n"))


def _drop_unknown_key(waiting: deque[KeyPress]) -> bool:
    """Remove the rest of a key that starts with an escape character but is not Esc.

    Esc arrives alone. Alt with a letter, and keys prompt_toolkit has no name for, arrive as an
    escape character with more characters right behind it.

    Args:
        waiting: The key presses read together with the escape character.

    Returns:
        bool: Whether there was such a key.
    """
    if not waiting or waiting[0].key in {Keys.Escape, Keys.ControlC}:
        return False
    first = waiting.popleft().key
    if first == "[":
        # Parameters follow, then one character from "@" to "~" ends the sequence
        while waiting and not isinstance(waiting[0].key, Keys):
            if "@" <= waiting.popleft().key <= "~":
                break
    elif first == "O" and waiting and not isinstance(waiting[0].key, Keys):
        waiting.popleft()
    return True


class _KeySender:
    """Send each key a person presses to a model by name, and close the screen when it says so."""

    def __init__(self, model: ScreenModel):
        self._model = model
        self._is_same_read = False
        self._has_text_in_read = False

    def bindings(self) -> KeyBindings:
        """Return what prompt_toolkit calls for each key."""
        bindings = KeyBindings()
        for key in _KEY_NAMES:
            bindings.add(key, eager=key is Keys.Escape)(self._press_named)
        bindings.add(Keys.BracketedPaste)(self._press_pasted)
        bindings.add(Keys.Any)(self._press_typed)
        return bindings

    def _press(self, event: KeyPressEvent, *, name: str) -> None:
        # Pasted text can go on after the character that closed the screen
        if event.app.is_done:
            return
        outcome = self._model.press(name)
        if outcome is not None:
            event.app.exit(result=outcome)

    def _is_pasted(self, event: KeyPressEvent, *, is_text: bool) -> bool:
        """Report whether a character came with others, which a person's own key press does not.

        A terminal that does not mark pasted text sends it as keys, all in one read.
        """
        waiting = event.key_processor.input_queue
        had_text = self._is_same_read and self._has_text_in_read
        self._has_text_in_read = had_text or is_text
        self._is_same_read = bool(waiting)
        return is_text and (had_text or any(not isinstance(press.key, Keys) for press in waiting))

    def _press_named(self, event: KeyPressEvent) -> None:
        self._is_pasted(event, is_text=False)
        key = Keys(event.key_sequence[0].key)
        if key is Keys.Escape and _drop_unknown_key(event.key_processor.input_queue):
            return
        self._press(event, name=_KEY_NAMES[key])

    def _press_typed(self, event: KeyPressEvent) -> None:
        # This also gets the keys that have a name in prompt_toolkit but not here
        is_text = not isinstance(event.key_sequence[0].key, Keys)
        is_pasted = self._is_pasted(event, is_text=is_text)
        if is_text and (self._model.takes_text or not is_pasted):
            self._press_characters(event)

    def _press_pasted(self, event: KeyPressEvent) -> None:
        self._is_pasted(event, is_text=False)
        # In a list, a letter of the pasted text could start the clean
        if self._model.takes_text:
            self._press_characters(event)

    def _press_characters(self, event: KeyPressEvent) -> None:
        for character in event.data:
            # Line breaks and control characters cannot be part of a name
            if character.isprintable():
                self._press(event, name="space" if character == " " else character)


def _run_application(model: ScreenModel, *, keyboard: Input, output: Output) -> ScreenOutcome:
    """Show the model until a key closes it."""

    def draw() -> ANSI:
        # prompt_toolkit draws once more while it closes, also after a drawing failed
        return ANSI("") if application.is_done else _draw(model, output=output)

    application: Application[ScreenOutcome] = Application(
        layout=Layout(Window(FormattedTextControl(draw), always_hide_cursor=True)),
        key_bindings=_KeySender(model).bindings(),
        full_screen=True,
        input=keyboard,
        output=output,
    )
    application.ttimeoutlen = _ESCAPE_DELAY_SECONDS

    def close_on_error(loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        error = context.get("exception")
        if isinstance(error, Exception) and not application.is_done:
            application.exit(exception=error)
        else:
            loop.default_exception_handler(context)

    def close_on_terminate() -> None:
        if not application.is_done:
            application.exit(result=ScreenOutcome.INTERRUPT)

    def set_handlers() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(close_on_error)
        # The default action ends purger with the terminal still in full-screen mode
        loop.add_signal_handler(signal.SIGTERM, close_on_terminate)

    try:
        # prompt_toolkit's own error handler prints the error and waits for Enter
        return asyncio.run(
            application.run_async(pre_run=set_handlers, set_exception_handler=False),
            # The default on macOS, kqueue, refuses some terminal devices
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    finally:
        # An error in the first drawing leaves the alternate screen open
        application.renderer.reset()


def discard_typed_ahead() -> None:
    """Drop keys typed so far, so none of them answers a question or list that nobody saw yet.

    Raises:
        OSError: If standard input is not a terminal anymore.
    """
    try:
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except termios.error as exc:
        msg = f"cannot read keys from standard input, expected a terminal: {exc}"
        raise OSError(msg) from exc


def run_screen(
    model: ScreenModel,
    *,
    input: Input | None = None,  # noqa: A002
    output: Output | None = None,
) -> ScreenOutcome:
    """Show a model on the whole terminal and send it every key until one closes the screen.

    The terminal goes back to how it was on every exit. An error from the model closes the screen,
    then reaches the caller. A disconnected keyboard raises `EOFError`. Keys typed on standard input
    before the screen opens are dropped.

    Args:
        model: What to show, and what each key does.
        input: Where keys come from. Defaults to standard input.
        output: Where to draw. Defaults to standard output.

    Returns:
        ScreenOutcome: How the person left the screen.

    Raises:
        OSError: If standard input is not a terminal anymore.
    """
    if input is None:
        discard_typed_ahead()
        input = create_input(sys.stdin)  # noqa: A001
    return _run_application(model, keyboard=input, output=output or create_output())
