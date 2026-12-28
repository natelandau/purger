"""Shared parts of the plugins that clean the caches of macOS apps."""

from collections.abc import Callable, Sequence

from purger.plugin import Action, DeletePaths, RiskLevel, app_is_running
from purger.sizing import any_path_exists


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


def any_action_has_paths(actions: Sequence[Action]) -> Callable[[], bool]:
    """Build a cheap `skip_unless` check that passes when an action has something to delete.

    Args:
        actions: Actions that delete the paths their glob patterns match.

    Returns:
        Callable[[], bool]: A check that returns True when a pattern matches a path.
    """
    globs = [
        glob
        for action in actions
        if isinstance(action.cleanup, DeletePaths)
        for glob in action.cleanup.globs
    ]
    return lambda: any_path_exists(globs)
