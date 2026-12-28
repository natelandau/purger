"""Plugin for the caches that desktop apps built on Electron keep beside their settings."""

from purger.plugins._mac_apps import MacApp, mac_apps_plugin

# An app's folder also holds its settings, sign-ins, and offline data, so only
# folders that the app fills again by itself are listed.
_ELECTRON_CACHES = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")
_EDITOR_CACHES = (*_ELECTRON_CACHES, "CachedData", "CachedExtensionVSIXs")


def _electron_app(
    action_name: str,
    *,
    label: str,
    bundle_name: str,
    bundle_identifier: str,
    folder: str,
    caches: tuple[str, ...] = _ELECTRON_CACHES,
) -> MacApp:
    """Describe an app that keeps its caches in its own Application Support folder."""
    return MacApp(
        action_name=action_name,
        label=label,
        bundle_name=bundle_name,
        bundle_identifier=bundle_identifier,
        description=(
            f"Remove the caches of {bundle_name}. Settings and sign-ins stay, "
            "and the app downloads what it needs again."
        ),
        cache_globs=tuple(f"~/Library/Application Support/{folder}/{cache}" for cache in caches),
    )


PLUGIN = mac_apps_plugin(
    "app-caches",
    description="Caches of Slack, Discord, Cursor, VS Code, and Obsidian",
    apps=(
        _electron_app(
            "slack",
            label="Slack",
            bundle_name="Slack",
            bundle_identifier="com.tinyspeck.slackmacgap",
            folder="Slack",
        ),
        _electron_app(
            "discord",
            label="Discord",
            bundle_name="Discord",
            bundle_identifier="com.hnc.Discord",
            folder="discord",
        ),
        _electron_app(
            "cursor",
            label="Cursor",
            bundle_name="Cursor",
            bundle_identifier="com.todesktop.230313mzl4w4u92",
            folder="Cursor",
            caches=_EDITOR_CACHES,
        ),
        _electron_app(
            "vscode",
            label="VS Code",
            bundle_name="Visual Studio Code",
            bundle_identifier="com.microsoft.VSCode",
            folder="Code",
            caches=_EDITOR_CACHES,
        ),
        _electron_app(
            "obsidian",
            label="Obsidian",
            bundle_name="Obsidian",
            bundle_identifier="md.obsidian",
            folder="obsidian",
        ),
    ),
)
