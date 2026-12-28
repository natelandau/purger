"""Guard filesystem deletions so purger can only remove caches that belong to the user.

purger deletes inside the user's home, and inside the few temp folders that
`deletable_temp_roots` names. No plugin or setting can add a folder to them.
"""

import logging
import os
import shutil
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nclutils.fs import find_user_home_dir

logger = logging.getLogger(__name__)

# The real folder on macOS, where `/tmp` is a symlink.
_SYSTEM_TEMP_FOLDER = Path("/private/tmp" if sys.platform == "darwin" else "/tmp")  # noqa: S108
# The numbers of _CS_DARWIN_USER_TEMP_DIR and _CS_DARWIN_USER_CACHE_DIR, which Python does not name.
_MACOS_USER_FOLDERS = {"user-temp": 65537, "user-cache": 65538}


class UnsafePathError(Exception):
    """Raised when a path is not safe to delete."""


def invoking_home() -> Path:
    """Return the home directory of the user who ran purger.

    Measuring and deleting share this lookup so the paths that are measured are
    the ones that get removed. Under sudo, this is the home of `SUDO_USER`.

    Returns:
        Path: The invoking user's home directory.

    Raises:
        RuntimeError: If no home directory can be determined.
    """
    return find_user_home_dir() or Path.home()


def expand_home(folder: str) -> Path:
    """Expand a leading `~` to the home directory of the user who ran purger.

    Use this instead of `Path.expanduser`, which gives root's home under sudo.

    Args:
        folder: A literal path, which can start with `~` or `~user`.

    Returns:
        Path: The path with its first part expanded.

    Raises:
        RuntimeError: If the home directory cannot be determined.
    """
    path = Path(folder)
    if path.parts and path.parts[0] == "~":
        return invoking_home().joinpath(*path.parts[1:])
    # Resolves `~user` forms, which `invoking_home` does not cover.
    return path.expanduser()


def _invoking_user_id() -> int:
    """Return the id of the user who ran purger, which under sudo is not root.

    Raises:
        OSError: If the home directory cannot be inspected.
        RuntimeError: If no home directory can be determined.
    """
    return invoking_home().stat().st_uid


def _macos_user_folder(name: Literal["user-temp", "user-cache"]) -> Path | None:
    """Return a per-user folder that macOS assigns, or None on another system.

    Asks the system instead of reading `TMPDIR`, so the environment cannot
    change where purger may delete.
    """
    if sys.platform != "darwin":
        return None
    folder = os.confstr(_MACOS_USER_FOLDERS[name])
    return Path(folder).resolve() if folder else None


def macos_user_temp_folder() -> Path | None:
    """Return the per-user temp folder of macOS, or None on another system."""
    return _macos_user_folder("user-temp")


def macos_user_cache_folder() -> Path | None:
    """Return the per-user cache folder of macOS, or None on another system."""
    return _macos_user_folder("user-cache")


def claude_temp_folder() -> Path:
    """Return the folder where Claude Code keeps the temp files of the invoking user.

    Returns:
        Path: The folder, which does not have to exist.

    Raises:
        OSError: If the home directory cannot be inspected.
        RuntimeError: If no home directory can be determined.
    """
    return _SYSTEM_TEMP_FOLDER / f"claude-{_invoking_user_id()}"


def deletable_temp_roots() -> tuple[Path, ...]:
    """List the folders outside home that purger may delete from.

    Anyone can create a folder in the system temp folder, so a root counts only
    when it is a real folder that the invoking user owns.

    Returns:
        tuple[Path, ...]: The folders that exist and pass the check.
    """
    try:
        user_id = _invoking_user_id()
        candidates = (claude_temp_folder(), macos_user_temp_folder(), macos_user_cache_folder())
    except (OSError, RuntimeError) as exc:
        logger.debug("cannot tell which temp folders belong to the user: %s", exc)
        return ()
    return tuple(
        folder
        for folder in candidates
        if folder is not None and _is_real_folder_of(folder, user_id=user_id)
    )


def _is_real_folder_of(folder: Path, *, user_id: int) -> bool:
    """Report whether a path is a folder that a user owns, reached through no symlink."""
    try:
        status = folder.lstat()
        return (
            stat.S_ISDIR(status.st_mode) and status.st_uid == user_id and folder.resolve() == folder
        )
    except OSError:
        return False


