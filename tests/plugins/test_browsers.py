"""Tests for the browsers plugin."""

from pathlib import Path

import pytest

from purger.config import Config
from purger.plugin import OperatingSystem
from purger.plugins import browsers
from purger.sizing import measure_action


def test_browsers_is_macos_only() -> None:
    """Verify the plugin applies only on macOS."""
    # Given / When / Then
    assert browsers.PLUGIN.operating_systems == (OperatingSystem.MACOS,)


@pytest.mark.parametrize(
    ("name", "folder", "bundle_name"),
    [
        ("chrome", "Google/Chrome", "Google Chrome"),
        ("dia", "Dia", "Dia"),
        ("brave", "BraveSoftware/Brave-Browser", "Brave Browser"),
        ("vivaldi", "Vivaldi", "Vivaldi"),
    ],
)
def test_browser_caches_leave_profiles(
    name: str, folder: str, bundle_name: str, sandbox_home: Path
) -> None:
    """Verify each browser offers its cache, keeps its profiles, and waits for its own app."""
    # Given
    cache = sandbox_home / "Library" / "Caches" / folder / "Default"
    profile = sandbox_home / "Library" / "Application Support" / folder / "Default"
    for path in (cache, profile):
        path.mkdir(parents=True)
        (path / "data").write_bytes(b"x" * 10_000)
    action = next(a for a in browsers.PLUGIN.actions if a.name == name)
    assert browsers.PLUGIN.skip_unless is not None

    # When
    report = measure_action(action, settings=Config().settings_for(browsers.PLUGIN))

    # Then
    assert report.resolved_paths == [cache]
    assert browsers.PLUGIN.skip_unless() is True
    assert action.skip_while_running is not None
    assert action.skip_while_running([f"/Applications/{bundle_name}.app/Contents/MacOS/x"])
