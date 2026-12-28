"""Plugin for iOS and other Apple simulator devices."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from uuid import UUID

from nclutils.sh import run_command

from purger.details import tilde
from purger.plugin import (
    Action,
    OperatingSystem,
    PathSizes,
    Plugin,
    PluginSettings,
    RiskLevel,
    RunCommand,
    Setting,
    SizeBreakdownRow,
    SizeOfPaths,
    once_per_run,
)
from purger.runner import command_succeeds

LIST_DEVICES_COMMAND = ("xcrun", "simctl", "list", "devices", "--json")

# A device that was just reset still holds some system files, so it is not offered again.
MINIMUM_RESET_SIZE_BYTES = 100_000_000


def xcode_first_launch_is_complete() -> bool:
    """Report whether Xcode finished its first-launch setup.

    Before that setup, any simctl call makes macOS ask for an administrator
    password to install simulator components. `/usr/bin/xcodebuild` is a shim on
    every Mac that opens an install dialog when no developer tools exist, so
    `xcode-select -p`, which never prompts, runs first.

    Returns:
        bool: True when developer tools are selected and
            `xcodebuild -checkFirstLaunchStatus` exits zero.
    """
    return command_succeeds(["xcode-select", "-p"], timeout=10) and command_succeeds(
        ["xcodebuild", "-checkFirstLaunchStatus"], timeout=10
    )


@dataclass(frozen=True, kw_only=True)
class SimulatorDevice:
    """One simulator device, as simctl lists it.

    `is_available` is None when simctl does not say, so such a device is neither
    deleted as unavailable nor reset.
    """

    udid: str
    name: str
    runtime: str
    folder: Path
    is_available: bool | None
    is_shut_down: bool
    size_bytes: int

    @property
    def label(self) -> str:
        """Return the name and runtime, which together tell similar devices apart."""
        return f"{self.name} ({self.runtime})"


def parse_devices(listing: str) -> list[SimulatorDevice]:
    """Read the devices that have a folder on disk from a simctl listing.

    Args:
        listing: Output of `xcrun simctl list devices --json`.

    Returns:
        list[SimulatorDevice]: The devices of every runtime.
    """
    runtimes: dict[str, list[dict[str, Any]]] = json.loads(listing)["devices"]
    return [
        SimulatorDevice(
            udid=str(device.get("udid")),
            name=str(device.get("name", "Unknown")),
            runtime=runtime_name(runtime),
            folder=Path(str(device["dataPath"])).parent,
            is_available=device.get("isAvailable"),
            is_shut_down=device.get("state") == "Shutdown",
            size_bytes=int(device.get("dataPathSize") or 0),
        )
        for runtime, devices in runtimes.items()
        for device in devices
        if device.get("dataPath")
    ]


def runtime_name(key: str) -> str:
    """Turn a runtime key such as `com.apple.CoreSimulator.SimRuntime.iOS-17-5` into `iOS 17.5`.

    A runtime made for one device adds that device after the version, which the name leaves out.
    """
    _, _, short = key.rpartition("SimRuntime.")
    match = re.match(r"([A-Za-z]+)-(\d+(?:-\d+)*)", short)
    if match is None:
        return short
    system, version = match.groups()
    return f"{system} {version.replace('-', '.')}"


@once_per_run
def list_devices(settings: PluginSettings) -> list[SimulatorDevice]:  # noqa: ARG001
    """Ask simctl for the devices once per run, since every action and size needs them.

    Args:
        settings: The plugin's settings, which the listing does not depend on.

    Returns:
        list[SimulatorDevice]: Every device that has a folder on disk.
    """
    return parse_devices(run_command(list(LIST_DEVICES_COMMAND), timeout=30).stdout)


def find_unavailable_device_folders(settings: PluginSettings) -> list[Path]:
    """List the devices that the installed Xcode cannot run, except the ones to keep.

    Args:
        settings: The plugin's settings for this run.

    Returns:
        list[Path]: Each unavailable device's folder.
    """
    keep = settings.get_string_list("keep")
    return [
        device.folder
        for device in list_devices(settings)
        if device.is_available is False
        and _is_udid(device.udid)
        and not _is_kept(device.name, keep=keep)
    ]


def _is_udid(text: str) -> bool:
    """Report whether text is a device id, and not a word such as `all` that simctl acts on."""
    try:
        UUID(text)
    except ValueError:
        return False
    return True


def _is_kept(name: str, *, keep: Sequence[str]) -> bool:
    """Report whether a `keep` entry names or matches a device."""
    # The exact check covers a name such as `iPad [QA]`, whose brackets a pattern reads as a set.
    return name in keep or any(fnmatchcase(name, pattern) for pattern in keep)


def resettable_devices(settings: PluginSettings) -> list[SimulatorDevice]:
    """List the devices whose data a reset removes.

    Args:
        settings: The plugin's settings for this run, which name the devices to keep.

    Returns:
        list[SimulatorDevice]: Working devices that are shut down, hold enough data
            to be worth a reset, and match no `keep` entry.
    """
    keep = settings.get_string_list("keep")
    return [
        device
        for device in list_devices(settings)
        if device.is_available is True
        and device.is_shut_down
        and device.size_bytes >= MINIMUM_RESET_SIZE_BYTES
        and _is_udid(device.udid)
        and not _is_kept(device.name, keep=keep)
    ]


def find_resettable_device_folders(settings: PluginSettings) -> list[Path]:
    """List the folders a reset empties, so purger can size and show them."""
    return [device.folder for device in resettable_devices(settings)]


def device_ids(folders: Sequence[Path], settings: PluginSettings) -> list[str]:
    """List the ids of the devices in the measured folders, which the simctl commands need.

    Args:
        folders: The device folders that purger measured and showed.
        settings: The plugin's settings for this run.

    Returns:
        list[str]: One device id for each folder.
    """
    ids = {device.folder: device.udid for device in list_devices(settings)}
    return [ids[folder] for folder in folders]


def one_row_per_device(sizes: PathSizes, settings: PluginSettings) -> list[SizeBreakdownRow]:
    """Label each device by name and runtime.

    Args:
        sizes: Each device folder's measured size.
        settings: The plugin's settings for this run.

    Returns:
        list[SizeBreakdownRow]: One row per device.
    """
    labels = {device.folder: device.label for device in list_devices(settings)} if sizes else {}
    # Keyed by folder, so two devices with the same name and runtime stay apart.
    return [
        SizeBreakdownRow(
            label=labels.get(path) or tilde(path),
            size_bytes=size,
            paths=(path,),
            merge_key=str(path),
        )
        for path, size in sizes.items()
    ]


PLUGIN = Plugin(
    name="simulators",
    description="Simulator devices Xcode cannot run, and data in the others",
    operating_systems=(OperatingSystem.MACOS,),
    requires_on_path="xcodebuild",
    skip_unless=xcode_first_launch_is_complete,
    settings=(
        Setting(
            name="keep",
            value_type=list[str],
            default=[],
            description="Names or patterns of simulator devices that purger never resets or removes.",
        ),
    ),
    actions=(
        Action(
            name="unavailable",
            label="devices Xcode cannot run",
            risk_level=RiskLevel.SAFE,
            description=(
                "Remove simulator devices whose runtime the installed Xcode no longer "
                "supports, along with their data. They cannot boot anyway."
            ),
            cleanup=RunCommand("xcrun", "simctl", "delete", arguments_from=device_ids),
            size=SizeOfPaths(found_by=find_unavailable_device_folders),
            size_breakdown=one_row_per_device,
        ),
        Action(
            name="reset",
            label="apps and data in shut-down devices",
            risk_level=RiskLevel.DANGEROUS,
            is_recoverable=False,
            description=(
                "Remove the apps, data, and settings in simulator devices that are shut down. "
                "The devices stay, but their contents cannot be recovered."
            ),
            cleanup=RunCommand("xcrun", "simctl", "erase", arguments_from=device_ids),
            size=SizeOfPaths(found_by=find_resettable_device_folders),
            size_breakdown=one_row_per_device,
        ),
    ),
)
