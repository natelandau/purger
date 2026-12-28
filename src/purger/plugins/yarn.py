"""Plugin for the Yarn 1 global package cache."""

from purger.plugin import (
    Action,
    DeletePaths,
    Plugin,
    RiskLevel,
    program_matching,
    user_cache_folders,
)
from purger.sizing import any_path_exists


def yarn_cache_globs() -> tuple[str, ...]:
    """List the Yarn 1 cache contents to delete, as glob-safe patterns.

    Covers macOS and Linux, where Yarn 1 follows `XDG_CACHE_HOME`. Deleted by path
    so the plugin works without running yarn, which a corepack shim may try to
    download. Leaves out the Yarn 2+ cache in `~/.yarn/berry/cache`, because
    Plug'n'Play projects load their packages from it.

    Returns:
        tuple[str, ...]: Cache content patterns, without duplicates.
    """
    return tuple(f"{folder}/*" for folder in user_cache_folders("yarn", macos_folder_name="Yarn"))


YARN_CACHE_GLOBS = yarn_cache_globs()


def yarn_cache_exists() -> bool:
    """Report whether a Yarn 1 cache exists, since the plugin does not need yarn installed.

    Returns:
        bool: True when any cache path has contents.
    """
    return any_path_exists(YARN_CACHE_GLOBS)


PLUGIN = Plugin(
    name="yarn",
    description="Yarn 1 global package cache",
    skip_unless=yarn_cache_exists,
    # Package scripts such as `yarn run dev` can run for hours and leave the cache alone.
    skip_while_running=program_matching(
        r"yarn(\.c?js|-\d[\w.-]*\.cjs)?",
        ignoring_subcommands=frozenset({"run", "exec", "node"}),
    ),
    actions=(
        Action(
            name="cache",
            label="downloaded packages",
            risk_level=RiskLevel.CAUTION,
            description="Wipe the global Yarn 1 cache. Packages download again on next install.",
            cleanup=DeletePaths(*YARN_CACHE_GLOBS),
        ),
    ),
)
