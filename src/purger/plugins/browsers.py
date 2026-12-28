"""Plugin for the page caches of browsers built on Chromium."""

from purger.plugin import Action, OperatingSystem, Plugin
from purger.plugins._mac_apps import any_action_has_paths, app_cache_action


def _browser_action(name: str, *, bundle_name: str, folder: str) -> Action:
    """Build the action that cleans the cache of one browser, for all its profiles."""
    return app_cache_action(
        name,
        bundle_name=bundle_name,
        description=(
            f"Remove the page cache of {bundle_name}. Sign-ins, history, and profiles stay, "
            "and sites load slower on the first visit."
        ),
        # Profiles are in `~/Library/Application Support`, so this folder holds cache only.
        globs=[f"~/Library/Caches/{folder}/*"],
    )


_ACTIONS = (
    _browser_action("chrome", bundle_name="Google Chrome", folder="Google/Chrome"),
    _browser_action("dia", bundle_name="Dia", folder="Dia"),
    _browser_action("brave", bundle_name="Brave Browser", folder="BraveSoftware/Brave-Browser"),
    _browser_action("vivaldi", bundle_name="Vivaldi", folder="Vivaldi"),
)


def a_browser_has_a_cache() -> bool:
    """Report whether any supported browser has a cache to clean.

    Returns:
        bool: True when at least one cache folder holds something.
    """
    return any_action_has_paths(_ACTIONS)


PLUGIN = Plugin(
    name="browsers",
    description="Page caches of Chrome, Dia, Brave, and Vivaldi",
    operating_systems=(OperatingSystem.MACOS,),
    skip_unless=a_browser_has_a_cache,
    actions=_ACTIONS,
)