def contains_home(folder: Path) -> bool:
    """Report whether a folder is the invoking user's home or one of its parents.

    Use this before a tool empties its own cache folder, since a wrong setting
    could point the tool at every file the user has.

    Args:
        folder: An absolute path, which does not have to exist.

    Returns:
        bool: True when home is the folder or lies below it.

    Raises:
        OSError: If the folder exists but cannot be inspected.
        RuntimeError: If no home directory can be determined.
    """
    if not folder.exists():
        return False
    home = invoking_home().resolve()
    # samefile also matches a different spelling on a case-insensitive filesystem.
    if any(folder.samefile(location) for location in (home, *home.parents)):
        return True
    # macOS also exposes home below /System/Volumes/Data, which is not one of its parents.
    home_below_folder = folder / home.relative_to(home.anchor)
    return home_below_folder.exists() and home_below_folder.samefile(home)


def _device(path: Path) -> int | None:
    """Return the device id of a path without following a final symlink, or None if missing.

    Raises:
        UnsafePathError: If the path exists but cannot be inspected, so the
            device check fails closed.
    """
    try:
        return path.lstat().st_dev
    except FileNotFoundError:
        return None
    except OSError as exc:
        msg = f"Refusing to delete {path}: cannot check its device: {exc}"
        raise UnsafePathError(msg) from exc


def _off_device(location: Path, root: Path) -> bool:
    """Report whether an existing location lives on another device than the folder that bounds it.

    Raises:
        UnsafePathError: If either device cannot be checked.
    """
    device = _device(location)
    return device is not None and device != _device(root)


def resolve_home_folder(path: Path, *, home_resolved: Path) -> Path | str:
    """Resolve a folder that must sit strictly inside home, on home's device.

    Use this to vet a folder before searching it for deletion targets, so the search
    applies the same home and device policy that `delete_path` enforces.

    Args:
        path: The folder as configured, after expanding `~`.
        home_resolved: The invoking user's home with symlinks resolved.

    Returns:
        Path | str: The resolved folder, or the reason it cannot be used.
    """
    if not path.is_absolute():
        return "it is not an absolute path"
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(home_resolved) or resolved == home_resolved:
            return "it is not inside your home folder"
        if not resolved.is_dir():
            return "it is not an existing folder"
        if _off_device(location=resolved, root=home_resolved):
            return "it is on a different device than your home folder"
    except (OSError, UnsafePathError) as exc:
        return f"it cannot be read ({_read_error(exc)})"
    return resolved


def _read_error(exc: OSError | UnsafePathError) -> str:
    """Describe the OS error behind a failed read, without the deletion wording."""
    error = exc.__cause__ if isinstance(exc, UnsafePathError) else exc
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error or exc)


def _symlinked_parent(path: Path, root: Path) -> Path | None:
    """Return the first symlinked directory between path and root, or None."""
    for parent in path.parents:
        if parent == root:
            return None
        if parent.is_symlink():
            return parent
    return None


@dataclass(frozen=True, kw_only=True)
class _AllowedRoot:
    """A folder that purger may delete from, and the spelling of it that a path uses."""

    spelling: Path
    resolved: Path
    description: str
    is_home: bool


def _allowed_root(
    path: Path, *, home: Path, home_resolved: Path, temp_roots: Sequence[Path]
) -> _AllowedRoot | None:
    """Return the root that a path lies under, or None when purger may not delete there.

    Home comes first, and a temp root that holds home does not count, so the
    rules that protect home always apply to it.
    """
    for spelling in (home, home_resolved):
        if path.is_relative_to(spelling):
            return _AllowedRoot(
                spelling=spelling,
                resolved=home_resolved,
                description="the home directory",
                is_home=True,
            )
    for root in temp_roots:
        if path.is_relative_to(root) and not home_resolved.is_relative_to(root):
            return _AllowedRoot(
                spelling=root, resolved=root, description=f"the temp folder {root}", is_home=False
            )
    return None


def has_symlinked_parent(
    path: Path, *, home: Path, home_resolved: Path, temp_roots: Sequence[Path]
) -> bool:
    """Report whether a path passes through a symlinked directory below home or a temp root.

    Measuring uses this to leave out matches that deletion would refuse.

    Args:
        path: The path to check.
        home: The invoking user's home directory.
        home_resolved: home with symlinks resolved, passed in so a caller checking
            many paths resolves it once.
        temp_roots: The result of `deletable_temp_roots`, passed in for the same reason.

    Returns:
        bool: True when a parent between the root and the path is a symlink.
    """
    root = _allowed_root(path, home=home, home_resolved=home_resolved, temp_roots=temp_roots)
    return root is not None and _symlinked_parent(path=path, root=root.spelling) is not None


