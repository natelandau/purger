"""Plugin for Xcode build products and device support files."""

from pathlib import Path

from purger.plugin import (
    Action,
    DeletePaths,
    OperatingSystem,
    PathSizes,
    Plugin,
    PluginSettings,
    RiskLevel,
    SizeBreakdownRow,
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


def one_row_for_all_modules(sizes: PathSizes, _settings: PluginSettings) -> list[SizeBreakdownRow]:
    """Show the module cache as one row, since its hundreds of entries have coded names.

    Args:
        sizes: The size of each entry.
        _settings: Unused, since the plugin has no settings.

    Returns:
        list[SizeBreakdownRow]: One row with the whole size, or none for an empty cache.
    """
    if not sizes:
        return []
    return [SizeBreakdownRow(label="Compiled modules", size_bytes=sum(sizes.values()))]


PLUGIN = Plugin(
    name="xcode",
    description="Xcode derived data, compiled modules, device support, and archives",
    operating_systems=(OperatingSystem.MACOS,),
    actions=(
        Action(
            name="derived-data",
            label="build products and indexes",
            risk_level=RiskLevel.SAFE,
            description="Remove build products and indexes. Xcode rebuilds them on next build.",
            cleanup=DeletePaths("~/Library/Developer/Xcode/DerivedData/*"),
        ),
        Action(
            name="module-cache",
            label="compiled system modules",
            risk_level=RiskLevel.SAFE,
            description="Remove the compiled system modules that Clang and Swift share. The next build compiles them again.",
            cleanup=DeletePaths(found_by=compiled_clang_modules),
            skip_while_running=program_matching(
                r"Xcode|xcodebuild|swiftc?|lldb(-dap)?|clang(\+\+)?(-\d+)?"
                r"|swift-(api-digester|build|build-tool|driver|frontend|package|run"
                r"|symbolgraph-extract|test)",
                ignoring_subcommands={"format"},
            ),
            size_breakdown=one_row_for_all_modules,
        ),
        Action(
            name="device-support",
            label="device support files",
            risk_level=RiskLevel.CAUTION,
            description=(
                "Remove iOS debug symbols copied from devices. "
                "Reconnecting each device re-copies them, which takes minutes."
            ),
            cleanup=DeletePaths("~/Library/Developer/Xcode/iOS DeviceSupport/*"),
        ),
        Action(
            name="archives",
            label="app archives",
            risk_level=RiskLevel.DANGEROUS,
            is_recoverable=False,
            description=(
                "Remove app archives, which hold the dSYMs needed to symbolicate shipped apps. "
                "Deleted archives cannot be rebuilt."
            ),
            cleanup=DeletePaths("~/Library/Developer/Xcode/Archives/*"),
        ),
    ),
)
