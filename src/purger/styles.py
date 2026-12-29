"""Colors that mean the same thing on every screen and table purger draws."""

from rich.text import Text

from purger.plugin import RiskLevel
from purger.reports import size_text

# Fixed cutoffs, so a color means the same amount of space on every run.
_VERY_LARGE_BYTES = 5_000_000_000
_LARGE_BYTES = 1_000_000_000
_SMALL_BYTES = 100_000_000

TIER_STYLES: dict[RiskLevel, str] = {
    RiskLevel.SAFE: "green",
    RiskLevel.CAUTION: "yellow",
    RiskLevel.DANGEROUS: "bold red",
}

# Freed space is a gain, so the sizes that warn in red and yellow show in green.
_FREED_STYLES = {"bold red": "bold green", "yellow": "bold green", "": "green", "dim": "dim"}


def size_style(size: int | None) -> str:
    """Pick the style that draws the eye to the caches holding the most space.

    Args:
        size: The size in bytes, or None when it is unknown.

    Returns:
        str: A rich style, empty for a size that needs no emphasis.
    """
    if size is None or size < _SMALL_BYTES:
        return "dim"
    if size >= _VERY_LARGE_BYTES:
        return "bold red"
    if size >= _LARGE_BYTES:
        return "yellow"
    return ""


def styled_size(size: int | None) -> Text:
    """Format a size in the color of how much space it holds.

    Args:
        size: The size in bytes, or None when it is unknown.

    Returns:
        Text: The formatted size.
    """
    return Text(size_text(size), style=size_style(size))


def freed_style(size: int | None) -> str:
    """Pick the style of space that a clean frees, in green so a gain never reads as a warning.

    Args:
        size: The bytes freed, or to be freed, or None when they are unknown.

    Returns:
        str: A rich style.
    """
    return _FREED_STYLES[size_style(size)]


def styled_freed(size: int | None) -> Text:
    """Format space that a clean freed, in the color of `freed_style`.

    Args:
        size: The freed bytes, or None when they are unknown.

    Returns:
        Text: The formatted size.
    """
    return Text(size_text(size), style=freed_style(size))


def styled_tier(risk_level: RiskLevel) -> Text:
    """Format a tier name in its color.

    Args:
        risk_level: The tier.

    Returns:
        Text: The tier name.
    """
    return Text(risk_level.value, style=TIER_STYLES[risk_level])
