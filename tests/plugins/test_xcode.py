"""Tests for the xcode plugin."""

from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from purger.config import Config
from purger.plugin import DeletePaths, OperatingSystem, RiskLevel
from purger.plugins import xcode
from purger.safety import macos_user_cache_folder
from purger.sizing import disk_usage, measure_action


def test_xcode_is_macos_only() -> None:
    """Verify the plugin applies only on macOS."""
    # Given / When / Then
    assert xcode.PLUGIN.operating_systems == (OperatingSystem.MACOS,)


@pytest.mark.parametrize(
    ("name", "folder", "risk"),
    [
        ("derived-data", "DerivedData", RiskLevel.SAFE),
        ("device-support", "iOS DeviceSupport", RiskLevel.CAUTION),
        ("archives", "Archives", RiskLevel.DANGEROUS),
    ],
)
def test_xcode_actions_delete_the_contents_of_one_developer_folder(
    name: str, folder: str, risk: RiskLevel
) -> None:
    """Verify each action deletes what is inside its folder under ~/Library/Developer/Xcode."""
    # Given
    action = next(a for a in xcode.PLUGIN.actions if a.name == name)

    # When / Then
    assert isinstance(action.cleanup, DeletePaths)
    assert action.cleanup.globs == (f"~/Library/Developer/Xcode/{folder}/*",)
    assert action.risk_level is risk


def test_xcode_derived_data_size_comes_from_the_deleted_paths(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify the derived-data size counts each project folder inside DerivedData."""
    # Given a home with two derived-data projects and an unrelated archive
    derived = tmp_path / "Library/Developer/Xcode/DerivedData"
    for project in ("App-abc", "Lib-def"):
        (derived / project).mkdir(parents=True)
        (derived / project / "build").write_bytes(b"x" * 10_000)
    archives = tmp_path / "Library/Developer/Xcode/Archives"
    archives.mkdir(parents=True)
    (archives / "old").write_bytes(b"x" * 50_000)
    mocker.patch("purger.sizing.invoking_home", return_value=tmp_path)
    action = next(a for a in xcode.PLUGIN.actions if a.name == "derived-data")

    # When
    report = measure_action(action, settings=Config().settings_for(xcode.PLUGIN))

    # Then
    assert report.resolved_paths == sorted(derived.iterdir())
    assert report.size_bytes == disk_usage(list(derived.iterdir()))


def test_module_cache_covers_only_clang_modules() -> None:
    """Verify the cleanup offers compiled modules as one row and leaves the caches of other apps."""
    # Given
    cache = macos_user_cache_folder()
    assert cache is not None
    modules = cache / "clang" / "ModuleCache"
    for folder in (modules / "X", modules / "Y", cache / "com.apple.Safari"):
        folder.mkdir(parents=True)
        (folder / "data").write_bytes(b"x" * 10_000)
    action = next(a for a in xcode.PLUGIN.actions if a.name == "module-cache")

    # When
    report = measure_action(action, settings=Config().settings_for(xcode.PLUGIN), with_details=True)

    # Then
    assert report.resolved_paths == [modules / "X", modules / "Y"]
    assert [row.size_bytes for row in report.details] == [report.size_bytes]
    assert report.size_bytes == disk_usage([modules / "X", modules / "Y"])


def test_module_cache_without_a_user_cache_folder_offers_nothing(mocker: MockerFixture) -> None:
    """Verify the cleanup finds nothing when macOS names no per-user cache folder."""
    # Given
    mocker.patch("purger.safety._macos_user_folder", return_value=None)
    action = next(a for a in xcode.PLUGIN.actions if a.name == "module-cache")

    # When
    report = measure_action(action, settings=Config().settings_for(xcode.PLUGIN))

    # Then
    assert (report.resolved_paths, report.size_bytes) == ([], 0)


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        (["/Applications/Xcode.app/Contents/MacOS/Xcode"], True),
        (["/usr/bin/xcodebuild", "-scheme", "App"], True),
        (["swift", "build"], True),
        (["/toolchain/usr/bin/swift-build"], True),
        (["/toolchain/usr/bin/swift-driver", "--driver-mode=swiftc", "a.swift"], True),
        (["/toolchain/usr/bin/swift-frontend", "-frontend", "-c"], True),
        (["/toolchain/usr/bin/clang", "-c", "a.c"], True),
        (["/toolchain/usr/bin/clang++", "-c", "a.cc"], True),
        (["/opt/homebrew/opt/llvm/bin/clang-21", "-c", "a.c"], True),
        (["/toolchain/usr/bin/swift-symbolgraph-extract"], True),
        (["xargs", "swift", "format", "lint"], False),
        (["/toolchain/usr/bin/lldb", "a.out"], True),
        (["/toolchain/usr/bin/lldb-dap"], True),
        (["/bin/zsh"], False),
        (["/toolchain/usr/bin/sourcekit-lsp"], False),
    ],
    ids=lambda value: Path(value[0]).name if isinstance(value, list) else None,
)
def test_module_cache_skips_while_a_build_runs(cmdline: list[str], expected: bool) -> None:
    """Verify Xcode, a compiler, or a debugger holds back this cleanup, but no index server does."""
    # Given
    action = next(a for a in xcode.PLUGIN.actions if a.name == "module-cache")
    assert action.skip_while_running is not None

    # When / Then
    assert action.skip_while_running(cmdline) is expected
