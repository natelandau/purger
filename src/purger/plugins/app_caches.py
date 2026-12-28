"""Plugin for the caches that desktop apps built on Electron keep beside their settings."""

from purger.plugin import Action, OperatingSystem, Plugin
from purger.plugins._mac_apps import any_action_has_paths, app_cache_action

# An app's folder also holds its settings, sign-ins, and offline data, so only
# folders that the app fills again by itself are listed.
_ELECTRON_CACHES = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")
_EDITOR_CACHES = (*_ELECTRON_CACHES, "CachedData", "CachedExtensionVSIXs")


def _app_action(name: str, *, bundle_name: str, folder: str, caches: tuple[str, ...]) -> Action:
    """Build the action that cleans the cache folders of one app."""
    return app_cache_action(
        name,
        bundle_name=bundle_name,
        description=(
            f"Remove the caches of {bundle_name}. Settings and sign-ins stay, "
            "and the app downloads what it needs again."
        ),
        globs=[f"~/Library/Application Support/{folder}/{cache}" for cache in caches],
    )


_ACTIONS = (
    _app_action("slack", bundle_name="Slack", folder="Slack", caches=_ELECTRON_CACHES),
    _app_action("discord", bundle_name="Discord", folder="discord", caches=_ELECTRON_CACHES),
    _app_action("cursor", bundle_name="Cursor", folder="Cursor", caches=_EDITOR_CACHES),
    _app_action("vscode", bundle_name="Visual Studio Code", folder="Code", caches=_EDITOR_CACHES),
    _app_action("obsidian", bundle_name="Obsidian", folder="obsidian", caches=_ELECTRON_CACHES),
)


def an_app_has_a_cache() -> bool:
    """Report whether any supported app has a cache to clean.

    Returns:
        bool: True when at least one cache folder exists.
    """
    return any_action_has_paths(_ACTIONS)


PLUGIN = Plugin(
    name="app-caches",
    description="Caches of Slack, Discord, Cursor, VS Code, and Obsidian",
    operating_systems=(OperatingSystem.MACOS,),
    skip_unless=an_app_has_a_cache,
    actions=_ACTIONS,
)
