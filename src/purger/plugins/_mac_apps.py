"""Shared parts of the plugins that clean the caches of macOS apps."""

from collections.abc import Callable, Sequence

from purger.plugin import Action, DeletePaths, RiskLevel
from purger.sizing import any_path_exists


def app_is_running(bundle_name: str) -> Callable[[list[str]], bool]:
    """Build a `skip_while_running` check that matches every process of one macOS app.

    The bundle name decides, since two apps can ship a program with the same
    name, and an app's helpers have names of their own.

    Args:
        bundle_name: The app's name in Finder, without `.app`.

    Returns:
        Callable[[list[str]], bool]: A check that receives a process argv.
    """
    inside_bundle = f"/{bundle_name}.app/Contents/"

    def runs_app(cmdline: list[str]) -> bool:
        """Report whether the process runs a program inside the app's bundle."""
        return bool(cmdline) and inside_bundle in cmdline[0]

    return runs_app


def app_cache_action(
    name: str, *, bundle_name: str, description: str, globs: Sequence[str]
) -> Action:
    """Build the action that cleans one app's cache while the app is closed.

    Args:
        name: The action name.
        bundle_name: The app's name in Finder, without `.app`.
        description: What the action removes, and what that costs.
        globs: Patterns that match only cache files.

    Returns:
        Action: A safe action that purger skips while the app runs.
    """
    return Action(
        name=name,
        risk_level=RiskLevel.SAFE,
        description=description,
        cleanup=DeletePaths(*globs),
        skip_while_running=app_is_running(bundle_name),
    )


def any_action_has_paths(actions: Sequence[Action]) -> bool:
    """Report whether any action has something to delete, as a cheap `skip_unless` check.

    Args:
        actions: Actions that delete the paths their patterns match.

    Returns:
        bool: True when at least one pattern matches a path.
    """
    return any(
        any_path_exists(action.cleanup.globs)
        for action in actions
        if isinstance(action.cleanup, DeletePaths)
    )
