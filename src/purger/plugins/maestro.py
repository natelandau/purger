"""Plugin for the per-run test output Maestro keeps for every `maestro test`."""

from pathlib import Path

from purger.plugin import (
    Action,
    DeletePaths,
    Plugin,
    RiskLevel,
    directory_from_environment,
)
from purger.safety import macos_user_temp_folder
from purger.sizing import any_path_exists

# The JVM main class the maestro launcher runs, for test runs, studio, and mcp alike.
MAESTRO_MAIN_CLASS = "maestro.cli.AppKt"


def maestro_test_output_globs() -> tuple[str, ...]:
    """List the folders Maestro writes run output to, as glob-safe patterns.

    Maestro documents `~/.maestro/tests`, but writes under the XDG state folder
    instead, so both are cleaned.

    Returns:
        tuple[str, ...]: Glob patterns matching each run's output folder.
    """
    state = directory_from_environment("XDG_STATE_HOME", default="~/.local/state")
    return ("~/.maestro/tests/*", f"{state}/maestro/tests/*")


MAESTRO_TEST_OUTPUT_GLOBS = maestro_test_output_globs()


def command_runs_maestro(cmdline: list[str]) -> bool:
    """Report whether a process argv runs the Maestro CLI.

    Args:
        cmdline: The process argv.

    Returns:
        bool: True when the argv names Maestro's main class.
    """
    return MAESTRO_MAIN_CLASS in cmdline


def maestro_temp_folders() -> list[Path]:
    """List the Xcode build folders that Maestro leaves in the per-user temp folder of macOS.

    Returns:
        list[Path]: The folders, or none on a system without a per-user temp folder.
    """
    temp = macos_user_temp_folder()
    return [] if temp is None else sorted(temp.glob("maestro_xctestrunner_xcodebuild_output*"))


def maestro_has_files_to_clean() -> bool:
    """Report whether a past run left output or temp folders.

    Returns:
        bool: True when at least one exists.
    """
    return any_path_exists(MAESTRO_TEST_OUTPUT_GLOBS) or bool(maestro_temp_folders())


PLUGIN = Plugin(
    name="maestro",
    description="Maestro test run logs, screenshots, local recordings, and temp folders",
    skip_unless=maestro_has_files_to_clean,
    skip_while_running=command_runs_maestro,
    actions=(
        Action(
            name="test-output",
            label="test logs and screenshots",
            risk_level=RiskLevel.CAUTION,
            is_recoverable=False,
            description=(
                "Remove the logs, screenshots, and local recordings of past Maestro runs. "
                "They cannot be recovered."
            ),
            cleanup=DeletePaths(*MAESTRO_TEST_OUTPUT_GLOBS),
        ),
        Action(
            name="temp",
            label="temp folders of iOS runs",
            risk_level=RiskLevel.CAUTION,
            is_recoverable=False,
            description=(
                "Remove the temp folders of past Maestro runs on iOS, which hold test results "
                "and crash reports. They cannot be recovered."
            ),
            cleanup=DeletePaths(found_by=lambda _settings: maestro_temp_folders()),
        ),
    ),
)
