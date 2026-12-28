"""Plugin for Xcode build products and device support files."""

from pathlib import Path

from purger.plugin import (
    Action,
    DeletePaths,
    OperatingSystem,
    Plugin,
    PluginSettings,
    RiskLevel,
    program_matching,
)
from purger.safety import macos_user_cache_folder


def compiled_clang_modules(_settings: PluginSettings) -> list[Path]:
    """List the compiled modules that Clang shares between builds outside Xcode's own folders.

    Args:
        _settings: Unused, since the plugin has no settings.

    Returns:
        list[Path]: Every entry of the shared module cache, or none on a system
            without a per-user cache folder.
    """
    cache = macos_user_cache_folder()
    return [] if cache is None else sorted((cache / "clang" / "ModuleCache").glob("*"))


PLUGIN = Plugin(
    name="xcode",
    description="Xcode derived data, compiled modules, device support, and archives",
    operating_systems=(OperatingSystem.MACOS,),
    actions=(
        Action(
            name="derived-data",
            risk_level=RiskLevel.SAFE,
            description="Remove build products and indexes. Xcode rebuilds them on next build.",
            cleanup=DeletePaths("~/Library/Developer/Xcode/DerivedData/*"),
        ),
        Action(
            name="module-cache",
            risk_level=RiskLevel.SAFE,
            description="Remove the compiled system modules that Clang and Swift share. The next build compiles them again.",
            cleanup=DeletePaths(found_by=compiled_clang_modules),
            skip_while_running=program_matching(
                r"Xcode|xcodebuild|swiftc?|swift-(build|driver|frontend|package|run|test)"
                r"|clang(\+\+)?|lldb(-dap)?"
            ),
        ),
        Action(
            name="device-support",
            risk_level=RiskLevel.CAUTION,
            description=(
                "Remove iOS debug symbols copied from devices. "
                "Reconnecting each device re-copies them, which takes minutes."
            ),
            cleanup=DeletePaths("~/Library/Developer/Xcode/iOS DeviceSupport/*"),
        ),
        Action(
            name="archives",
            risk_level=RiskLevel.DANGEROUS,
            description=(
                "Remove app archives, which hold the dSYMs needed to symbolicate shipped apps. "
                "Deleted archives cannot be rebuilt."
            ),
            cleanup=DeletePaths("~/Library/Developer/Xcode/Archives/*"),
        ),
    ),
)
