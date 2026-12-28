"""Tests for the simulators plugin."""

import json
from pathlib import Path

import pytest
from nclutils.sh import ShellCommandFailedError
from pytest_mock import MockerFixture

from purger.config import Config
from purger.details import merge
from purger.plugin import Action, PluginSettings, reset_run_caches
from purger.plugins import simulators
from purger.reports import Status
from purger.runner import run_action
from purger.sizing import disk_usage, measure_action
from tests.conftest import make_completed

FIRST_UDID = "D7457909-69F1-43FC-A8A1-A1A0650D7DED"
SECOND_UDID = "AC3D0750-2963-454A-82DE-8919EB171BAC"


@pytest.fixture(autouse=True)
def _fresh_listing() -> None:
    """Forget the cached simctl listing so each test reads its own mock."""
    reset_run_caches()


def _mock_listing(mocker: MockerFixture, listing: str) -> None:
    mocker.patch(
        "purger.plugins.simulators.run_command",
        autospec=True,
        return_value=make_completed(stdout=listing),
    )


def _simctl_listing(tmp_path: Path) -> str:
    return json.dumps(
        {
            "devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-17-0": [
                    {"isAvailable": False, "udid": FIRST_UDID, "dataPath": f"{tmp_path}/OLD/data"},
                ],
                "com.apple.CoreSimulator.SimRuntime.iOS-27-1": [
                    {"isAvailable": True, "dataPath": f"{tmp_path}/NEW/data"},
                    {"isAvailable": False},
                ],
            }
        }
    )


