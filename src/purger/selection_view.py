"""Draw the clean screen: the list of cleanups, the details of one, and the keys."""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import groupby
from typing import TYPE_CHECKING

from nclutils.strings import human_size
from rich.cells import cell_len, set_cell_size
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.panel import Panel
from rich.segment import Segment, SegmentLines
from rich.text import Text

from purger.cleanup_menu import BusyRow, CleanupRow, RowGroup, selection_size
from purger.details import merge, printable
from purger.plugin import RiskLevel, SizeBreakdownRow
from purger.styles import TIER_STYLES, freed_style, size_style, styled_size

if TYPE_CHECKING:
    from purger.selection_state import SelectionState

CANNOT_BE_RECOVERED = RowGroup.NOT_RECOVERABLE.value
RUNS_WITH_SUDO = "Runs with sudo"
BUSY_EXPLANATION = (
    "purger skips this, because the app is running and could be using the files. "
    "Quit the app, then run purger again."
)
_LIST_TITLE = "Clean caches"
_DETAILS_TITLE = "Details"
_NO_MATCH = "No cleanup matches the filter"
_SUDO_MARK = "(sudo)"

_SIDE_BY_SIDE_COLUMNS = 110
_LIST_WIDTH_PERCENT = 55
_BORDER_SIZE = 2
_MIN_LIST_LINES = 5
# The usual and the largest share of the height for details below the list. Keeping to the
# usual share stops the list from changing height with every step.
_DETAILS_PERCENT = 40
_MAX_DETAILS_PERCENT = 60
# Items worth taking room from the list for
_WANTED_ITEMS = 4
_GAP = "  "

_ACTIVE_STYLE = "cyan"
_SELECTED_STYLE = "green"
_ATTENTION_STYLE = "yellow"
_GROUP_STYLES: dict[RowGroup, str] = {
    RowGroup.SAFE: TIER_STYLES[RiskLevel.SAFE],
    RowGroup.RECOVERABLE: TIER_STYLES[RiskLevel.CAUTION],
    RowGroup.NOT_RECOVERABLE: TIER_STYLES[RiskLevel.CAUTION],
    RowGroup.DANGEROUS: TIER_STYLES[RiskLevel.DANGEROUS],
    RowGroup.BUSY: "dim",
}

type _Line = list[Segment]


@dataclass(frozen=True)
class _Symbols:
    """The symbols of the screen, so a terminal without Unicode can get plain ones."""

    pointer: str
    selected: str
    unselected: str
    divider: str
    ellipsis: str
    unsafe: str
    above: str
    below: str
    border: str


_UNICODE = _Symbols(
    pointer="\u203a",
    selected="\u25cf",
    unselected="\u25cb",
    divider="\u2502",
    ellipsis="\u2026",
    unsafe="\ufffd",
    above="\u2191",
    below="\u2193",
    border="\u2500",
)
_ASCII = _Symbols(
    pointer=">",
    selected="*",
    unselected="-",
    divider="|",
    ellipsis="...",
    unsafe="_",
    above="^",
    below="v",
    border="-",
)


def _shorten(text: str, width: int, *, symbols: _Symbols) -> str:
    """Make text safe to print and cut its end when it is too wide."""
    text = printable(text, replacement=symbols.unsafe)
    if cell_len(text) <= width:
        return text
    kept = max(width - cell_len(symbols.ellipsis), 0)
    return f"{set_cell_size(text, kept).rstrip()}{symbols.ellipsis}"[: max(width, 0)]


def _segments(console: Console, text: Text) -> "_Line":
    """Draw one line of text, keeping its base style, which `Text.render` drops without spans."""
    return list(Segment.apply_style(text.render(console), style=console.get_style(text.style)))


def _label_and_size(label: str, size: Text, *, width: int, symbols: _Symbols) -> Text:
    """Put a size at the right edge, cutting only the label to make room."""
    room = max(width - size.cell_len - len(_GAP), 0)
    shown = _shorten(label, room, symbols=symbols)
    return Text.assemble(f"{set_cell_size(shown, room)}{_GAP}", size)