def _checked_root(path: Path, *, home: Path, home_resolved: Path) -> _AllowedRoot:
    """Return the root a path lies under, refusing one reached through a symlinked directory.

    Such a link can point anywhere inside the root, so where the path resolves
    is no proof that it names a cache.

    Raises:
        UnsafePathError: If the path holds `..`, lies under no root, or passes
            through a symlink.
    """
    if ".." in path.parts:
        msg = f"Refusing to delete {path}: it contains '..'"
        raise UnsafePathError(msg)
    root = _allowed_root(
        path, home=home, home_resolved=home_resolved, temp_roots=deletable_temp_roots()
    )
    if root is None:
        msg = (
            f"Refusing to delete {path}: it is not inside the home directory {home} "
            "or a temp folder that purger cleans"
        )
        raise UnsafePathError(msg)
    parent = _symlinked_parent(path=path, root=root.spelling)
    if parent is not None:
        msg = f"Refusing to delete {path}: {parent} is a symlink, so it may lead elsewhere"
        raise UnsafePathError(msg)
    return root


def _assert_single_device(tree: Path) -> None:
    """Refuse a directory tree with a mount point inside it, so removal stays on one device."""
    device = _device(tree)
    for directory, subdirs, _files in tree.walk():
        for name in subdirs:
            if _device(directory / name) != device:
                msg = f"Refusing to delete {tree}: {directory / name} is on a different device"
                raise UnsafePathError(msg)


def _validated_location(path: Path, home: Path) -> Path:
    """Validate a deletion target and return the real location that was judged.

    This is the last line of defense against removing files outside home and the
    temp roots, a root itself, or a direct child of home such as `~/Library`. A
    symlink is judged by where the link lives, not where it points. Relative
    paths, paths with `..`, paths reached through a symlinked directory, a
    relative or degenerate home (such as `/`), and targets on another device than
    their root are refused.

    Raises:
        UnsafePathError: If home or the path is degenerate, or the path is not a
            deletable location strictly inside a root on the same device.
    """
    if not home.is_absolute():
        msg = f"Refusing to delete {path}: the home directory {home} is not absolute"
        raise UnsafePathError(msg)
    home_resolved = home.resolve()
    # Anchor plus at least two components, so "/" and "/Users" are never treated as a home.
    if len(home_resolved.parts) < 3:  # noqa: PLR2004
        msg = f"Refusing to delete {path}: {home_resolved} is not a plausible home directory"
        raise UnsafePathError(msg)
    if not path.is_absolute():
        msg = f"Refusing to delete {path}: the path is not absolute"
        raise UnsafePathError(msg)
    root = _checked_root(path, home=home, home_resolved=home_resolved)

    # A symlink is judged by where the link lives, since deletion unlinks it without traversing.
    location = path.parent.resolve() / path.name if path.is_symlink() else path.resolve()

    if not location.is_relative_to(root.resolved):
        msg = f"Refusing to delete {path}: resolves to {location}, outside {root.description}"
        raise UnsafePathError(msg)
    if location == root.resolved:
        msg = f"Refusing to delete {path}: it is {root.description} itself"
        raise UnsafePathError(msg)
    if root.is_home and location.parent == root.resolved:
        msg = f"Refusing to delete {path}: it is a direct child of the home directory"
        raise UnsafePathError(msg)

    if _off_device(location=location, root=root.resolved):
        msg = f"Refusing to delete {path}: it is on a different device than {root.description}"
        raise UnsafePathError(msg)
    return location


def delete_path(path: Path, home: Path) -> None:
    """Delete a file, symlink, or directory tree after confirming it is safe.

    Symlinks are unlinked and never followed, so a link to data elsewhere cannot cause
    that data to be removed. A directory tree holding a mount point is refused. A path
    that does not exist is a no-op.

    Args:
        path: The path to delete.
        home: The invoking user's home directory.

    Raises:
        UnsafePathError: If the path or home is unsafe.
    """
    location = _validated_location(path=path, home=home)

    # Delete the location that was validated so a swapped ancestor cannot redirect the removal.
    if location.is_symlink():
        location.unlink()
    elif location.is_dir():
        _assert_single_device(location)
        shutil.rmtree(location)
    elif location.exists():
        location.unlink()
