"""Hold which cleanups a person selects, key by key."""

from collections.abc import Sequence

from rich.console import RenderableType

from purger.cleanup_menu import BusyRow, CleanupMenu, CleanupRow, RowGroup
from purger.selection_view import render_selection
from purger.terminal_screen import ScreenOutcome

PRESS_TO_CLEAN = "Press a to clean"
PRESS_TO_QUIT = "Press q to quit"
NOTHING_SELECTED = "Nothing is selected"
CANNOT_SELECT_BUSY = "This cannot be selected while its app is running"


class SelectionState:
    """Answer each key of the clean screen without touching a terminal.

    Attributes:
        menu: The choices of this run.
        message: What to tell the person, until the next key.
        filter_text: The text that visible rows contain. Empty shows every row.
        takes_text: Whether typed characters go to the filter, rather than act as keys.
        page_size: How many rows Page Up and Page Down move. The drawing sets it.
    """

    def __init__(self, menu: CleanupMenu, *, busy: Sequence[BusyRow] = ()) -> None:
        """Start with only the SAFE rows selected, so a risky cleanup always needs a key.

        Args:
            menu: The choices of this run, with at least one row.
            busy: The tools to list as skipped, after every choice.
        """
        self.menu = menu
        self.busy = tuple(busy)
        self.message: str | None = None
        self.filter_text = ""
        self.page_size = 1
        self._selected = {row for row in menu.rows if row.group is RowGroup.SAFE}
        # Stays when a filter hides it, so clearing the filter brings the highlight back
        self._last_highlighted: CleanupRow | BusyRow = menu.rows[0]
        self.takes_text = False

    @property
    def selected_rows(self) -> tuple[CleanupRow, ...]:
        """Return the selected rows in menu order, also those that the filter hides."""
        return tuple(row for row in self.menu.rows if row in self._selected)

    @property
    def visible_rows(self) -> tuple[CleanupRow | BusyRow, ...]:
        """Return the rows whose tool name or label contains the filter text."""
        wanted = self.filter_text.casefold()
        return tuple(
            row
            for row in (*self.menu.rows, *self.busy)
            if wanted in row.name.casefold() or wanted in row.label.casefold()
        )

    @property
    def highlighted(self) -> CleanupRow | BusyRow | None:
        """Return the row that Space acts on, or None when no row matches the filter."""
        visible = self.visible_rows
        if self._last_highlighted in visible:
            return self._last_highlighted
        return visible[0] if visible else None

    def is_selected(self, row: CleanupRow) -> bool:
        """Report whether a row is selected.

        Args:
            row: A row of the menu.

        Returns:
            bool: True when the row will be cleaned.
        """
        return row in self._selected

    def press(self, key: str) -> ScreenOutcome | None:
        """Change the state for one key.

        Args:
            key: A key name from `ScreenModel.press`, or the typed character itself.

        Returns:
            ScreenOutcome | None: How the screen closes, or None to stay open.
        """
        self.message = None
        if key == "interrupt":
            return ScreenOutcome.INTERRUPT
        if self.takes_text:
            self._edit_filter(key)
            return None
        match key:
            case "a":
                return self._start_clean()
            case "q":
                return ScreenOutcome.CLOSE
            case "space":
                self._toggle()
            case "/":
                self.takes_text = True
            case "enter":
                self.message = PRESS_TO_CLEAN
            case "escape":
                self._clear_filter()
            case _:
                self._move(key)
        return None

    def render(self, *, width: int, height: int) -> RenderableType:
        """Draw the current state.

        Args:
            width: The columns of the screen.
            height: The rows of the screen.

        Returns:
            RenderableType: The whole screen.
        """
        return render_selection(self, width=width, height=height)

    def _start_clean(self) -> ScreenOutcome | None:
        """Close the screen to clean, unless there is nothing to clean."""
        if self._selected or self.menu.approved:
            return ScreenOutcome.APPLY
        self.message = NOTHING_SELECTED
        return None

    def _clear_filter(self) -> None:
        """Show every row again, or say how to quit when every row shows already."""
        if self.filter_text:
            self.filter_text = ""
        else:
            self.message = PRESS_TO_QUIT

    def _edit_filter(self, key: str) -> None:
        """Change the filter for one key while a person types it."""
        match key:
            case "enter":
                self.takes_text = False
            case "escape":
                self.takes_text = False
                self.filter_text = ""
            case "backspace":
                self.filter_text = self.filter_text[:-1]
            case "space":
                self.filter_text += " "
            case _ if len(key) == 1:
                self.filter_text += key

    def _toggle(self) -> None:
        """Select the highlighted row, or take its selection back."""
        row = self.highlighted
        if isinstance(row, BusyRow):
            self.message = CANNOT_SELECT_BUSY
        elif row is not None:
            self._selected ^= {row}

    def _move(self, key: str) -> None:
        """Highlight another visible row, stopping at the first and the last."""
        visible = self.visible_rows
        row = self.highlighted
        if row is None:
            return
        last = len(visible) - 1
        steps = {
            "up": -1,
            "down": 1,
            "pageup": -self.page_size,
            "pagedown": self.page_size,
            "home": -last,
            "end": last,
        }
        place = visible.index(row) + steps.get(key, 0)
        self._last_highlighted = visible[min(max(place, 0), last)]
