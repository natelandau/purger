"""Shared parts of the plugins that clean the caches of macOS apps."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from purger.plugin import (
    Action,
    DeletePaths,
    OperatingSystem,
    Plugin,
    RiskLevel,
    app_is_running,
)
from purger.sizing import expand_paths


@dataclass(frozen=True, kw_only=True)
class MacApp:
    """One macOS app whose cache a plugin cleans while the app is closed.

    Attributes:
        action_name: The name of the action that cleans the app.
        label: The app's name as people know it, for the clean screen.
        bundle_name: The app's name in Finder, without `.app`.
        bundle_identifier: The app's `CFBundleIdentifier`.
        description: What the action removes, and what that costs.
        cache_globs: Patterns that match only cache files.
    """

    action_name: str
    label: str
    bundle_name: str
    bundle_identifier: str
    description: str
    cache_globs: tuple[str, ...]

    def cache_paths(self) -> list[Path]:
        """List the app's caches, leaving out links that move a cache to another disk.

        Returns:
            list[Path]: The files and folders to delete.
        """
        return [path for path in expand_paths(self.cache_globs) if not path.is_symlink()]

    def action(self) -> Action:
        """Build the action that cleans this app.

        Returns:
            Action: A safe action that purger skips while the app runs.
        """
        return Action(
            name=self.action_name,
            label=self.label,
            risk_level=RiskLevel.SAFE,
            description=self.description,
            cleanup=DeletePaths(found_by=lambda _settings: self.cache_paths()),
            skip_while_running=app_is_running(
                self.bundle_name, bundle_identifier=self.bundle_identifier
            ),
        )


def mac_apps_plugin(name: str, *, description: str, apps: Sequence[MacApp]) -> Plugin:
    """Build a macOS plugin with one action for each app.

    Args:
        name: The plugin name.
        description: What the plugin cleans.
        apps: The apps, in the order that purger shows them.

    Returns:
        Plugin: A plugin that applies when at least one app has a cache.
    """
    return Plugin(
        name=name,
        description=description,
        operating_systems=(OperatingSystem.MACOS,),
        skip_unless=lambda: any(app.cache_paths() for app in apps),
        actions=tuple(app.action() for app in apps),
    )
