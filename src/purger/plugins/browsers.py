"""Plugin for the page caches of browsers built on Chromium."""

from purger.plugins._mac_apps import MacApp, mac_apps_plugin


def _browser(
    action_name: str, *, label: str, bundle_name: str, bundle_identifier: str, folder: str
) -> MacApp:
    """Describe a browser by the folder that holds the caches of all its profiles."""
    return MacApp(
        action_name=action_name,
        label=label,
        bundle_name=bundle_name,
        bundle_identifier=bundle_identifier,
        description=(
            f"Remove the page cache of {bundle_name}. Sign-ins, history, and profiles stay, "
            "and sites load slower on the first visit."
        ),
        # Profiles are in `~/Library/Application Support`, so this folder holds cache only.
        cache_globs=(f"~/Library/Caches/{folder}/*",),
    )


PLUGIN = mac_apps_plugin(
    "browsers",
    description="Page caches of Chrome, Dia, Brave, and Vivaldi",
    apps=(
        _browser(
            "chrome",
            label="Chrome",
            bundle_name="Google Chrome",
            bundle_identifier="com.google.Chrome",
            folder="Google/Chrome",
        ),
        _browser(
            "dia",
            label="Dia",
            bundle_name="Dia",
            bundle_identifier="company.thebrowser.dia",
            folder="Dia",
        ),
        _browser(
            "brave",
            label="Brave",
            bundle_name="Brave Browser",
            bundle_identifier="com.brave.Browser",
            folder="BraveSoftware/Brave-Browser",
        ),
        _browser(
            "vivaldi",
            label="Vivaldi",
            bundle_name="Vivaldi",
            bundle_identifier="com.vivaldi.Vivaldi",
            folder="Vivaldi",
        ),
    ),
)
