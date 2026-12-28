"""Tests for the maestro plugin."""

from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from purger.config import Config
from purger.plugins import maestro
from purger.safety import macos_user_temp_folder
from purger.sizing import measure_action


@pytest.mark.parametrize(
    ("xdg_state_home", "expected"),
    [
        (None, ("~/.maestro/tests/*", "~/.local/state/maestro/tests/*")),
        ("/Users/me/state/", ("~/.maestro/tests/*", "/Users/me/state/maestro/tests/*")),
    ],
)
def test_maestro_output_follows_xdg_state_home(
    xdg_state_home: str | None, expected: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify both the documented and the XDG test output folders are cleaned."""
    # Given
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    if xdg_state_home is not None:
        monkeypatch.setenv("XDG_STATE_HOME", xdg_state_home)

    # When / Then
    assert maestro.maestro_test_output_globs() == expected


def _user_temp_folder() -> Path:
    folder = macos_user_temp_folder()
    assert folder is not None
    return folder


@pytest.mark.parametrize(
    ("has_output", "has_temp"),
    [(True, False), (False, True), (False, False)],
    ids=["output", "temp-only", "nothing-to-clean"],
)
def test_maestro_available_only_with_output(
    has_output: bool, has_temp: bool, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify the plugin applies only with run output or temp folders to clean."""
    # Given
    if has_output:
        (tmp_path / ".maestro" / "tests" / "2026-11-10_041643").mkdir(parents=True)
    if has_temp:
        (_user_temp_folder() / "maestro_xctestrunner_xcodebuild_output1").mkdir()
    mocker.patch("purger.sizing.invoking_home", return_value=tmp_path)
    mocker.patch.object(maestro, "MAESTRO_TEST_OUTPUT_GLOBS", ("~/.maestro/tests/*",))
    assert maestro.PLUGIN.skip_unless is not None

    # When / Then
    assert maestro.PLUGIN.skip_unless() is (has_output or has_temp)


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        (["/usr/bin/java", "-classpath", "/x/lib/*", "maestro.cli.AppKt", "test"], True),
        (["/bin/zsh"], False),
    ],
    ids=["maestro", "other"],
)
def test_maestro_skipped_while_maestro_runs(cmdline: list[str], expected: bool) -> None:
    """Verify only a Maestro JVM process makes the plugin busy."""
    # Given
    assert maestro.PLUGIN.skip_while_running is not None

    # When / Then
    assert maestro.PLUGIN.skip_while_running(cmdline) is expected


def test_maestro_temp_covers_only_its_own_folders() -> None:
    """Verify the cleanup offers Maestro's build folders and leaves the rest of the temp folder."""
    # Given
    temp = _user_temp_folder()
    ours = temp / "maestro_xctestrunner_xcodebuild_output123"
    for folder in (ours, temp / "other"):
        folder.mkdir()
        (folder / "data").write_bytes(b"x" * 10_000)
    action = next(a for a in maestro.PLUGIN.actions if a.name == "temp")

    # When
    report = measure_action(action, settings=Config().settings_for(maestro.PLUGIN))

    # Then
    assert report.resolved_paths == [ours]


def test_maestro_without_a_user_temp_folder(mocker: MockerFixture) -> None:
    """Verify a system without a per-user temp folder has no temp folders to clean."""
    # Given
    mocker.patch("purger.safety._macos_user_folder", return_value=None)

    # When / Then
    assert maestro.maestro_temp_folders() == []
