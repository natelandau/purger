"""Plugin for the Go build cache and module download cache."""

from purger.plugin import (
    Action,
    Plugin,
    RiskLevel,
    RunCommand,
    SizeOfDirectoryPrintedBy,
)

GO_BUILD_CACHE_COMMAND = ("go", "env", "GOCACHE")
GO_MODULE_CACHE_COMMAND = ("go", "env", "GOMODCACHE")

PLUGIN = Plugin(
    name="go",
    description="Go build cache and module download cache",
    requires_on_path="go",
    actions=(
        Action(
            name="build-cache",
            label="build cache",
            risk_level=RiskLevel.SAFE,
            description="Remove compiled build outputs and test results. Builds run slower once, then recover.",
            cleanup=RunCommand(
                "go", "clean", "-cache", cache_folder_command=GO_BUILD_CACHE_COMMAND
            ),
            # `go clean -cache` removes only the hashed subdirectories and keeps the fuzz corpus.
            size=SizeOfDirectoryPrintedBy(GO_BUILD_CACHE_COMMAND, subpaths=("[0-9a-f][0-9a-f]",)),
        ),
        Action(
            name="modcache",
            label="downloaded modules",
            risk_level=RiskLevel.CAUTION,
            description=(
                "Remove downloaded module sources. Builds download them again "
                "and fail offline until they do."
            ),
            cleanup=RunCommand(
                "go", "clean", "-modcache", cache_folder_command=GO_MODULE_CACHE_COMMAND
            ),
            size=SizeOfDirectoryPrintedBy(GO_MODULE_CACHE_COMMAND),
        ),
    ),
)
