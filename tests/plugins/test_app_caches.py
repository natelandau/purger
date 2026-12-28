"""Tests for the app-caches plugin."""

from pathlib import Path

import pytest

from purger.config import Config
from purger.plugin import OperatingSystem
from purger.plugins import app_caches
from purger.plugins._mac_apps import app_is_running
from purger.sizing import measure_action

_ELECTRON_CACHES = {"Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"}
_EDITOR_CACHES = _ELECTRON_CACHES | {"CachedData", "CachedExtensionVSIXs"}
_USER_DATA = {"User", "Service Worker", "Local Storage", "Cookies"}


def test_app_caches_is_macos_only() -> None:
    """Verify the plugin applies only on macOS."""
    # Given / When / Then
    assert app_caches.PLUGIN.operating_systems == (OperatingSystem.MACOS,)


@pytest.mark.parametrize(
    ("bundle_name", "cmdline", "expected"),
    [
        ("Cursor", ["/Applications/Cursor.app/Contents/MacOS/Cursor"], True),
        (
            "Slack",
            ["/Applications/Slack.app/Contents/Frameworks/Slack Helper.app/x", "--type=gpu"],
            True,
        ),
        ("Google Chrome", ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"], True),
        ("Cursor", ["/Applications/Grok Build.app/Contents/MacOS/Cursor"], False),
        ("Dia", ["/Applications/My Dia.app/Contents/MacOS/Dia"], False),
        ("Cursor", ["/bin/ls", "/Applications/Cursor.app/Contents/MacOS"], False),
        ("Cursor", [], False),
    ],
    ids=[
        "app",
        "helper",
        "name-with-space",
        "same-program-name",
        "longer-name",
        "argument",
        "none",
    ],
)
def test_app_is_running_matches_the_bundle(
    bundle_name: str, cmdline: list[str], expected: bool
) -> None:
    """Verify only a program inside the app's own bundle counts as the app."""
    # Given / When / Then
    assert app_is_running(bundle_name)(cmdline) is expected


@pytest.mark.parametrize(
    ("name", "folder", "bundle_name", "caches"),
    [
        ("slack", "Slack", "Slack", _ELECTRON_CACHES),
        ("discord", "discord", "Discord", _ELECTRON_CACHES),
        ("cursor", "Cursor", "Cursor", _EDITOR_CACHES),
        ("vscode", "Code", "Visual Studio Code", _EDITOR_CACHES),
        ("obsidian", "obsidian", "Obsidian", _ELECTRON_CACHES),
    ],
)
def test_app_caches_leave_user_data(
    name: str, folder: str, bundle_name: str, caches: set[str], sandbox_home: Path
) -> None:
    """Verify each app offers its cache folders, keeps its user data, and waits for its own app."""
    # Given
    app_folder = sandbox_home / "Library" / "Application Support" / folder
    for child in _EDITOR_CACHES | _USER_DATA:
        (app_folder / child).mkdir(parents=True)
        (app_folder / child / "data").write_bytes(b"x" * 10_000)
    action = next(a for a in app_caches.PLUGIN.actions if a.name == name)

    # When
    report = measure_action(action, settings=Config().settings_for(app_caches.PLUGIN))

    # Then
    assert {path.name for path in report.resolved_paths} == caches
    assert action.skip_while_running is not None
    assert action.skip_while_running([f"/Applications/{bundle_name}.app/Contents/MacOS/x"])


@pytest.mark.parametrize(("child", "expected"), [("Cache", True), ("User", False)])
def test_app_caches_available_only_with_a_cache(
    child: str, expected: bool, sandbox_home: Path
) -> None:
    """Verify the plugin applies only when some app has a cache to clean."""
    # Given
    (sandbox_home / "Library" / "Application Support" / "Code" / child).mkdir(parents=True)
    assert app_caches.PLUGIN.skip_unless is not None

    # When / Then
    assert app_caches.PLUGIN.skip_unless() is expected
