"""Find which Claude Code sessions are open, so their temp folders are left alone.

The leading underscore keeps plugin discovery from importing this module as a plugin.
Session files and transcripts hold private text, so nothing here logs their contents.
"""

import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

import psutil

from purger.safety import claude_temp_folder

_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_SESSION_ID = re.compile(_UUID)
_FOLDER_KEY = re.compile(rf"(?P<scratch>s/[0-9]+)|[^/\s\"\\]+/(?P<session_id>{_UUID})".encode())


class SessionReadError(Exception):
    """Raised when purger cannot tell which temp folders the open sessions use."""


def session_folder_key(folder: Path) -> str | None:
    """Return the name that identifies a session's temp folder, or None for any other folder.

    A scratch folder is `s/<number>`, and its key is that path. A folder for task
    output is `<project>/<session ID>`, and its key is the ID alone.

    Args:
        folder: A folder two levels below the Claude Code temp folder.

    Returns:
        str | None: The key, in the form that `keys_in_use` returns.
    """
    match = _FOLDER_KEY.fullmatch(f"{folder.parent.name}/{folder.name}".encode())
    return None if match is None else _key(match)


def _key(match: re.Match[bytes]) -> str:
    return (match["scratch"] or match["session_id"]).decode()


def keys_in_use(claude_home: Path) -> frozenset[str]:
    """Collect the keys of the temp folders that a running session can use.

    A session does not record its scratch folder, so every folder that one of its
    transcripts names is kept, even one that the session only mentions.

    Args:
        claude_home: The folder where Claude Code keeps its sessions and transcripts.

    Returns:
        frozenset[str]: The keys, as `session_folder_key` gives them.

    Raises:
        SessionReadError: If a session file, or a transcript of an open session,
            cannot be read.
    """
    keys: set[str] = set()
    named_folder = re.compile(
        re.escape(claude_temp_folder().name.encode()) + b"/(?:" + _FOLDER_KEY.pattern + b")"
    )
    try:
        for session_file in _session_files(claude_home):
            session_ids = _session_ids(session_file)
            keys.update(session_ids)
            for transcript in _transcripts_of(claude_home, session_ids=session_ids):
                with transcript.open("rb") as lines:
                    keys.update(
                        _key(match) for line in lines for match in named_folder.finditer(line)
                    )
    except OSError as exc:
        msg = f"cannot read the open Claude Code sessions: {exc}"
        raise SessionReadError(msg) from exc
    return frozenset(keys)


def _transcripts_of(claude_home: Path, *, session_ids: Sequence[str]) -> Iterator[Path]:
    """Yield the transcripts of a session's current ID, which comes first, and its earlier ones.

    Raises:
        SessionReadError: If the current ID has no transcript. Claude Code can
            have removed the transcript of an earlier one.
    """
    for index, session_id in enumerate(session_ids):
        transcripts = list(_transcripts(claude_home, session_id=session_id))
        if index == 0 and not transcripts:
            msg = f"cannot find the transcript of the open Claude Code session {session_id}"
            raise SessionReadError(msg)
        yield from transcripts


def _session_files(claude_home: Path) -> list[Path]:
    """List the session files.

    Raises:
        OSError: If the folder is missing or cannot be listed, which `glob` would
            hide. Without the list, any session could be open.
    """
    return sorted(
        entry for entry in (claude_home / "sessions").iterdir() if entry.suffix == ".json"
    )


def _raise_unless_missing(error: OSError) -> None:
    """Stop a folder walk at an unreadable folder, since most sessions have no subagents."""
    if not isinstance(error, FileNotFoundError):
        raise error


def _transcripts(claude_home: Path, *, session_id: str) -> Iterator[Path]:
    """Yield a session's own transcript, then those of its subagents."""
    for transcript in (claude_home / "projects").glob(f"*/{session_id}.jsonl"):
        yield transcript
        for folder, _subfolders, files in transcript.with_suffix("").walk(
            on_error=_raise_unless_missing
        ):
            yield from (folder / name for name in files if name.endswith(".jsonl"))


def _unexpected(session_file: Path, *, expected: str) -> SessionReadError:
    return SessionReadError(f"cannot read {session_file}: expected {expected}")


def _session_ids(session_file: Path) -> list[str]:
    """Return a running session's current ID and then its earlier ones, or none if it ended.

    `/clear` gives a session a new ID, but it keeps the temp folder of its first one.

    Raises:
        SessionReadError: If the file does not have the expected fields.
    """
    try:
        session = json.loads(session_file.read_bytes())
    except FileNotFoundError:
        # Claude Code removes the file when the session ends.
        return []
    except ValueError as exc:
        raise _unexpected(session_file, expected="a JSON document") from exc
    if not isinstance(session, dict) or type(session.get("pid")) is not int:
        raise _unexpected(session_file, expected="an object with a numeric `pid`")
    if not psutil.pid_exists(session["pid"]):
        return []
    former = session.get("formerNames") or []
    if not isinstance(former, list) or not all(isinstance(entry, dict) for entry in former):
        raise _unexpected(session_file, expected="`formerNames` to be a list of objects")
    # An entry without an ID records only a change of the session's name.
    former_ids = [entry["sessionId"] for entry in former if entry.get("sessionId") is not None]
    ids = [session.get("sessionId"), *former_ids]
    if not all(isinstance(value, str) and _SESSION_ID.fullmatch(value) for value in ids):
        raise _unexpected(session_file, expected="each `sessionId` to be a UUID")
    return ids