def test_simulators_size_counts_only_unavailable_devices(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify the size covers each unavailable device's folder and skips available ones."""
    # Given
    for device, size in (("OLD", 10_000), ("NEW", 50_000)):
        (tmp_path / device / "data").mkdir(parents=True)
        (tmp_path / device / "data" / "disk").write_bytes(b"x" * size)
    _mock_listing(mocker, _simctl_listing(tmp_path))

    # When
    report = measure_action(
        simulators.PLUGIN.actions[0], settings=Config().settings_for(simulators.PLUGIN)
    )

    # Then
    assert report.size_bytes == disk_usage([tmp_path / "OLD"])


def test_simulators_size_breakdown_label_device_and_runtime(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify each size breakdown row shows its name and runtime."""
    # Given
    listing = json.dumps(
        {
            "devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-17-5": [
                    {"name": "iPhone 15", "isAvailable": False, "dataPath": f"{tmp_path}/D/data"},
                ],
            }
        }
    )
    _mock_listing(mocker, listing)

    # When
    rows = simulators.one_row_per_device(
        {tmp_path / "D": 5}, Config().settings_for(simulators.PLUGIN)
    )

    # Then
    assert [(row.label, row.size_bytes) for row in rows] == [("iPhone 15 (iOS 17.5)", 5)]


def test_simulators_size_matches_folders_with_glob_characters(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify a device folder whose path holds glob characters is still measured."""
    # Given
    base = tmp_path / "home [x]"
    (base / "OLD" / "data").mkdir(parents=True)
    (base / "OLD" / "data" / "disk").write_bytes(b"x" * 10_000)
    _mock_listing(mocker, _simctl_listing(base))

    # When
    report = measure_action(
        simulators.PLUGIN.actions[0], settings=Config().settings_for(simulators.PLUGIN)
    )

    # Then
    assert report.resolved_paths == [base / "OLD"]
    assert report.size_bytes == disk_usage([base / "OLD"])


def test_simulators_size_breakdown_keep_same_named_devices_apart(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify two devices with the same name and runtime stay separate rows after merging."""
    # Given
    listing = json.dumps(
        {
            "devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-17-5": [
                    {"name": "iPhone 15", "isAvailable": False, "dataPath": f"{tmp_path}/A/data"},
                    {"name": "iPhone 15", "isAvailable": False, "dataPath": f"{tmp_path}/B/data"},
                ],
            }
        }
    )
    _mock_listing(mocker, listing)
    sizes = {tmp_path / "A": 5, tmp_path / "B": 7}

    # When
    rows = merge(simulators.one_row_per_device(sizes, Config().settings_for(simulators.PLUGIN)))

    # Then
    assert [row.size_bytes for row in rows] == [7, 5]


def test_simulators_unavailable_until_first_launch_finishes(mocker: MockerFixture) -> None:
    """Verify simctl is never called while Xcode's first-launch setup is unfinished."""
    # Given
    run = mocker.patch(
        "purger.runner.run_command",
        autospec=True,
        side_effect=[make_completed(), make_completed(returncode=1)],
    )

    # When / Then
    assert simulators.xcode_first_launch_is_complete() is False
    assert run.call_args.args[0] == ["xcodebuild", "-checkFirstLaunchStatus"]


def test_simulators_never_run_xcodebuild_without_developer_tools(mocker: MockerFixture) -> None:
    """Verify the xcodebuild shim, which opens an install dialog, is skipped without tools."""
    # Given
    run = mocker.patch(
        "purger.runner.run_command", autospec=True, return_value=make_completed(returncode=2)
    )

    # When / Then
    assert simulators.xcode_first_launch_is_complete() is False
    run.assert_called_once()
    assert run.call_args.args[0] == ["xcode-select", "-p"]


def _device(folder: Path, **overrides: object) -> dict[str, object]:
    """Build a simctl entry for a device that a reset may erase, with the given fields changed."""
    return {
        "name": "iPhone 18 Pro",
        "udid": FIRST_UDID,
        "state": "Shutdown",
        "isAvailable": True,
        "dataPath": f"{folder}/data",
        "dataPathSize": 3_000_000_000,
        **overrides,
    }


def _mock_devices(mocker: MockerFixture, *devices: dict[str, object]) -> None:
    listing = json.dumps(
        {"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-27-2": list(devices)}}
    )
    _mock_listing(mocker, listing)


def _reset_action() -> Action:
    return next(action for action in simulators.PLUGIN.actions if action.name == "reset")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, [FIRST_UDID]),
        ({"state": "Booted"}, []),
        ({"state": "Creating"}, []),
        ({"isAvailable": False}, []),
        ({"isAvailable": None}, []),
        ({"dataPathSize": 99_000_000}, []),
        ({"udid": None}, []),
        ({"udid": "all"}, []),
        ({"name": "Crosstune Capture iPad"}, []),
        ({"name": "iPad mini"}, []),
        ({"name": "iPad [QA]"}, []),
    ],
    ids=[
        "shut-down",
        "booted",
        "being-created",
        "unavailable",
        "availability-unknown",
        "small",
        "no-udid",
        "udid-is-all",
        "kept-by-pattern",
        "kept-by-name",
        "kept-by-name-with-brackets",
    ],
)
def test_reset_selects_only_devices_it_may_erase(
    overrides: dict[str, object], expected: list[str], tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify a reset covers only large, working devices that are shut down and not kept."""
    # Given
    _mock_devices(mocker, _device(tmp_path / "A", **overrides))
    settings = PluginSettings(
        plugin="simulators", values={"keep": ("Crosstune Capture*", "iPad mini", "iPad [QA]")}
    )

    # When
    devices = simulators.resettable_devices(settings)

    # Then
    assert [device.udid for device in devices] == expected


def test_reset_names_and_sizes_each_device(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verify the erase command names every device, and its size covers their folders."""
    # Given
    for name in ("A", "B"):
        (tmp_path / name / "data").mkdir(parents=True)
        (tmp_path / name / "data" / "disk").write_bytes(b"x" * 10_000)
    _mock_devices(
        mocker,
        _device(tmp_path / "A"),
        _device(tmp_path / "B", udid=SECOND_UDID, name="iPad"),
    )

    # When
    report = measure_action(
        _reset_action(), settings=Config().settings_for(simulators.PLUGIN), with_details=True
    )

    # Then
    assert report.command_argv == ("xcrun", "simctl", "erase", FIRST_UDID, SECOND_UDID)
    assert report.size_bytes == disk_usage([tmp_path / "A", tmp_path / "B"])
    assert {row.label for row in report.details} == {"iPhone 18 Pro (iOS 27.2)", "iPad (iOS 27.2)"}


def test_reset_reports_a_device_booted_after_listing(tmp_path: Path, mocker: MockerFixture) -> None:
    """Verify simctl refusing a device that booted meanwhile fails the action with its message."""
    # Given
    (tmp_path / "A" / "data").mkdir(parents=True)
    _mock_devices(mocker, _device(tmp_path / "A"))
    report = measure_action(_reset_action(), settings=Config().settings_for(simulators.PLUGIN))
    mocker.patch(
        "purger.runner.run_command",
        autospec=True,
        side_effect=ShellCommandFailedError(msg="Unable to erase in current state: Booted"),
    )

    # When
    run_action(report, home=tmp_path, verbose=False, interactive=False)

    # Then
    assert report.status is Status.FAILED
    assert "Booted" in (report.error or "")


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("com.apple.CoreSimulator.SimRuntime.iOS-17-5", "iOS 17.5"),
        ("com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4", "iOS 27.2"),
        ("Unexpected", "Unexpected"),
    ],
    ids=["plain", "device-specific", "unknown-format"],
)
def test_runtime_name(key: str, expected: str) -> None:
    """Verify a runtime key shows as the system and version that Xcode shows."""
    # Given / When / Then
    assert simulators.runtime_name(key) == expected


def test_unavailable_deletes_only_measured_devices_that_are_not_kept(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify `keep` also protects a device that the installed Xcode cannot run."""
    # Given
    _mock_devices(
        mocker,
        _device(tmp_path / "A", isAvailable=False),
        _device(tmp_path / "B", isAvailable=False, udid=SECOND_UDID, name="Kept"),
    )
    action = next(a for a in simulators.PLUGIN.actions if a.name == "unavailable")

    # When
    report = measure_action(
        action, settings=PluginSettings(plugin="simulators", values={"keep": ("Kept",)})
    )

    # Then
    assert report.command_argv == ("xcrun", "simctl", "delete", FIRST_UDID)