@dataclass(frozen=True)
class _Screen:
    """Draw the state when printed, because the console decides which symbols it can show."""

    state: "SelectionState"
    width: int
    height: int

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        """Yield the panes, then the key line."""
        symbols = _ASCII if options.ascii_only else _UNICODE
        body_height = self.height - 1
        if self.width >= _SIDE_BY_SIDE_COLUMNS:
            list_width = self.width * _LIST_WIDTH_PERCENT // 100
            left = self._list_pane(console, width=list_width, height=body_height, symbols=symbols)
            right = self._details_pane(
                console, width=self.width - list_width, height=body_height, symbols=symbols
            )
            body = [[*one, *other] for one, other in zip(left, right, strict=True)]
        else:
            details_height = self._details_height(console)
            body = self._list_pane(
                console, width=self.width, height=body_height - details_height, symbols=symbols
            )
            if details_height:
                body += self._details_pane(
                    console, width=self.width, height=details_height, symbols=symbols
                )
        keys = _segments(console, self._key_line(symbols=symbols))
        # The panes have a smallest size, so a tiny terminal shows only a part of them.
        for line in [*body[: max(body_height, 0)], keys]:
            yield from Segment.adjust_line_length(line, self.width, pad=False)
            yield Segment.line()

    @cached_property
    def _highlighted(self) -> CleanupRow | BusyRow | None:
        """Return the highlighted row, found once for the whole drawing."""
        return self.state.highlighted

    # The list

    def _list_pane(
        self, console: Console, *, width: int, height: int, symbols: _Symbols
    ) -> list[_Line]:
        """Return the rows that fit, with the highlighted one among them."""
        state = self.state
        inner = max(width - _BORDER_SIZE, 1)
        visible = state.visible_rows
        highlighted = state.highlighted
        shown = _scrolled(visible, highlighted=highlighted, height=height - _BORDER_SIZE)
        shown_rows = [line for line in shown if isinstance(line, CleanupRow | BusyRow)]
        state.page_size = max(len(shown_rows), 1)
        above = visible.index(shown_rows[0]) if shown_rows else 0
        below = len(visible) - above - len(shown_rows)
        widths = _RowWidths.fit(state.menu.rows, busy=state.busy, width=inner)
        content = [
            self._row(line, widths=widths, width=inner, symbols=symbols)
            if isinstance(line, CleanupRow | BusyRow)
            else Text(f" {line}", style=f"bold {_GROUP_STYLES[line]}")
            if line
            else Text()
            for line in shown
        ]
        title = _LIST_TITLE
        if state.takes_text or state.filter_text:
            title += f", filter: {state.filter_text}"
        place = visible.index(highlighted) + 1 if highlighted is not None else 0
        return _pane(
            console,
            title=_edge(
                title,
                f"{symbols.above} {above} more" if above else "",
                width=width,
                symbols=symbols,
            ),
            subtitle=_edge(
                f"{symbols.below} {below} more" if below else "",
                f"{place} of {len(visible)}",
                width=width,
                symbols=symbols,
            ),
            content=[_segments(console, text) for text in content],
            width=width,
            height=height,
            is_active=True,
        )

    def _row(
        self,
        row: CleanupRow | BusyRow,
        *,
        widths: "_RowWidths",
        width: int,
        symbols: _Symbols,
    ) -> Text:
        """Return one line of the list."""
        if isinstance(row, BusyRow):
            # Space that cannot be cleaned this run needs no emphasis.
            mark, sudo, size_color = (" ", ""), "", "dim"
        else:
            is_selected = self.state.is_selected(row)
            mark = (
                (symbols.selected, _SELECTED_STYLE) if is_selected else (symbols.unselected, "dim")
            )
            sudo = _SUDO_MARK if row.needs_sudo else ""
            size_color = size_style(row.size.known_bytes)
        is_highlighted = row is self._highlighted
        label = _shorten(row.label, widths.label, symbols=symbols)
        text = Text.assemble(
            f" {symbols.pointer if is_highlighted else ' '} ",
            mark,
            " ",
            (set_cell_size(row.name, widths.name), "bold"),
            _GAP,
            set_cell_size(label, widths.label),
            _GAP,
            (f"{sudo:<{widths.sudo}}", _ATTENTION_STYLE),
            (f"{row.size.text:>{widths.size}}", size_color),
            " ",
        )
        text.truncate(width)
        if is_highlighted:
            text.stylize("reverse")
        return text

    # The details

    def _details_height(self, console: Console) -> int:
        """Return the height of a details pane below the list, or 0 when there is no room."""
        room = self.height - 1 - _MIN_LIST_LINES - _BORDER_SIZE
        most = min(self.height * _MAX_DETAILS_PERCENT // 100, room)
        explanation = self._explanation(console, width=self._details_width(self.width))
        items = self._items
        wanted = len(explanation) + _BORDER_SIZE
        if items:
            wanted += 1 + min(len(items), _WANTED_ITEMS + 1)
        height = min(max(self.height * _DETAILS_PERCENT // 100, wanted), most)
        return height if height > _BORDER_SIZE else 0

    @staticmethod
    def _details_width(width: int) -> int:
        """Return the cells for text inside the pane, with a margin on each side."""
        return max(width - _BORDER_SIZE - 2, 1)

    def _details_pane(
        self, console: Console, *, width: int, height: int, symbols: _Symbols
    ) -> list[_Line]:
        """Return what the highlighted row removes, and as many of its items as fit."""
        text_width = self._details_width(width)
        lines = self._explanation(console, width=text_width)
        room = height - _BORDER_SIZE
        items = self._items
        # One line stays blank between the explanation and the items.
        items_room = room - len(lines) - 1
        if items and items_room > 0:
            shown = items if len(items) <= items_room else items[: items_room - 1]
            texts = [
                _label_and_size(
                    item.label,
                    styled_size(item.size_bytes),
                    width=text_width,
                    symbols=symbols,
                )
                for item in shown
            ]
            if len(shown) < len(items):
                texts.append(Text(f"and {len(items) - len(shown)} more", style="dim"))
            lines += [[], *(_segments(console, text) for text in texts)]
        return _pane(
            console,
            title=Text(_DETAILS_TITLE, style="bold"),
            subtitle=Text(symbols.ellipsis) if len(lines) > room else None,
            content=[[Segment(" "), *line] for line in lines],
            width=width,
            height=height,
            is_active=False,
        )

    def _explanation(self, console: Console, *, width: int) -> list[_Line]:
        """Return the message and everything about the row except its items, wrapped."""
        parts: list[Text] = []
        if self.state.message is not None:
            parts.append(Text(self.state.message, style=f"bold {_ATTENTION_STYLE}"))
        row = self._highlighted
        if row is None:
            parts.append(Text(_NO_MATCH))
        elif isinstance(row, BusyRow):
            parts.append(Text(BUSY_EXPLANATION))
        else:
            # First, because a small panel cuts the end of a long explanation.
            if any(not report.action.is_recoverable for report in row.reports):
                parts.append(Text(CANNOT_BE_RECOVERED, style=f"bold {_ATTENTION_STYLE}"))
            if row.needs_sudo:
                parts.append(Text(RUNS_WITH_SUDO, style=_ATTENTION_STYLE))
            for report in row.reports:
                if row.group is RowGroup.SAFE:
                    parts.append(
                        Text.assemble(
                            (f"{report.action.label}{_GAP}", "bold"),
                            styled_size(report.size_bytes),
                        )
                    )
                parts.append(Text(report.action.description))
            if row.size_limit is not None:
                limit = human_size(row.size_limit)
                parts.append(Text(f"Frees up to {limit}, the size of the whole {row.name} cache."))
        options = console.options.update(width=width, height=None)
        return [line for part in parts for line in console.render_lines(part, options)]

    @cached_property
    def _items(self) -> list[SizeBreakdownRow]:
        """Return what the row holds, starting with the items that a command names."""
        row = self._highlighted
        if row is None:
            return []
        if isinstance(row, BusyRow):
            return list(row.items)
        named = merge(item for r in row.reports if r.found_arguments for item in r.details)
        others = merge(item for r in row.reports if not r.found_arguments for item in r.details)
        return [*named, *others]

    # The keys

    def _key_line(self, *, symbols: _Symbols) -> Text:
        """Name the keys that do something now, leaving out whole hints that do not fit."""
        state = self.state
        if state.takes_text:
            return _fitting_hints(
                [("enter", "keep"), ("esc", "clear")], [], width=self.width, symbols=symbols
            )
        selected = state.selected_rows
        approved = state.menu.approved
        count = f"{len(approved)} safe + {len(selected)}" if approved else str(len(selected))
        size = selection_size([*approved, *selected])
        clean = Text.assemble(f"clean {count} (", (size.text, freed_style(size.known_bytes)), ")")
        row_hints: list[tuple[str, str | Text]] = []
        if isinstance(state.highlighted, CleanupRow):
            row_hints.append(
                ("space", "skip" if state.is_selected(state.highlighted) else "select")
            )
        row_hints.append(("/", "filter"))
        if state.filter_text:
            row_hints.append(("esc", "clear filter"))
        return _fitting_hints(
            [("a", clean), ("q", "quit")],
            row_hints,
            width=self.width,
            symbols=symbols,
        )


@dataclass(frozen=True)
class _RowWidths:
    """How many cells each column of the list has."""

    name: int
    label: int
    sudo: int
    size: int

    @classmethod
    def fit(
        cls, rows: Sequence[CleanupRow], *, busy: Sequence[BusyRow], width: int
    ) -> "_RowWidths":
        """Give the name, the sudo mark, and the size what they need, and the label the rest."""
        name = max(cell_len(row.name) for row in (*rows, *busy))
        size = max(len(row.size.text) for row in (*rows, *busy))
        sudo = len(_SUDO_MARK + _GAP) if any(row.needs_sudo for row in rows) else 0
        # 6 = the pointer and the selection mark with their spaces, and a space at the end
        room = width - 6 - name - size - sudo - 2 * len(_GAP)
        return cls(name=name, label=max(room, 0), sudo=sudo, size=size)


def _scrolled(
    rows: Sequence[CleanupRow | BusyRow],
    *,
    highlighted: CleanupRow | BusyRow | None,
    height: int,
) -> list[CleanupRow | BusyRow | RowGroup | None]:
    """Return the rows and group headings in view, with None for a blank line between groups.

    The highlighted row stays near the middle, and the first line always names
    the group of the rows after it.
    """
    lines: list[CleanupRow | BusyRow | RowGroup | None] = []
    for group, group_rows in groupby(rows, key=lambda row: row.group):
        lines += [*([None] if lines else []), group, *group_rows]
    if highlighted is None or height <= 0:
        return []
    top = max(min(lines.index(highlighted) - height // 2, len(lines) - height), 0)
    # A group whose rows are all out of view needs neither its heading nor its blank line.
    if lines[top] is not highlighted and lines[top + 1 : top + 2] == [None]:
        top += 1
    if lines[top] is None:
        top += 1
    shown = lines[top : top + height]
    first = shown[0]
    if isinstance(first, CleanupRow | BusyRow) and first is not highlighted:
        shown[0] = first.group
    return shown


def _fitting_hints(
    closing: Sequence[tuple[str, str | Text]],
    others: Sequence[tuple[str, str | Text]],
    *,
    width: int,
    symbols: _Symbols,
) -> Text:
    """Join key hints, with a divider between those that close the screen and the others."""
    line = Text()
    for place, (key, action) in enumerate([*closing, *others]):
        gap = f"{_GAP}{symbols.divider}{_GAP}" if place == len(closing) else _GAP
        hint = Text.assemble(gap, (key, f"bold {_ACTIVE_STYLE}"), " ", action)
        if place and line.cell_len + hint.cell_len > width:
            break
        line.append_text(hint)
    return line


def _edge(left: str, right: str, *, width: int, symbols: _Symbols) -> Text:
    """Put text at both ends of a border line, with the border between them."""
    # 6 = the corners, one border character and one space at each end
    room = max(width - 6, 0)
    left = _shorten(left, max(room - cell_len(right) - 3, 0) if right else room, symbols=symbols)
    if not left or not right:
        return Text(left or right, style="bold" if left else "")
    border = symbols.border * (room - cell_len(left) - cell_len(right) - 2)
    return Text.assemble((left, "bold"), (f" {border} ", _ACTIVE_STYLE), right)


def _pane(
    console: Console,
    *,
    title: Text,
    subtitle: Text | None,
    content: list[_Line],
    width: int,
    height: int,
    is_active: bool,
) -> list[_Line]:
    """Draw a border of an exact size around lines, cutting what does not fit."""
    inner = max(width - _BORDER_SIZE, 1)
    height = max(height, _BORDER_SIZE)
    lines = [Segment.adjust_line_length(line, inner) for line in content[: height - _BORDER_SIZE]]
    panel = Panel(
        SegmentLines(lines, new_lines=True),
        title=title,
        title_align="left",
        subtitle=subtitle,
        subtitle_align="right",
        border_style=_ACTIVE_STYLE if is_active else "dim",
        width=width,
        height=height,
        padding=0,
    )
    return console.render_lines(panel, console.options.update(width=width, height=height))


def render_selection(state: "SelectionState", *, width: int, height: int) -> RenderableType:
    """Draw the clean screen, with the details beside the list when there is room.

    Args:
        state: What is selected and highlighted. Drawing sets its `page_size`.
        width: The columns of the terminal.
        height: The rows of the terminal.

    Returns:
        RenderableType: A drawing of at most `width` by `height`, with the keys on its last line.
    """
    return _Screen(state=state, width=width, height=height)
